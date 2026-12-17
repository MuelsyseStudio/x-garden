#!/usr/bin/env python3
"""X Garden CLI, Python 3.10+. Local unless the explicit 'api' command is selected."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import edition
import inbox
import journal
import monitor
import pace
import scout
import state
import voice
import x_action
from curate import DISCOVERY, GardenError, number, require

ROOT = Path(__file__).resolve().parent.parent


def load(path):
    path = Path(path)
    require(path.stat().st_size <= 16_000_000, "单份输入请小于 16 MB")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_latest(path):
    if path is None:
        return None
    if path == "-":
        value = sys.stdin.read(65537)
        require(len(value) <= 65536, "本人发言检查输入过长")
        result = json.loads(value.lstrip("\ufeff"))
    else:
        result = load(path)
    require(isinstance(result, dict), "请提供本人最新发言检查对象")
    return result


def settings(args):
    cfg = load(ROOT / "config.example.json")
    if args.config:
        custom = load(args.config)
        require(isinstance(custom, dict) and custom.keys() <= cfg.keys(), "有未知配置项")
        for key, val in custom.items():
            if isinstance(cfg[key], dict):
                require(isinstance(val, dict) and val.keys() <= cfg[key].keys(), f"请检查配置 {key}")
                cfg[key].update(val)
            else:
                cfg[key] = val
    for key in cfg["limits"]:
        value = getattr(args, key)
        if value is not None:
            cfg["limits"][key] = value
    if args.topics is not None:
        cfg["topics"] = [s.strip() for s in args.topics.split(",") if s.strip()]
    return cfg


def export_page(r, dest):
    template = (ROOT / "scripts" / "review.html").read_text(encoding="utf-8")
    r = {k:v for k,v in r.items() if k not in ("profile_ids", "persona", "exclusions", "account_id")}
    payload = state.dump(r).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    require(template.count("__GARDEN_DATA__") == 1, "页面模板缺少数据入口")
    require(dest.suffix.lower() == ".html", "请指定一个新 .html 文件")
    with open(dest, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
        f.write(template.replace("__GARDEN_DATA__", payload))
    return {"page": str(dest.absolute()), "session": r["session"], "version": r["version"]}


def api(db, args):
    """No reservation for failed read checks. Commit the slot *before* writing."""
    require(args.network, "单次 API 操作需显式启用 --network，可能计费")
    r = state.get(db, args.session)
    require(not r["demo"], "演示轮次禁止联网")
    item = state.verify(r, args.target, args.confirm)
    require(item.get("mode") not in DISCOVERY, "英文区串门仅支持逐项网页核对")
    require(item.get("mode") != "follower_posts", "新粉原帖仅支持 Computer Use 逐条核对")
    require(item.get("mode") != "commenters", "留言者关注仅支持逐项网页核对")
    require(item.get("identity") != "handle", "只有 @用户名，需先取得已核对的数字用户 ID 才能用 API")
    number(item["user_id"])
    state.available(db, r, item)
    plan = x_action.preflight(r["account"], item)
    interval = pace.status(db, state.scope(r), state.now())["interval_seconds"]
    latest = x_action.latest(plan, interval=interval)
    state.reserve(db, args.session, args.target, args.confirm, latest=latest, browser=False,
                  expected_interval=interval)
    try:
        receipt = x_action.submit(plan)
        return state.settle(db, args.session, args.target, receipt)
    except (x_action.ActionError, ValueError, sqlite3.Error) as exc:
        raise GardenError("结果待确认，名额已保留。先查看原楼和关系状态，禁止重发。" + str(exc)) from None


def parser():
    p = argparse.ArgumentParser(description="X Garden · 图文制作、选题复盘和单轮互动，默认本地预览")
    p.add_argument("--home", type=Path,
                   default=Path(os.environ.get("X_GARDEN_HOME") or Path.home() / ".x-garden"))
    sub = p.add_subparsers(dest="op", required=True)
    voice.add_cli(sub)
    pace.add_cli(sub)
    inbox.add_cli(sub)
    monitor.add_cli(sub)
    scout.add_cli(sub)
    edition.add_cli(sub)
    a = sub.add_parser("plan", help="按顺序把一份或多份快照合成一轮")
    a.add_argument("snapshot", nargs="+", type=Path)
    a.add_argument("--page", type=Path, help="直接保存新审阅页")
    a.add_argument("--config", type=Path)
    a.add_argument("--no-memory", action="store_true", help="此轮后续不新增来信和自动摘要，保留去重与回执")
    a.add_argument("--allow", choices=["comment", "follow", "like"], help="仅限当轮获得的授权")
    for key in ("comments", "follows", "likes", "profiles", "per-person", "minutes"):
        a.add_argument("--" + key, type=int)
    a.add_argument("--topics", help="逗号分隔的兴趣词")
    a.add_argument("--match", help="必须含其中一个词，逗号分隔")
    a.add_argument("--top", type=int, help="本次加入多少条候选，排序后截取")
    a.add_argument("--drafts", type=int, help="本轮草稿上限，与发布数分开")
    a.add_argument("--join", help="并入同账号已有轮次，共享额度、时限和进度")
    a.add_argument("--include-existing", action="store_true", help="粉丝模式也检查存量")
    sub.add_parser("list", help="本地轮次和未结回执")
    for op, desc in [
        ("show", "查看进度及当前校验码"), ("edit", "写入单条草稿或跳过"),
        ("page", "导出一份独立审阅页"), ("import-edits", "合入审阅页下载的草稿"),
        ("focus", "单页处理前协调当前账号，回到列表或关闭临时页后释放"),
        ("turn", "在另一轮冷却期间轮候一次复查，不能替代 reserve"),
        ("reserve", "单次人工或工具交接前占位，不联网"), ("api", "经用户选定，一项官方 API 操作"),
        ("recheck", "仅原占位者确认尚未点击时复查最新发言，不重复占位"),
        ("record", "核实回执或核实未执行"), ("close", "停止本轮，仍可核实回执"),
        ("purge", "移除一轮本地正文及草稿，保留去重 ID 和回执"),
    ]:
        a = sub.add_parser(op, help=desc)
        a.add_argument("session")
        if op in ("page", "import-edits"):
            a.add_argument("file", type=Path)
        if op in ("edit", "turn", "focus", "reserve", "api", "record", "recheck"):
            a.add_argument("target")
        if op == "focus":
            a.add_argument("--release", metavar="TOKEN", help="本次 focus 返回的本地页面凭据")
        if op == "reserve":
            a.add_argument("--focus", help="当前单页处理凭据，仅交给本地 CLI")
        if op in ("reserve", "recheck"):
            a.add_argument("--latest", required=op == "recheck",
                           help="真实操作必填，本人帖子和回复检查 JSON 文件，- 表示标准输入")
        if op == "recheck":
            a.add_argument("--hold", required=True, help="原 reserve 返回的本地复查码")
        if op in ("reserve", "api"):
            a.add_argument("--confirm", required=True, help="经审阅后，指定该目标和终稿的 check")
        if op == "api":
            a.add_argument("--network", action="store_true")
        if op == "record":
            a.add_argument("--no-excerpt", action="store_true", help="只记回执与对象，不摘录终稿")
            group = a.add_mutually_exclusive_group(required=True)
            group.add_argument("--url", help="已核实的本人回复、点赞原帖或关注对象网址")
            group.add_argument("--not-sent", metavar="REASON", help="已确认未执行的依据")
        if op == "edit":
            group = a.add_mutually_exclusive_group(required=True)
            group.add_argument("--draft")
            group.add_argument("--draft-file", type=Path)
            group.add_argument("--skip", action="store_true")
            group.add_argument("--snooze", type=int, metavar="DAYS", help="这条暂缓 1 到 365 天")
            group.add_argument("--dismiss", action="store_true", help="这条不再推荐")
            group.add_argument("--review", action="store_true", help="标记待核，锁住交接")
        if op == "purge":
            a.add_argument("--yes", action="store_true", required=True)
    for op, desc in (("note","追加一条摘要或承诺"), ("notes","查看手动备注"), ("resolve","标记承诺已兑现"),
                     ("history","按时间查已确认的自动记忆和原始回执"),
                     ("forget","移除某人的摘要和来信记录"), ("hidden","查看暂缓或不再推荐的条目"),
                     ("restore","恢复一条推荐"), ("friends","查看已记录的往来和未结承诺")):
        a = sub.add_parser(op, help=desc)
        a.add_argument("account")
        a.add_argument("--demo", action="store_true")
        if op in ("note", "forget"):
            a.add_argument("user_id")
        if op == "history":
            a.add_argument("user_id", nargs="?", help="数字用户 ID 或临时 @用户名")
            a.add_argument("--limit", type=int, default=20)
        if op == "notes":
            a.add_argument("--open", action="store_true", help="只看待兑现的承诺")
        if op == "resolve":
            a.add_argument("note_id")
        if op == "restore":
            a.add_argument("kind", choices=["comment", "follow", "like"])
            a.add_argument("target")
        if op == "note":
            a.add_argument("author")
            a.add_argument("text")
            a.add_argument("--promise", action="store_true")
    return p


def run(db, args):
    op = args.op
    if op == "voice":
        return voice.run(db, args)
    if op == "pace":
        return pace.run(db, args, read_latest(args.latest))
    if op == "inbox":
        return inbox.run(db, args)
    if op == "mutual":
        return state.mutual(db, args.account, args.demo, True if args.on else False if args.off else None)
    if op == "plan":
        cfg = settings(args)
        if args.no_memory:
            cfg["auto_memory"] = False
        if args.join:
            require(not any(getattr(args,k) is not None for k in (*cfg["limits"], "drafts")),
                    "并入已有轮次时沿用原有上限，请去掉重复上限参数")
        match = [s.strip() for s in (args.match or "").split(",") if s.strip()]
        require(args.match is None or match, "请指定筛选关键词")
        require(len(args.snapshot) == 1 or not args.allow, "多份快照合并仅供审阅，单独授权请用 --join")
        snapshots = inbox.combine([load(path) for path in args.snapshot])
        if any(s["mode"] == "follower_posts" for s in snapshots):
            require(args.join and len(snapshots) == 1, "新粉原帖必须单独加入原回访轮次")
        if any(s["mode"] == "commenters" for s in snapshots):
            require(args.join and len(snapshots) == 1, "留言者主页须单独加入已回复的原轮次")
        require(not args.include_existing or any(s["mode"] == "followers" for s in snapshots),
                "--include-existing 仅适用于回访")
        # One atomically shared budget, in the user's chosen order. No partial baseline on failure.
        sid, remaining = args.join, args.top
        with state.transaction(db):
            for snapshot in snapshots:
                r = state.begin(db, snapshot, cfg, allow=args.allow,
                                existing=args.include_existing and snapshot["mode"] == "followers",
                                join=sid, match=match, top=remaining, drafts=args.drafts)
                sid = r["session"]
                if remaining is not None:
                    remaining -= r["sources"][-1]["selected"]
            if args.page:
                r = {**r, "page": export_page(state.with_status(db, r), args.page)["page"]}
            return r
    if op == "note":
        return state.note(db, args.account, args.user_id, args.author, args.text, args.promise, args.demo)
    if op == "notes":
        return state.notes_for(db, state.namespace(args.account, args.demo), args.open)
    if op == "history":
        return journal.history(db, state.namespace(args.account, args.demo), args.user_id, args.limit)
    if op == "resolve":
        return state.resolve(db, args.account, args.note_id, args.demo)
    if op == "friends":
        return journal.friends(db, state.namespace(args.account, args.demo), state.now())
    if op == "hidden":
        return [dict(kind=k, id=i, until=t) for (k, i), t in
                journal.hidden(db, state.namespace(args.account, args.demo)).items()
                if t is None or t > state.now().isoformat()]
    if op == "restore":
        return journal.restore(db, state.namespace(args.account, args.demo), args.kind, args.target)
    if op == "forget":
        return state.forget(db, args.account, args.user_id, args.demo)
    if op == "list":
        rounds = []
        for (sid,) in db.execute("SELECT sid FROM rounds ORDER BY rowid DESC"):
            r = state.get(db, sid)
            rounds.append({k: r[k] for k in ("session","account","demo","mode","status","used","expires")}
                          | {"pending": [i["id"] for i in r["items"] if i["status"] == "reserved"]})
        return rounds
    sid = args.session
    if op == "show":
        return state.get(db, sid)
    if op == "edit":
        change = {"id": args.target, "skip": args.skip or args.dismiss or args.snooze is not None,
                  "review": args.review, "snooze_days": args.snooze, "dismiss": args.dismiss}
        if args.draft_file:
            change["draft"] = args.draft_file.read_text(encoding="utf-8-sig")
        elif args.draft is not None:
            change["draft"] = args.draft
        return state.edit(db, sid, [change])
    if op == "page":
        return export_page(state.with_status(db, state.get(db, sid)), args.file)
    if op == "import-edits":
        page = load(args.file)
        return state.edit(db, sid, page["edits"], page)
    if op == "turn":
        return state.wait_turn(db, sid, args.target)
    if op == "focus":
        return state.focus(db, sid, args.target, args.release)
    if op == "reserve":
        return state.reserve(db, sid, args.target, args.confirm, latest=read_latest(args.latest),
                             focus_key=args.focus)
    if op == "recheck":
        return state.recheck(db, sid, args.target, args.hold, read_latest(args.latest))
    if op == "api":
        return api(db, args)
    if op == "record":
        result = state.settle(db, sid, args.target, args.url, args.not_sent, excerpt=not args.no_excerpt)
        item = state.find(result, args.target)
        if (item["mode"] == "replies" and item["status"] == "done" and item["following"] is not True
                and result["status"] == "active" and result["used"]["follows"] < result["limits"]["follows"]
                and state.within_person_limit(result, item) and not any(
                    i["kind"] == "follow" and i["author"] == item["author"] for i in result["items"])):
            # A cue for a fresh profile check only. Never queue or grant a follow on receipt.
            result["commenter_review"] = dict(comment_id=item["id"], author=item["author"],
                profile="https://x.com/" + item["author"], reply_url=item["receipt"])
        # Small, transient acknowledgment for the tab owner. No draft or private notes.
        return {**result, "navigation": dict(account=result["account"], demo=result["demo"],
                session=sid, id=item["id"], kind=item["kind"], url=item["url"],
                status=item["status"], receipt=item["receipt"])}
    if op == "close":
        return state.close(db, sid)
    if op == "purge":
        with state.transaction(db):
            r = state.get(db, sid)
            require(all(i["status"] != "reserved" for i in r["items"]), "先核实未结回执")
            db.execute("DELETE FROM next_turns WHERE sid=?", (sid,))
            require(not db.execute("SELECT 1 FROM browser_focus WHERE sid=? AND until_ts>?",
                                   (sid, state.now().isoformat())).fetchone(), "先收尾并释放当前工作页")
            db.execute("UPDATE browser_focus SET sid=NULL,target=NULL,digest=NULL,until_ts=NULL WHERE sid=?", (sid,))
            db.execute("DELETE FROM rounds WHERE sid=?", (sid,))
        return {"purged": sid}


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.op in ("monitor", "scout"):
            handler = scout if args.op == "scout" else monitor
            print(json.dumps(handler.run(args), ensure_ascii=False, indent=2))
            return 0
        if args.op in edition.COMMANDS:
            print(json.dumps(edition.COMMANDS[args.op](args), ensure_ascii=False, indent=2))
            return 0
        db = state.connect(args.home)
        try:
            result = run(db, args)
            if isinstance(result, dict) and "items" in result and "session" in result:
                result = state.preview(state.with_status(db, result))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            db.close()
        return 0
    except FileExistsError:
        print("目标文件已存在，请换一个文件名。", file=sys.stderr)
    except (ValueError, OSError, KeyError, TypeError, OverflowError, sqlite3.Error,
            x_action.ActionError, RecursionError) as exc:
        print(f"未完成 · {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(encoding="utf-8")
    sys.exit(main())
