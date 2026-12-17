"""Local comment evidence, per-thread coverage and resumable ID-only checklists."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone

from curate import (ADS, DISCOVERY, PROFILES, can_follow_back, eligible_commenter, eligible_discovery,
                    eligible_follower_post, handle, instant, is_closing, is_risky, mutual_only,
                    normalize, number, require, review_checks, string)

LABEL = dict(profile="本人主帖和置顶", mentions="提及", recent="最新回复",
             nested="楼中楼", collapsed="折叠区", recheck="轮末补查")
THREAD = ("recent", "nested", "collapsed")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mutual_followbacks (
        owner TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_scans (
        owner TEXT PRIMARY KEY, stamp TEXT, coverage TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_items (
        owner TEXT, target TEXT, root TEXT, stamp TEXT, status TEXT, digest TEXT, author_hash TEXT,
        PRIMARY KEY(owner,target))""")
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_excluded (
        owner TEXT, author_hash TEXT, PRIMARY KEY(owner,author_hash))""")
    db.execute("""CREATE TABLE IF NOT EXISTS target_checks (
        owner TEXT, mode TEXT, target TEXT, stamp TEXT, digest TEXT,
        PRIMARY KEY(owner,mode,target))""")


def mutual_revision(db, owner):
    row = db.execute("SELECT revision FROM mutual_followbacks WHERE owner=? AND enabled=1", (owner,)).fetchone()
    return row[0] if row else 0


def _author(name):
    return hashlib.sha256(handle(name).encode()).hexdigest()


def set_exclusions(db, owner, names):
    db.execute("DELETE FROM inbox_excluded WHERE owner=?", (owner,))
    db.executemany("INSERT OR IGNORE INTO inbox_excluded VALUES(?,?)",
                   [(owner, _author(name)) for name in names])


def _bundle(snapshots):
    """Validate every source before grouping. Preserve per-source capture time."""
    account, demo = handle(snapshots[0]["account"]), snapshots[0].get("demo", False)
    out = dict(account=account, demo=demo, mode="replies", sources=[], warnings=[])
    stamps = []
    for snap in snapshots:
        require(handle(snap.get("account")) == account, "快照账号不一致")
        stamp = instant(snap["as_of"])
        stamps.append(stamp)
        nested = "sources" in snap
        if nested:
            require(not any(k in snap for k in ("items", "source", "answered_ids")),
                    "sources 和单来源内容不能混用")
        parts = snap.get("sources", [snap])
        require(isinstance(parts, list) and parts, "sources 需要非空数组")
        for src in ([snap] if nested else []) + parts:
            require(isinstance(src, dict) and src.get("mode", "replies") == "replies"
                    and handle(src.get("account", account)) == account, "来源模式或账号不一致")
            flag = src.get("demo", demo) if src is not snap else src.get("demo", False)
            require(type(flag) is bool and flag is demo, "不能混用演示与真实数据")
            require(type(src.get("complete", False)) is bool, "complete 必须为布尔值")
            if "account_id" in src:
                uid = number(src["account_id"])
                require(out.setdefault("account_id", uid) == uid, "同名账号的用户 ID 不一致")
            warnings = src.get("warnings", [])
            require(isinstance(warnings, list), "warnings 需要数组")
            out["warnings"].extend(string(w, 1500) for w in warnings)
            if src is snap and nested:
                continue
            captured = instant(src.get("as_of", snap["as_of"]))
            require(captured <= stamp and "sources" not in src, "来源时间晚于快照或来源重复嵌套")
            require(isinstance(src.get("items"), list), "每个来源需要 items 数组")
            name = src.get("source") if nested else src.get("source", "legacy")
            require(string(name, 24) in (*LABEL, "legacy"), "未知评论区来源")
            out["sources"].append(dict(src, source=name, as_of=captured.isoformat(), warnings=[]))
    out["as_of"] = max(stamps).isoformat()
    return out


def combine(snapshots):
    """Coalesce replies at their first position. Never promote visits to replies."""
    require(all(isinstance(s, dict) for s in snapshots), "快照应为 JSON 对象")
    replies = [s for s in snapshots if s["mode"] == "replies"]
    if len(replies) < 2:
        return snapshots
    result = [s for s in snapshots if s["mode"] != "replies"]
    result.insert(snapshots.index(replies[0]), _bundle(replies))
    return result


def _digest(row):
    values = [row.get(k) for k in ("root_id", "root_author", "author", "text",
                                   "parent_id", "parent_author", "parent_text", "context")]
    uid = row.get("user_id")
    values.append(uid if uid and uid.isdigit() else None)
    if row.get("mode") in DISCOVERY:
        values.extend([row["post_id"], row["following"]])
    if row.get("mode") == "commenters":
        values.extend([row["following"], row["follower"]])
    if row.get("mutual_only") and row.get("mode") in ("followers", "commenters"):
        values.append("mutual_only")
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def _profile_keys(item):
    uid = item["user_id"]
    return {_author(item["author"])} | ({uid} if uid.isdigit() else set())


def _targets(item):
    if item["mode"] in PROFILES:
        # A newer profile can lack a numeric ID. Guard the old key and the visible name.
        return _profile_keys(item)
    return {item["id"]}


def _observe_negative_relation(db, owner, item, stamp):
    if item["following"] is True or item["follower"] is False or item["opt_out"]:
        for key in _profile_keys(item):
            _block_target(db, owner, "mutual", key, stamp)


def observe_targets(db, owner, stamp, rows):
    """Retain newer contrary evidence even if the new row won't pass selection."""
    stamp = instant(stamp).isoformat()
    for item in rows:
        _observe_negative_relation(db, owner, item, stamp)
        if item["mode"] in DISCOVERY:
            eligible = eligible_discovery(item)
        elif item["mode"] == "visits":
            eligible = item["following"] is True and not item["replied"]
        elif item["mode"] == "follower_posts":
            eligible = eligible_follower_post(item)
        elif item["mode"] == "commenters":
            eligible = eligible_commenter(item)
        else:
            eligible = item["follower"] is True and item["following"] is False
        ok = eligible and not item["opt_out"] and not item["needs_review"]
        signature = _digest(item) if ok else ""
        for target in _targets(item):
            db.execute("""INSERT INTO target_checks VALUES(?,?,?,?,?)
                ON CONFLICT(owner,mode,target) DO UPDATE SET stamp=excluded.stamp,
                digest=CASE WHEN excluded.stamp=target_checks.stamp AND excluded.digest<>target_checks.digest
                            THEN '' ELSE excluded.digest END
                WHERE excluded.stamp>=target_checks.stamp""",
                       (owner, item["mode"], target, stamp, signature))
        # Opposite actions can be checked in different snapshots. A newer explicit
        # negative observation invalidates the other handoff, never authorizes it.
        deny = item["opt_out"] or item["needs_review"] or is_risky(item["text"], item["context"])
        if deny or item["following"] is True:
            others = PROFILES if item["mode"] in PROFILES else ("commenters",)
            for mode in others:
                if mode != item["mode"]:
                    for key in _profile_keys(item):
                        _block_target(db, owner, mode, key, stamp)
        if item["mode"] in DISCOVERY:
            post = item["post_id"]
            if deny or item["liked"] is True:
                _block_target(db, owner, "discover_likes", "like:" + post, stamp)
            if deny or item["replied"] is True:
                _block_target(db, owner, "discover_posts", post, stamp)
            if deny or item["following"] is True:
                _block_target(db, owner, "discover_profiles", _author(item["author"]), stamp)


