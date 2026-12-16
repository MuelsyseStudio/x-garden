"""Keep opt-in style examples separate from the read-only recent reply comparison."""
from __future__ import annotations

import json
import re
import secrets
import unicodedata
from pathlib import Path

import journal
from curate import require, string


SCENES = ("replies", "visits")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS voice_samples (
        sample_id TEXT PRIMARY KEY, owner TEXT NOT NULL, scene TEXT NOT NULL,
        text TEXT NOT NULL, topics TEXT NOT NULL, source TEXT NOT NULL,
        UNIQUE(owner, scene, text))""")


def add_cli(sub):
    p = sub.add_parser("voice", help="对照近期回复，管理本人明确采纳的文风样本")
    ops = p.add_subparsers(dest="voice_op", required=True)
    for op, desc in (
        ("add", "收录本人提供并认可的样本"), ("adopt", "按轮次、目标和版本收录一条定稿"),
        ("find", "按场景和话题查找至多三条样本"), ("list", "列出本人全部样本"),
        ("recent", "对照本账号最近至多五条已确认的评论摘录，不收录样本"),
        ("forget", "移除一条样本"),
    ):
        a = ops.add_parser(op, help=desc)
        a.add_argument("account")
        a.add_argument("--demo", action="store_true")
        if op in ("add", "find"):
            a.add_argument("scene", choices=SCENES)
        if op in ("add", "adopt", "find"):
            a.add_argument("--topics", help="逗号分隔的关键词")
        if op == "add":
            g = a.add_mutually_exclusive_group(required=True)
            g.add_argument("--text")
            g.add_argument("--file", type=Path, help="单条本人原文，UTF-8")
        if op == "adopt":
            a.add_argument("session")
            a.add_argument("target")
            a.add_argument("--version", required=True, type=int, help="用户认可的轮次版本")
        if op == "forget":
            a.add_argument("sample_id")


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _topics(raw):
    if raw is None:
        return []
    tags = {}
    for word in re.split("[,，]", string(raw, 1500)):
        if word.strip():
            tag = string(word.strip(), 64)
            tags.setdefault(_fold(tag), tag)
    require(1 <= len(tags) <= 20, "请指定 1 至 20 个话题词")
    return list(tags.values())


def _lookup(db, owner, scene=None, topics=()):
    sql = "SELECT sample_id,scene,text,topics,source FROM voice_samples WHERE owner=?"
    args = (owner,)
    if scene:
        sql += " AND scene=?"
        args += (scene,)
    patterns = {}
    for word in map(_fold, topics):
        # Match Chinese substrings, but do not find AI in 'paid'.
        pattern = re.escape(word)
        if word.isascii():
            pattern = r"(?<![a-z0-9_])" + pattern + r"(?![a-z0-9_])"
        patterns[word] = re.compile(pattern)
    ranked = []
    for row in db.execute(sql + " ORDER BY rowid DESC", args):
        sample = dict(row)
        sample["topics"] = json.loads(sample["topics"])
        tags = set(map(_fold, sample["topics"]))
        body = _fold(sample["text"])
        hits = sum(key in tags or bool(regex.search(body)) for key, regex in patterns.items())
        if not patterns or hits:
            ranked.append((hits, len(tags.intersection(patterns)), sample))
    ranked.sort(key=lambda entry: entry[:2], reverse=True)
    return [sample for _, _, sample in (ranked[:3] if scene else ranked)]


def run(db, args):
    import state

    owner = state.namespace(args.account, args.demo)
    op = args.voice_op
    if op == "recent":
        return journal.recent_replies(db, owner)
    if op == "list":
        return _lookup(db, owner)
    if op == "forget":
        result = db.execute("DELETE FROM voice_samples WHERE owner=? AND sample_id=?",
                            (owner, args.sample_id))
        require(result.rowcount == 1, "该账号下未找到这条文风样本")
        return {"forgot_sample": args.sample_id}

    topics = _topics(args.topics)
    if op == "find":
        return _lookup(db, owner, args.scene, topics)

    with state.transaction(db):
        if op == "add":
            scene, source = args.scene, "provided"
            text = args.text
            if args.file:
                require(args.file.stat().st_size <= 100_003, "单条样本文件过大")
                text = args.file.read_text(encoding="utf-8-sig")
        else:
            require(op == "adopt", "无效的文风命令")
            r = state.get(db, args.session)
            require(state.scope(r) == owner and r["version"] == args.version,
                    "账号、演示标志或认可的版本与当前轮次不符")
            item = state.find(r, args.target)
            require(item["kind"] == "comment" and item["mode"] in SCENES
                    and item["status"] in ("ready", "done"), "只能采纳可审阅或有回执的回复")
            scene, text = item["mode"], item["draft"]
            source = "recorded" if item["status"] == "done" else "draft"
        text = string(text, 25000).strip()
        require(text, "文风样本不能为空")
        old = db.execute("SELECT sample_id FROM voice_samples WHERE owner=? AND scene=? AND text=?",
                         (owner, scene, text)).fetchone()
        if old:
            return {"saved": old["sample_id"], "created": False}
        key = secrets.token_hex(6)
        db.execute("INSERT INTO voice_samples VALUES(?,?,?,?,?,?)",
                   (key, owner, scene, text, state.dump(topics), source))
        return {"saved": key, "created": True}
