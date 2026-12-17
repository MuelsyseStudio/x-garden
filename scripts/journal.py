"""Private per-account history. Incoming metadata and short confirmed outbound excerpts."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import timedelta
from statistics import median

from curate import handle, instant, is_risky, number, person_key, require, string


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS memories (
            nid INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, uid TEXT NOT NULL,
            author TEXT NOT NULL, text TEXT NOT NULL, promise INTEGER NOT NULL,
            created TEXT, resolved TEXT);
        CREATE INDEX IF NOT EXISTS memory_person ON memories(owner,uid);
        CREATE TABLE IF NOT EXISTS incoming (
            owner TEXT, target TEXT, uid TEXT, author TEXT, ts TEXT,
            PRIMARY KEY(owner,target));
        CREATE TABLE IF NOT EXISTS episodes (
            owner TEXT, kind TEXT, target TEXT, uid TEXT, author TEXT, mode TEXT,
            ts TEXT, excerpt TEXT, PRIMARY KEY(owner,kind,target));
        CREATE INDEX IF NOT EXISTS episode_person ON episodes(owner,uid,ts DESC);
        CREATE TABLE IF NOT EXISTS hidden (
            owner TEXT, kind TEXT, target TEXT, until_ts TEXT,
            PRIMARY KEY(owner,kind,target));
    """)
    # Move each v0.1 note once, including outstanding promises. No invented timestamp.
    db.execute("BEGIN IMMEDIATE")
    try:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notes'").fetchone():
            db.execute("""INSERT INTO memories(owner,uid,author,text,promise)
                          SELECT owner,uid,author,text,promise FROM notes""")
            db.execute("DROP TABLE notes")
        db.commit()
    except BaseException:
        db.rollback()
        raise


def append(db, owner, uid, author, text, promise, at):
    uid, author = person_key(uid), handle(author)
    require(not uid.startswith("@") or uid == "@" + author, "临时用户名与作者不一致")
    require(string(text, 500).strip(), "请写一句简短、可核实的公开交流记录")
    require(type(promise) is bool, "promise 须为布尔值")
    cursor = db.execute("""INSERT INTO memories(owner,uid,author,text,promise,created)
                           VALUES(?,?,?,?,?,?)""",
                        (owner, uid, author, text.strip(), int(promise), at.isoformat()))
    return {"saved": uid, "note_id": str(cursor.lastrowid), "promise": promise}


def notes(db, owner, pending=False):
    grouped = {}
    for row in db.execute("""SELECT nid,uid,author,text,promise,created,resolved FROM memories
                             WHERE owner=? ORDER BY nid DESC""", (owner,)):
        entry = dict(row)
        entry["note_id"] = str(entry.pop("nid"))
        entry["promise"] = bool(entry["promise"])
        entry["open"] = entry["promise"] and not entry["resolved"]
        if pending and not entry["open"]:
            continue
        uid = entry["uid"]
        item = grouped.setdefault(uid, dict(uid=uid, author=entry["author"], entries=[]))
        item["entries"].append(entry)
    for item in grouped.values():
        entries = item["entries"]
        ordered = sorted(entries, key=lambda n: not n["open"])
        item["promise"] = ordered[0]["open"]
        item["pending"] = sum(n["open"] for n in entries)
        lines = []
        for n in ordered[:3]:
            label = "待兑现 · " if n["open"] and len(entries) > 1 else "已兑现 · " if n["resolved"] else ""
            lines.append(label + n["text"])
        if len(entries) > 3:
            lines.append(f"另有 {len(entries) - 3} 条记录，查看 notes")
        item["text"] = "\n".join(lines)
    return grouped


def remember(db, owner, item, *, excerpt=True):
    """Part of the receipt transaction. Never infer a promise or train the voice model."""
    require(item["status"] == "done" and item["receipt"], "只记录已核实回执")
    text = ""
    if excerpt and item["kind"] == "comment":
        text = " ".join(item["draft"].split())
        text = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+|@[a-z0-9_]{1,15}|(?:\d[ -]?){7,}",
                      "…", text, flags=re.I)
        text = text if len(text) <= 90 else text[:89] + "…"
    db.execute("INSERT INTO episodes VALUES(?,?,?,?,?,?,?,?)",
               (owner, item["kind"], item["id"], item["user_id"], item["author"],
                item["mode"], item["confirmed_at"], text))


def recent_replies(db, owner):
    """Only saved excerpts from confirmed comments. Never reconstruct a withheld draft."""
    rows = db.execute("""SELECT e.mode, e.excerpt
                         FROM episodes e JOIN actions a USING (owner,kind,target,uid)
                         WHERE e.owner=? AND e.kind='comment' AND a.state='done'
                               AND a.receipt<>'' AND e.excerpt<>''
                         ORDER BY e.ts DESC, e.rowid DESC LIMIT 5""", (owner,))
    return [dict(row) for row in rows]