def _block_target(db, owner, mode, target, stamp):
    db.execute("""INSERT INTO target_checks VALUES(?,?,?,?,'')
                  ON CONFLICT(owner,mode,target) DO UPDATE SET stamp=excluded.stamp,digest=''
                  WHERE excluded.stamp>=target_checks.stamp""", (owner, mode, target, stamp))


def _merge(db, owner, target, records, answered, account):
    """Keep one whole observation. Never reconstruct a sendable row from fragments."""
    rows = [r for _, _, r in records]
    latest = max(ts for ts, _, _ in records)
    fresh = any(ts == latest and rechecked for ts, rechecked, _ in records)
    own = [r for r in rows if r["root_author"] == account and r["author"] != account]
    item = dict((own or rows)[0])
    for field in ("identity", "mode", "kind", "url", "receipt", "draft", "memory", "status"):
        item.pop(field, None)
    uids = {r["user_id"] for r in rows if r["user_id"].isdigit()}
    conflict = len(uids) > 1 or len({_digest(dict(r, user_id=None)) for r in rows}) > 1
    if len(uids) == 1 and not conflict:
        item["user_id"] = next(iter(uids))
    elif not item["user_id"].isdigit():
        del item["user_id"]
    item["needs_review"] = conflict or any(r["needs_review"] for r in rows)
    item["opt_out"] = any(r["opt_out"] for r in rows)
    if any(r.get("mutual_only") for r in rows):
        item["mutual_only"] = True
    if any("resolved" in r for r in rows):
        item["resolved"] = max((r["resolved"] for r in rows if r.get("resolved") is not None), default=None)
    item["replied"] = (True if answered or any(r["replied"] for r in rows)
                       else None if any(r["replied"] is None for r in rows) else False)
    if not own:
        db.execute("""UPDATE inbox_items SET status='conflict'
                      WHERE owner=? AND target=? AND status IN ('open','review','mutual')""", (owner, target))
        return item
    signature = _digest(item)
    body = re.sub(r"^(?:@[A-Za-z0-9_]{1,15}\s+)+", "", item["text"].strip()).strip()
    old = db.execute("SELECT stamp,status,digest FROM inbox_items WHERE owner=? AND target=?",
                     (owner, target)).fetchone()
    previous = old[1] if old else ""
    if old and not (fresh and latest > old[0]):
        conflict |= previous == "conflict" or old[2] not in (signature, _digest(dict(item, user_id=None)))
        if previous == "review" or latest < old[0]:
            item["needs_review"] = True
    if previous == "answered":
        item["replied"] = True
    if previous == "blocked":
        item["opt_out"] = True
    if item["replied"]:
        status = "answered"
    elif item["opt_out"]:
        status = "blocked"
    elif conflict:
        item["needs_review"] = True
        status = "conflict"
    elif not body or is_closing(body, "replies", item) or ADS.search(body):
        status = "ignored"
    elif mutual_only(item, "replies", body):
        # Keep requests out of the normal open queue when the account preference is off.
        relations = {(r["follower"], r["following"]) for ts, _, r in records
                     if ts == latest and (r["follower"] is not None or r["following"] is not None)}
        item["follower"], item["following"] = relations.pop() if len(relations) == 1 else (None, None)
        status = "mutual" if can_follow_back(item) and not ADS.search(item["context"]) else "ignored"
        if review_checks(item, "replies"):
            item["needs_review"] = True
    elif review_checks(item, "replies"):
        item["needs_review"] = True
        status = "review"
    else:
        status = "open"
    if old:
        latest = max(latest, old[0])
    db.execute("INSERT OR REPLACE INTO inbox_items VALUES(?,?,?,?,?,?,?)",
               (owner, target, item["root_id"], latest, status, signature, _author(item["author"])))
    return item


