"""Offline editorial commands. No social account, browser, workbench or network access."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

from curate import require
from print_checks import review_copy

FONTS = ("NotoSerifSC-VF.ttf", "simkai.ttf", "georgia.ttf")


def add_cli(sub):
    audit = sub.add_parser("evidence", help="本地核对三库原始 JSON 回执覆盖及工作区，不调用服务或判断通过")
    audit.add_argument("folder", type=Path, help="本轮原始回执专用目录")
    audit.add_argument("--workspace", required=True, help="独立确认的研究工作区 ID")
    check = sub.add_parser("doctor", help="探测本地排版依赖、已知的三库辅助脚本位置，不连接服务")
    check.add_argument("--srw-dir", type=Path, help="可信的 srw-research 技能目录")
    book = sub.add_parser("book", help="从一份图文源稿制作双栏书页、配文和预览")
    for p in (check, book):
        p.add_argument("--fonts", type=Path, help="本地字体目录，另可设 X_GARDEN_FONTS")
    book.add_argument("source", type=Path)
    book.add_argument("dest", type=Path, help="全新目录")
    book.add_argument("--theme", choices=("ink", "sage", "both", "html"), default="ink")
    proof = sub.add_parser("proof", help="记录或核对当前稿件目录的全部文件摘要，不判定内容或发布权限")
    proof.add_argument("folder", type=Path)
    action = proof.add_mutually_exclusive_group(required=True)
    action.add_argument("--save", type=Path, help="新建目录外的私人 JSON 清单")
    action.add_argument("--check", type=Path, help="核对原清单，有变化返回非零")
    proof.add_argument("--version", help="保存时指定稿号，如 v01")


def font_dir(args):
    if args.fonts:
        return args.fonts.expanduser()
    if os.getenv("X_GARDEN_FONTS"):
        return Path(os.environ["X_GARDEN_FONTS"]).expanduser()
    return (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            if os.name == "nt" else Path.home() / ".local/share/fonts")


def srw_paths(explicit):
    """Only locate candidates. Never import or run code from a discovered directory."""
    supplied = explicit or os.environ.get("SRW_RESEARCH_DIR")
    if supplied:
        roots = [Path(supplied).expanduser()]
    else:
        home = Path.home()
        roots = [Path(__file__).absolute().parents[2] / "srw-research",
                 Path(__file__).resolve().parents[2] / "srw-research",
                 Path.cwd() / ".agents/skills/srw-research",
                 home / ".agents/skills/srw-research",
                 Path(os.environ.get("CODEX_HOME") or home / ".codex") / "skills/srw-research"]
    return list(dict.fromkeys(str(p.resolve()) for root in roots
                              if (root / "SKILL.md").is_file()
                              for p in [root / "scripts/workbench.cjs"] if p.is_file()))


def doctor(args):
    fonts = font_dir(args)
    missing = [name for name in FONTS if not (fonts / name).is_file()]
    return {"python": sys.version.split()[0], "html": True,
            "pillow_found": find_spec("PIL") is not None,
            "font_dir": str(fonts), "missing_fonts": missing,
            "node_found": bool(shutil.which("node")), "srw_cli": shutil.which("srw"),
            "srw_candidates": srw_paths(args.srw_dir),
            "scope": "仅查本地文件。字体可用性以实排为准。MCP、工作区、证据与外发权限均未核实。"}


def track_minutes(stamps, stages, free):
    """Use the same time and interval checks for PNG and text-only handoffs."""
    require(stages and len(stamps) == len(stages) + 1 and
            all(type(t) is int and t > 0 for _, t in stages) and
            not set(free) - set(range(len(stages))), "时刻和时段数量、时长或可离开段下标有误")
    ticks = []
    for stamp in stamps:
        hour, minute = map(int, stamp.split(":"))
        require(0 <= hour < 24 and 0 <= minute < 60, "时间格式应为同一天内的 HH:MM")
        ticks.append(hour * 60 + minute)
    require([end - start for start, end in zip(ticks, ticks[1:])] == [t for _, t in stages],
            "时刻与分段分钟数不一致")
    return ticks


def validate(book):
    require(isinstance(book, dict), "图文源稿须为 JSON 对象")
    for key in ("post", "running", "series", "foot", "date"):
        require(isinstance(book.get(key), str) and book[key].strip(), f"源稿缺少 {key}")
    require(isinstance(book.get("pages"), list) and book["pages"], "源稿缺少 pages")
    require(book.get("layout", "dense") in ("dense", "classic"), "未知版式")
    for i, page in enumerate(book["pages"], 1):
        require(isinstance(page, dict) and isinstance(page.get("alt"), str)
                and page["alt"].strip(), f"第 {i} 页缺少替代文字")
        if "title" in page:
            require(isinstance(page["title"], list) and len(page["title"]) == 2
                    and all(isinstance(t, str) and t.strip() for t in page["title"]),
                    f"第 {i} 页标题需要两行")
        for side in ("left", "right"):
            blocks = page.get(side)
            require(isinstance(blocks, list) and blocks and
                    all(isinstance(b, list) and len(b) >= 2 and isinstance(b[0], str)
                        for b in blocks), f"第 {i} 页 {side} 栏格式有误")
            for kind, *values in blocks:
                if kind == "track":
                    stamps, stages, free, _ = values
                    track_minutes(stamps, stages, free)
                if kind == "table":
                    cols, rows, widths, focus = values
                    require(cols and rows and sum(widths) == 694 and len(cols) == len(widths)
                            and all(len(row) == len(cols) for row in rows) and min(widths) > 0
                            and type(focus) is int and -1 <= focus < len(rows),
                            f"第 {i} 页表格需对齐列数、列宽合计 694，突出行编号从 0 开始或为 -1")


@contextmanager
def render_stage(parent):
    """Stage beside the target so the last rename stays on the same volume."""
    if os.name != "nt":
        with tempfile.TemporaryDirectory(dir=parent) as temp:
            yield Path(temp)
        return
    # A private mode-0700 TemporaryDirectory may exclude the Windows sandbox
    # creating it. Inherit only the selected output folder's existing ACL.
    root = parent.resolve(strict=True)
    stage = root / (".xgarden-" + uuid4().hex)
    stage.mkdir()
    original = stage.lstat()
    try:
        yield stage
    finally:
        if stage.exists() and os.path.samestat(original, stage.lstat()) and stage.resolve() == stage:
            shutil.rmtree(stage)


def book(args):
    import book_reader

    require(not args.dest.exists() and not args.dest.is_symlink(), "输出目录已存在，请保留旧稿换目录")
    data = json.loads(args.source.read_text(encoding="utf-8-sig"))
    try:
        validate(data)
    except (AttributeError, TypeError) as e:
        raise ValueError("图文源稿字段有误，请对照 examples/book.json") from e
    editorial = review_copy(data)
    themes = {"both": ["ink", "sage"], "html": []}.get(args.theme, [args.theme])
    if themes:
        try:
            import typeset
        except ImportError as e:
            raise ValueError("PNG 排版需要可用的 Pillow，也可改用 --theme html 生成文字读本") from e
        typeset.set_fonts(font_dir(args))

    args.dest.parent.mkdir(parents=True, exist_ok=True)
    notes = []
    with render_stage(args.dest.parent) as temp:
        stage = temp / "edition"
        stage.mkdir()
        (stage / "book.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        (stage / "copy.md").write_text(book_reader.copy_text(data), encoding="utf-8")
        try:
            for theme in themes:
                notes.extend(typeset.render_book(data, stage / theme, theme))
            book_reader.write_reader(data, stage / "reader.html", {t: stage / t for t in themes})
        except (IndexError, KeyError, TypeError, AttributeError, ZeroDivisionError) as e:
            raise ValueError(f"图文块格式有误，请对照 examples/book.json 检查。{e}") from e
        require(not args.dest.exists() and not args.dest.is_symlink(), "目标目录已被占用")
        stage.rename(args.dest)
    return {"dest": str(args.dest), "pages": len(data["pages"]), "png_themes": themes,
            "preview": "reader.html", "copy": "copy.md", "source": "book.json",
            "layout_notes": list(dict.fromkeys(notes)),
            "post_characters": len(data["post"]), "editorial_notes": editorial,
            "status": "待核，未发布" if themes else "仅文字读本，未出图，待核，未发布"}


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def files_in(root):
    # Do not follow links into unrelated material or silently skip unreadable subtrees.
    for item in sorted(root.iterdir()):
        require(not item.is_symlink() and not (getattr(item.lstat(), "st_file_attributes", 0)
                                               & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                f"稿件目录不能含链接或重解析点。{item.name}")
        if item.is_dir():
            yield from files_in(item)
        else:
            require(item.is_file(), f"请只放普通文件。{item.name}")
            yield item


def proof(args):
    root = args.folder.resolve(strict=True)
    require(root.is_dir(), "请指定本版稿件目录")
    dest = (args.save or args.check).resolve()
    require(not dest.is_relative_to(root), "核验清单须留在稿件目录之外")
    current = {p.relative_to(root).as_posix(): digest(p) for p in files_in(root)}
    require(current, "稿件目录为空")
    if args.save:
        require(args.version and args.version.strip(), "请用 --version 指定稿号")
        report = {"version": args.version, "sha256": current}
        with args.save.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        result = "已记录文件摘要"
    else:
        saved = json.loads(dest.read_text(encoding="utf-8-sig"))
        require(isinstance(saved, dict) and isinstance(saved.get("version"), str)
                and saved["version"].strip() and isinstance(saved.get("sha256"), dict), "原清单无效")
        require(args.version is None or args.version == saved["version"], "稿号不一致，请整版复核")
        changed = sorted(k for k in current.keys() | saved["sha256"].keys()
                         if current.get(k) != saved["sha256"].get(k))
        require(not changed, "版本有变化，须整版复核。" + "、".join(changed))
        result = "文件与清单一致"
        report = saved
    return {"version": report["version"], "files": len(current), "result": result,
            "scope": "只对照文件，仍须实查证据、时效、外链与授权。"}


def evidence(args):
    from receipts import inspect_folder
    return inspect_folder(args.folder, args.workspace)


COMMANDS = {"doctor": doctor, "book": book, "proof": proof, "evidence": evidence}