def history(db, owner, uid=None, limit=20):
    """Read actual evidence. Keep handle-only evidence separate from numeric identities."""
    require(type(limit) is int and 1 <= limit <= 500, "一次查看 1 到 500 条记录")
    uid = person_key(uid) if uid is not None else None
    rows = db.execute("""SELECT e.uid AS user_id,e.author,e.mode,e.target,e.ts AS confirmed_at,
                               e.excerpt,a.receipt
                        FROM episodes e JOIN actions a USING (owner,kind,target,uid)
                        WHERE e.owner=? AND a.state='done' AND (? IS NULL OR e.uid=?)
                        ORDER BY e.ts DESC,e.rowid DESC LIMIT ?""", (owner, uid, uid, limit))
    return [dict(row, identity="handle" if row["user_id"].startswith("@") else "id") for row in rows]


def recall(db, owner):
    """Show two recent interactions after any explicit notes, without overriding promises."""
    memo = notes(db, owner)
    rows = db.execute("""SELECT * FROM (
        SELECT uid,author,mode,ts,excerpt,
               ROW_NUMBER() OVER(PARTITION BY uid ORDER BY ts DESC,rowid DESC) AS n
        FROM episodes WHERE owner=?) WHERE n<=2 ORDER BY uid,n""", (owner,))
    for row in rows:
        label = {"replies": "回评", "visits": "串门", "followers": "已关注",
                 "commenters": "回复后关注留言者",
                 "discover_posts": "英文串门", "discover_likes": "已点赞英文帖",
                 "discover_profiles": "已关注英文作者",
                 "follower_posts": "新粉原帖交流"}[row["mode"]]
        line = " · ".join(filter(None, (row["ts"][:10], label, row["excerpt"])))
        entry = memo.setdefault(row["uid"], dict(text="", promise=False))
        entry["text"] = (entry["text"] + "\n" + line).strip()
    for uid, entry in memo.items():
        if uid.startswith("@"):
            entry["text"] = "同名暂存，先核对身份\n" + entry["text"]
    return memo


def resolve(db, owner, note_id, at):
    row = db.execute("""SELECT uid FROM memories WHERE owner=? AND nid=?
                        AND promise=1 AND resolved IS NULL""", (owner, number(note_id))).fetchone()
    require(row, "找不到这个账号下待兑现的承诺")
    db.execute("UPDATE memories SET resolved=? WHERE owner=? AND nid=?",
               (at.isoformat(), owner, note_id))
    return row["uid"]


def refresh(db, owner, uid, save, *, forget=False):
    """Invalidate stale review pages if the evidence behind a draft changes."""
    memory = recall(db, owner).get(uid, {})
    for (raw,) in db.execute("SELECT data FROM rounds WHERE owner=?", (owner,)).fetchall():
        r = json.loads(raw)
        if not forget and r["status"] != "active":
            continue
        changed = False
        for row in r["items"]:
            if row["user_id"] != uid:
                continue
            row["memory"] = memory.get("text", "")
            pending = "曾答应给下文，核对进展"
            if forget:
                row.pop("relationship", None)
                row["reason"] = row["reason"].replace(pending, "备注已移除")
                row["reason"] = " · ".join(part for part in row["reason"].split(" · ")
                    if not part.startswith(("已隔至少", "近 90 天有来有往", "近期已主动联系", "承诺已兑现")))
                row["reason"] = row["reason"] or "交流记录已移除，请按原文复核"
            elif memory.get("promise"):
                row["reason"] = row["reason"].replace("承诺已兑现", pending).replace("备注已移除", pending)
                if pending not in row["reason"]:
                    row["reason"] += " · " + pending
            else:
                row["reason"] = row["reason"].replace(pending, "承诺已兑现")
            changed = True
        if changed:
            save(db, r)


def observe(db, owner, account, rows, at):
    """Only count direct replies to the owner, never a discussion between others."""
    for i in rows:
        if (i["mode"] != "replies" or i.get("parent_author") != account
                or i["status"] != "ready" or not i.get("parent_id")):
            continue
        ts = i.get("created_at")
        if ts and instant(ts) > at:
            continue
        db.execute("""INSERT INTO incoming VALUES(?,?,?,?,?)
                      ON CONFLICT(owner,target) DO UPDATE SET ts=excluded.ts
                      WHERE incoming.ts IS NULL AND incoming.uid=excluded.uid""",
                   (owner, i["id"], i["user_id"], i["author"], ts))