def _coverage(db, owner, batch, roots, duplicates, prior):
    gaps, checks = [], {}
    newest = max(instant(part["as_of"]) for part in batch["sources"])
    for part in batch["sources"]:
        name = part.get("source")
        if name == "legacy":
            gaps.append("旧快照缺少来源，无法核对评论区覆盖范围")
            continue
        root = number(part.get("root_id")) if name in THREAD else ""
        complete = part.get("complete", False)
        left = part.get("remaining", 0 if complete else None)
        require(left is None or type(left) is int and left >= 0,
                "remaining 应为非负整数或 null")
        require(not complete or left == 0, "仍有未展开项不能标记完成")
        if root:
            roots.add(root)
        if name == "profile":
            require(isinstance(part.get("roots"), list), "profile 需要本人主帖 ID 数组 roots")
            roots.update(number(r) for r in part["roots"])
            if "pinned_id" not in part:
                complete = False
            elif part["pinned_id"] is not None:
                roots.add(number(part["pinned_id"]))
        if name == "recheck" and instant(part["as_of"]) < newest:
            complete = False
        key = name, root
        stamp = part["as_of"]
        if key in checks:
            prev = checks[key]
            stamp = max(stamp, prev["as_of"])
            complete &= prev["complete"]
            left = max(left or 0, prev["remaining"] or 0) or (0 if complete else None)
        checks[key] = dict(source=name, root_id=root, as_of=stamp,
                           complete=complete, remaining=left)
        if name == "profile":
            checks[key]["roots"] = part["roots"]
            if "pinned_id" in part:
                checks[key]["pinned_id"] = part["pinned_id"]

    # A recheck joined to the same round can complete earlier work. Never inherit
    # positive coverage from an independent round, even for the same account.
    if prior:
        for entry in prior["checks"]:
            key = entry["source"], entry["root_id"]
            if key not in checks or entry["as_of"] > checks[key]["as_of"]:
                checks[key] = dict(entry)
            if entry["root_id"]:
                roots.add(entry["root_id"])
            roots.update(entry.get("roots", []))
            if entry.get("pinned_id"):
                roots.add(entry["pinned_id"])
        for todo in prior["pending_sources"]:
            if todo["root_id"]:
                roots.add(todo["root_id"])
        last = checks.get(("recheck", ""))
        if last and last["as_of"] < max(c["as_of"] for c in checks.values()):
            last["complete"] = False

    expected = [("profile", ""), ("mentions", ""), ("recheck", "")]
    expected.extend((s, root) for root in sorted(roots) for s in THREAD)
    missing = {k: dict(source=k[0], root_id=k[1], remaining=None) for k in expected}
    old = db.execute("SELECT stamp,coverage FROM inbox_scans WHERE owner=?", (owner,)).fetchone()
    if old:
        for todo in json.loads(old[1])["pending_sources"]:
            missing[todo["source"], todo["root_id"]] = todo
    for key, row in checks.items():
        earlier = missing.get(key, {})
        if row["as_of"] >= earlier.get("as_of", ""):
            if row["complete"]:
                missing.pop(key, None)
            else:
                missing[key] = dict(row, remaining=row["remaining"] or earlier.get("remaining"))
    for entry in missing.values():
        name, root, n = entry["source"], entry["root_id"], entry["remaining"]
        gaps.append((f"主帖 {root} · " if root else "") + LABEL[name] +
                    (f"还有 {n} 项未展开" if n else "待补查"))
    conflicts = [target for (target,) in db.execute(
        "SELECT target FROM inbox_items WHERE owner=? AND status='conflict' ORDER BY target", (owner,))]
    gaps.extend(f"留言 {target} 证据冲突，回原楼复核" for target in conflicts)
    if old and batch["as_of"] < old[0]:
        gaps.append("快照早于检查点，不能用旧快照确认本轮已查完")
    report = dict(status="partial" if gaps else "visible_checked", gaps=list(dict.fromkeys(gaps)),
                  checked=list(dict.fromkeys(LABEL[s] for s, _ in checks)), checks=list(checks.values()),
                  unexpanded=sum(v["remaining"] or 0 for v in missing.values()),
                  pending_sources=list(missing.values()), duplicates=duplicates, conflicts=conflicts)
    if not old or batch["as_of"] >= old[0]:
        db.execute("INSERT OR REPLACE INTO inbox_scans VALUES(?,?,?)",
                   (owner, batch["as_of"], json.dumps(report)))
    return report


def prepare(db, snapshot, prior=None):
    if snapshot["mode"] != "replies":
        return snapshot
    batch = _bundle([snapshot])
    account = batch["account"]
    owner = ("demo/" if batch["demo"] else "live/") + account
    grouped, roots, answered = defaultdict(list), set(), set()
    newest = max(part["as_of"] for part in batch["sources"])
    for part in batch["sources"]:
        _, _, rows = normalize({**batch, **part, "mode": "replies"})
        name = part.get("source")
        ids = part.get("answered_ids", [])
        require(isinstance(ids, list), "answered_ids 需要数组")
        answered.update(number(target) for target in ids)
        rechecked = name == "recheck" and part.get("complete", False) and part["as_of"] == newest
        for row in rows:
            if name in THREAD:
                require(row["root_id"] == part.get("root_id") and row["root_author"] == account,
                        "按主帖采集的留言须在对应本人主帖内")
            if row["root_author"] == account:
                roots.add(row["root_id"])
                _observe_negative_relation(db, owner, row, part["as_of"])
                if row["opt_out"] or row["following"] is True:
                    for key in _profile_keys(row):
                        _block_target(db, owner, "commenters", key, part["as_of"])
            grouped[row["id"]].append((part["as_of"], rechecked, row))
    items = [_merge(db, owner, target, records, target in answered, account)
             for target, records in grouped.items()]
    for target in answered:
        db.execute("""INSERT INTO inbox_items VALUES(?,?,NULL,?,'answered','',NULL)
                      ON CONFLICT(owner,target) DO UPDATE SET status='answered'""",
                   (owner, target, batch["as_of"]))
    report = _coverage(db, owner, batch, roots,
                       sum(len(group) - 1 for group in grouped.values()), prior)
    batch.pop("sources")
    return dict(batch, items=items, complete=False, coverage=report,
                warnings=list(dict.fromkeys(batch["warnings"] + report["gaps"])))