def observe_followups(db, owner, account, rows, at, exclude):
    """A friend's response to our confirmed visit is evidence only, never a new task."""
    blocked = {handle(h) for h in exclude}
    for i in rows:
        if (i["root_author"] != i["author"] or i["author"] == account or i["author"] in blocked
                or i.get("parent_author") != account or not i.get("parent_id")
                or not i.get("parent_text", "").strip() or not i["context"].strip()
                or not i["text"].strip() or i["needs_review"] or i["opt_out"]
                or is_risky(i["text"], i["parent_text"], i["context"])):
            continue
        receipt = f"https://x.com/{account}/status/{i['parent_id']}"
        known = db.execute("""SELECT 1 FROM episodes e JOIN actions a USING(owner,kind,target,uid)
                              WHERE e.owner=? AND e.mode IN ('visits','follower_posts','discover_posts') AND e.target=? AND e.uid=?
                              AND a.state='done' AND a.receipt=?""",
                           (owner, i["root_id"], i["user_id"], receipt)).fetchone()
        if known:
            observe(db, owner, account, [i], at)


def relations(db, owner, at, quiet_days):
    events = defaultdict(list)
    for row in db.execute("""SELECT uid,ts,'in' AS direction FROM incoming WHERE owner=?
                             UNION ALL
                             SELECT uid,ts,'out' FROM actions
                             WHERE owner=? AND kind='comment' AND state='done'""", (owner, owner)):
        dt = instant(row["ts"]) if row["ts"] else None
        if not dt or dt <= at:
            events[row["uid"]].append((dt, row["direction"]))
    return {uid: summarize(rows, at, quiet_days) for uid, rows in events.items()}


def summarize(rows, at, quiet_days):
    """Use only observed evidence. Partial reads cannot establish a lack of response."""
    dated = sorted((dt, side) for dt, side in rows if dt)
    dates = sorted({dt.date() for dt, _ in dated})
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    cadence = max(quiet_days, round(median(gaps[-8:]))) if len(gaps) >= 3 else quiet_days
    age = (at - dated[-1][0]).days if dated else None
    recent = [(dt, side) for dt, side in dated if at - dt < timedelta(days=90)]
    sides = {side for _, side in recent}
    # A capped, decaying bonus. High volume alone cannot outrank an open promise.
    weight = sum(0.5 ** ((at - dt).days / 30) for dt, _ in recent)
    bonus = round(min(2, weight) + (1 if len(sides) == 2 else 0), 2)
    sent = sum(side == "out" and at - dt < timedelta(days=7) for dt, side in recent)
    last_out = next((dt for dt, side in reversed(dated) if side == "out"), None)
    return dict(incoming=sum(side == "in" for _, side in rows),
                outgoing=sum(side == "out" for _, side in rows), days=age,
                cadence_days=cadence, both_recent=len(sides) == 2, bonus=bonus, sent_week=sent,
                sent_today=bool(last_out and at - last_out < timedelta(days=1)))


def hidden(db, owner):
    return {(r["kind"], r["target"]): r["until_ts"] for r in db.execute(
        "SELECT kind,target,until_ts FROM hidden WHERE owner=?", (owner,))}


def friends(db, owner, at):
    """List observed contacts. Never infer that a past contact is still followed."""
    memo = notes(db, owner)
    names = {r["uid"]: r["author"] for r in db.execute(
        """SELECT uid,author,ts FROM incoming WHERE owner=? UNION ALL
           SELECT uid,author,ts FROM episodes WHERE owner=? ORDER BY ts""", (owner, owner))}
    history = relations(db, owner, at, 7)
    result = []
    for uid in sorted(history.keys() | memo.keys() | names.keys()):
        n = memo.get(uid, {})
        h = history.get(uid, {})
        result.append(dict(user_id=uid, author=names.get(uid, n.get("author")),
                           incoming=h.get("incoming", 0), outgoing=h.get("outgoing", 0),
                           days=h.get("days"), pending=n.get("pending", 0)))
    return sorted(result, key=lambda r: (-r["pending"], -(r["incoming"] + r["outgoing"])))


def hide(db, owner, item, until):
    key = (owner, item["kind"], item["id"])
    require(not db.execute("SELECT 1 FROM actions WHERE owner=? AND kind=? AND target=?", key).fetchone(),
            "该目标已交接或已处理，无法再暂缓")
    db.execute("""INSERT INTO hidden VALUES(?,?,?,?)
                  ON CONFLICT(owner,kind,target) DO UPDATE SET until_ts=excluded.until_ts
                  WHERE hidden.until_ts IS NOT NULL AND
                  (excluded.until_ts IS NULL OR excluded.until_ts > hidden.until_ts)""", (*key, until))


def restore(db, owner, kind, target):
    if kind == "like":
        target = "like:" + number(target.removeprefix("like:"))
    else:
        target = person_key(target) if kind == "follow" else number(target)
    key = (owner, kind, target)
    if kind == "follow":
        # A deferred new follower may now be on the baseline. Offer one more review.
        cur = db.execute("UPDATE hidden SET until_ts='' WHERE owner=? AND kind=? AND target=?", key)
    else:
        cur = db.execute("DELETE FROM hidden WHERE owner=? AND kind=? AND target=?", key)
    require(cur.rowcount, "未找到暂缓或不再推荐的目标")
    return {"restored": target, "kind": kind}