def assert_replied_source(db, owner, source):
    """A later opt-out, edited comment or changed author invalidates the profile handoff."""
    current = db.execute("SELECT status,digest FROM inbox_items WHERE owner=? AND target=?",
                         (owner, source["id"])).fetchone()
    require(current and current[0] in ("open", "answered", "mutual") and current[1] == _digest(source),
            "后续留言证据有变，重新核对原楼")


def assert_current(db, owner, item):
    if mutual_only(item, item.get("mode", "replies")):
        require(item.get("mutual_revision") and item["mutual_revision"] == mutual_revision(db, owner),
                "互粉号回关已关闭或设置有变，请重新核对")
        require(can_follow_back(item) and not any(db.execute(
            "SELECT 1 FROM target_checks WHERE owner=? AND mode='mutual' AND target=? AND stamp>=?",
            (owner, key, item["mutual_checked_at"])).fetchone() for key in _profile_keys(item)),
            "互粉号关系已变化，请重新确认对方已关注且本人尚未关注")
    require(not db.execute("SELECT 1 FROM inbox_excluded WHERE owner=? AND author_hash=?",
                           (owner, _author(item["author"]))).fetchone(), "已列入排除名单")
    if item.get("mode", "replies") != "replies":
        for target in _targets(item):
            latest = db.execute("SELECT digest,stamp FROM target_checks WHERE owner=? AND mode=? AND target=?",
                                (owner, item["mode"], target)).fetchone()
            require(not latest or latest[0] == _digest(item),
                    "后续快照的关注关系、回复状态或内容有变，请回原楼核对")
        if item["mode"] in PROFILES or item["mode"] == "discover_likes":
            return
        # A later observation from a different comment route needs a fresh review.
        updates = db.execute("""SELECT stamp FROM target_checks WHERE owner=? AND mode<>? AND target=?
                             AND mode IN ('visits','follower_posts','discover_posts')""",
                             (owner, item["mode"], item["id"]))
        require(all(latest and latest[1] > change[0] for change in updates),
                "同一原帖有更新或冲突的关系记录，请复核")
    row = db.execute("SELECT status,digest FROM inbox_items WHERE owner=? AND target=?",
                     (owner, item["id"])).fetchone()
    require(not row or row[0] in ("open", "mutual") and row[1] == _digest(item),
            "后续查到已回、谢绝互动或证据有变，请重新核对原楼")


def add_cli(sub):
    option = sub.add_parser("mutual", help="查看或切换当前账号的互粉号回关偏好，不联网")
    option.add_argument("account")
    option.add_argument("--demo", action="store_true")
    choice = option.add_mutually_exclusive_group()
    choice.add_argument("--on", action="store_true", help="纳入已关注本人、本人未回关的互粉号")
    choice.add_argument("--off", action="store_true", help="跳过纯互粉号，保留现有关注关系")
    parser = sub.add_parser("inbox", help="查看上次评论区检查点和待补查 ID")
    parser.add_argument("account")
    parser.add_argument("--demo", action="store_true")


def run(db, args):
    account = handle(args.account)
    owner = ("demo/" if args.demo else "live/") + account
    row = db.execute("SELECT stamp,coverage FROM inbox_scans WHERE owner=?", (owner,)).fetchone()
    pending = db.execute("""SELECT i.target AS id, i.root AS root_id, i.stamp AS as_of, i.status
        FROM inbox_items i WHERE i.owner=? AND (i.status IN ('open','review','conflict')
                                                OR (i.status='mutual' AND ?))
        AND NOT EXISTS (SELECT 1 FROM inbox_excluded WHERE owner=i.owner AND author_hash=i.author_hash)
        AND NOT EXISTS (SELECT 1 FROM actions WHERE owner=i.owner AND kind='comment' AND target=i.target)
        AND NOT EXISTS (SELECT 1 FROM hidden WHERE owner=i.owner AND kind='comment' AND target=i.target
                        AND (until_ts IS NULL OR until_ts>?))
        ORDER BY i.stamp,i.target""", (owner, bool(mutual_revision(db, owner)), datetime.now(timezone.utc).isoformat()))
    return dict(account=account, demo=args.demo, as_of=row[0] if row else None,
                coverage=json.loads(row[1]) if row else None, pending=[dict(p) for p in pending])
