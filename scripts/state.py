"""Transactional local rounds. An unknown action holds its slot across restarts."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

import inbox
import journal
import pace
import voice
from curate import (DISCOVERY, GardenError, action_key, action_kind, check_config, handle, instant, is_risky, mutual_only, normalize,
                    number, person_key, require, select, string)


def now():
    return datetime.now(timezone.utc)


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def namespace(account, demo):
    return ("demo/" if demo else "live/") + handle(account)


def connect(home):
    home = Path(home).expanduser()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(home / "garden.sqlite3", isolation_level=None, timeout=8)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA secure_delete = ON;
        CREATE TABLE IF NOT EXISTS rounds (
            sid TEXT PRIMARY KEY, owner TEXT, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS actions (
            owner TEXT, kind TEXT, target TEXT, uid TEXT, sid TEXT, state TEXT,
            ts TEXT, receipt TEXT, fingerprint TEXT,
            PRIMARY KEY(owner,kind,target));
        CREATE UNIQUE INDEX IF NOT EXISTS confirmed_receipts ON actions(owner,receipt)
            WHERE state='done' AND kind='comment';
        CREATE TABLE IF NOT EXISTS baselines (
            owner TEXT PRIMARY KEY, ts TEXT, uids TEXT, complete INTEGER);
    """)
    journal.setup(db)
    pace.setup(db)
    inbox.setup(db)
    voice.setup(db)
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def scope(r):
    return namespace(r["account"], r["demo"])


def mutual(db, account, demo=False, enabled=None):
    """Keep the preference per owner. A real change invalidates earlier unsubmitted selections."""
    owner = namespace(account, demo)
    require(enabled is None or type(enabled) is bool, "开关只能是布尔值")
    with transaction(db) if enabled is not None else nullcontext():
        if enabled is not None:
            db.execute("""INSERT INTO mutual_followbacks VALUES(?,?,1)
                ON CONFLICT(owner) DO UPDATE SET enabled=excluded.enabled,revision=revision+1
                WHERE enabled<>excluded.enabled""", (owner, enabled))
        return dict(account=handle(account), demo=demo, mutual_followback=bool(inbox.mutual_revision(db, owner)))


def get(db, sid):
    row = db.execute("SELECT data FROM rounds WHERE sid=?", (sid,)).fetchone()
    require(row, "找不到该轮次，请核对 --home 和轮次编号")
    r = json.loads(row["data"])
    # A v0.1 round could have dropped the parent identified by the reader.
    for item in r["items"]:
        if item["mode"] == "replies" and item["status"] == "ready" and not item.get("parent_id"):
            item.update(status="review", reason="缺少直接父楼，请重新核对语境")
    if r["status"] == "active" and instant(r["expires"]) <= now():
        r["status"] = "expired"
    return r


def save(db, r):
    db.execute("DELETE FROM next_turns WHERE sid=?", (r["session"],))
    r["version"] += 1
    db.execute("UPDATE rounds SET data=? WHERE sid=?", (dump(r), r["session"]))


def note(db, account, uid, author, text, promise, demo=False):
    owner = namespace(account, demo)
    uid = person_key(uid)
    with transaction(db):
        result = journal.append(db, owner, uid, author, text, promise, now())
        journal.refresh(db, owner, uid, save)
    return result


def notes_for(db, owner, pending=False):
    return journal.notes(db, owner, pending)


def resolve(db, account, note_id, demo=False):
    owner = namespace(account, demo)
    with transaction(db):
        uid = journal.resolve(db, owner, note_id, now())
        journal.refresh(db, owner, uid, save)
    return {"resolved": note_id, "user_id": uid}


def forget(db, account, uid, demo=False):
    owner = namespace(account, demo)
    uid = person_key(uid)
    with transaction(db):
        db.execute("DELETE FROM memories WHERE owner=? AND uid=?", (owner, uid))
        db.execute("DELETE FROM incoming WHERE owner=? AND uid=?", (owner, uid))
        db.execute("DELETE FROM episodes WHERE owner=? AND uid=?", (owner, uid))
        journal.refresh(db, owner, uid, save, forget=True)
    return {"forgot_note": uid, "receipts_preserved": True}


def begin(db, snapshot, cfg, *, allow=None, existing=False, join=None,
          match=(), top=None, drafts=None):
    check_config(cfg)
    for value in (top, drafts):
        require(value is None or type(value) is int and value >= 0, "候选和草稿上限须为非负整数")
    with nullcontext() if db.in_transaction else transaction(db):
        previous = get(db, join) if join else None
        prior_scan = None
        if isinstance(snapshot, dict) and snapshot.get("mode") == "replies":
            if previous:
                prior_scan = next((s["coverage"] for s in reversed(previous["sources"])
                                   if s.get("coverage")), None)
            snapshot = inbox.prepare(db, snapshot, prior_scan)
        account, mode, rows = normalize(snapshot)
        demo = snapshot.get("demo", False)
        owner = namespace(account, demo)
        require(allow is None or allow == action_kind(mode),
                "动作授权与快照不匹配，评论、点赞、关注需分别授权")
        require(not existing or mode == "followers", "--include-existing 仅适用于回访")
        if mode == "follower_posts":
            require(previous and allow == "comment" and len(rows) == 1,
                    "新粉原帖须单条加入原回访轮次并单独授权评论")
        if mode == "commenters":
            require(previous and len(rows) == 1, "留言者主页须逐个加入已确认回复的原轮次")
        warnings = [string(x, 1500) for x in snapshot.get("warnings", [])]
        at = now()
        remember = cfg.get("auto_memory", True)
        account_id = number(snapshot["account_id"]) if "account_id" in snapshot else None
        if previous:
            active(previous)
            remember = previous.get("auto_memory", False) and remember
            previous["auto_memory"] = remember
            require(scope(previous) == owner, "不能把不同账号或演示与真实数据加入同一轮")
            require(not account_id or not previous.get("account_id") or account_id == previous["account_id"],
                    "同名账号的用户 ID 不一致，不能合并")
            if account_id:
                previous["account_id"] = account_id
            cfg = {**cfg, "limits": previous["limits"], "exclude": cfg["exclude"] + previous["exclusions"]}
        if allow == "like":
            require(cfg["limits"].get("likes", 0) > 0, "须在开轮时明确点赞上限")
        inbox.set_exclusions(db, owner, cfg["exclude"])
        if mode == "follower_posts":
            check_follower(db, previous, rows[0])
            require(all(instant(snapshot["as_of"]) >= instant(s["as_of"])
                        for s in previous["sources"] if s["mode"] == "followers"),
                    "原帖检查早于粉丝快照，请复核")
        if mode == "commenters":
            profile = rows[0]
            source = commenter_source(db, previous, profile)
            require(instant(source["confirmed_at"]) <= instant(snapshot["as_of"]) <= at,
                    "请在确认回复之后重新查看留言者主页并记录实际时间")
            profile.update(comment_url=source["url"], reply_url=source["receipt"])
            if source.get("mutual_only") or mutual_only(source, "replies"):
                profile["mutual_only"] = True
        if mode != "replies":
            inbox.observe_targets(db, owner, snapshot["as_of"], rows)
        history = dict(actions={tuple(a) for a in db.execute(
                           "SELECT kind,target FROM actions WHERE owner=?", (owner,))},
                       hidden=journal.hidden(db, owner), deferred=set(),
                       mutual_revision=inbox.mutual_revision(db, owner), observed_at=instant(snapshot["as_of"]).isoformat(),
                       relations=journal.relations(db, owner, at, cfg["quiet_days"]))
        if mode == "commenters" and (
                any(i["kind"] == "follow" and i["author"] == profile["author"] for i in previous["items"])
                or db.execute("SELECT 1 FROM actions WHERE owner=? AND kind='follow' AND receipt=?",
                              (owner, profile["url"])).fetchone()):
            history["actions"].add(("follow", profile["id"]))
        baseline = None
        if mode == "followers":
            old = db.execute("SELECT * FROM baselines WHERE owner=?", (owner,)).fetchone()
            stamp = instant(snapshot["as_of"])
            complete = snapshot.get("complete", False)
            if old:
                baseline = set(json.loads(old["uids"]))
                require(existing or stamp >= instant(old["ts"]), "快照早于已有基线，拒绝倒退")
            elif not existing:
                warnings.append("首次建立粉丝基线。要复查现有粉丝请明确使用 --include-existing。")
            if not complete or (old and not old["complete"]):
                warnings.append("粉丝覆盖不全，差集只能称为新观察到的账号。")
            current = {i["user_id"] for i in rows if i["follower"] is True}
            if not complete:
                current |= baseline or set()
            if not old or stamp > instant(old["ts"]):
                db.execute("INSERT OR REPLACE INTO baselines VALUES(?,?,?,?)",
                           (owner, stamp.isoformat(), dump(sorted(current)), int(complete)))
        items, profiles, skips = select(account, mode, rows, cfg, journal.recall(db, owner),
              history, baseline, existing, at, previous["items"] if previous else (),
              previous["profile_ids"] if previous else (), match, top)
        if any(i["identity"] == "handle" for i in items):
            warnings.append("部分作者只有 @用户名，暂存的同名往来可能属于他人。交接前请核对原楼与主页。")
        if history["deferred"]:
            db.executemany("INSERT OR IGNORE INTO hidden VALUES(?,'follow',?,'')",
                           [(owner, uid) for uid in history["deferred"]])
            warnings.append(f"{len(history['deferred'])} 位新观察到的粉丝因上限留待下轮，须重新确认关系。")
        if mode == "replies" and remember:
            journal.observe(db, owner, account, items, at)
            journal.observe_followups(db, owner, account, rows, at, cfg["exclude"])
            updated = journal.relations(db, owner, at, cfg["quiet_days"])
            for item in items:
                if item["user_id"] in updated:
                    item["relationship"] = updated[item["user_id"]]
        for item in items:
            item["authorized"] = allow is not None
            # Expired snoozes are consumed only on an actual return to the queue.
            db.execute("""DELETE FROM hidden WHERE owner=? AND kind=? AND target=?
                          AND until_ts IS NOT NULL AND until_ts<=?""",
                       (owner, item["kind"], item["id"], at.isoformat()))
        source = {"mode":mode, "as_of":snapshot["as_of"], "selected":len(items)}
        if mode == "replies":
            source["coverage"] = snapshot["coverage"]
            if snapshot["coverage"]["duplicates"]:
                skips["同一留言重复"] = snapshot["coverage"]["duplicates"]
        if previous:
            if mode != previous["mode"]:
                previous["mode"] = "mixed"
            previous["sources"].append(source)
            previous["exclusions"] = sorted(set(cfg["exclude"]))
            previous["items"].extend(items)
            previous["profile_ids"] = sorted(profiles)
            previous["used"]["profiles"] = len(profiles)
            if allow and allow not in previous["enabled"]:
                previous["enabled"].append(allow)
            if prior_scan:
                previous["warnings"] = [w for w in previous["warnings"] if w not in prior_scan["gaps"]]
            previous["warnings"] = list(dict.fromkeys(previous["warnings"] + warnings))
            for why, amount in skips.items():
                previous["filtered"][why] = previous["filtered"].get(why, 0) + amount
            save(db, previous)
            return previous
        r = dict(session=secrets.token_hex(6), account=account, mode=mode, demo=demo,
                 auto_memory=remember,
                 as_of=snapshot["as_of"], status="active", started=at.isoformat(),
                 expires=(at + timedelta(minutes=cfg["limits"]["minutes"])).isoformat(),
                 version=1, enabled=[allow] if allow else [], limits=cfg["limits"],
                 sources=[source], profile_ids=sorted(profiles), draft_limit=drafts, exclusions=cfg["exclude"],
                 used=dict(comments=0, follows=0, profiles=len(profiles)), persona=cfg["persona"],
                 items=items, warnings=warnings, filtered=skips)
        if account_id:
            r["account_id"] = account_id
        if r["limits"].get("likes", 0):
            r["used"]["likes"] = 0
        db.execute("INSERT INTO rounds VALUES(?,?,?)", (r["session"], owner, dump(r)))
        return r


def find(r, target):
    target = action_key(target)
    row = next((i for i in r["items"] if i["id"] == target), None)
    require(row is not None, "该目标不在本轮候选中")
    return row


def active(r):
    require(r["status"] == "active" and instant(r["expires"]) > now(), "轮次已结束或到期")


def edit(db, sid, changes, page=None):
    with transaction(db):
        r = get(db, sid)
        require(r["status"] != "closed", "轮次已关闭")
        if page is not None:
            require(page["session"] == sid and page["account"] == r["account"] and
                    page["version"] == r["version"], "审阅版本不匹配，请重新导出页面")
        seen = set()
        require(isinstance(changes, list), "修改应为数组")
        for change in changes:
            require(isinstance(change, dict) and change.keys() <= {
                "id", "draft", "skip", "review", "snooze_days", "dismiss"}, "未知的修改字段")
            item = find(r, change["id"])
            require(item["status"] == "ready" and item["id"] not in seen, "仅能修改未处理候选一次")
            seen.add(item["id"])
            draft = string(change.get("draft", item["draft"]), 25000).strip()
            require(item["kind"] == "comment" or not draft, "关注和点赞不接受评论正文")
            skip = change.get("skip", False)
            dismiss = change.get("dismiss", False)
            days = change.get("snooze_days")
            require(all(type(flag) is bool for flag in (skip, dismiss, change.get("review", False))),
                    "跳过、待核和不再推荐只接受布尔值")
            require(days is None or type(days) is int and 1 <= days <= 365, "暂缓天数须为 1 到 365")
            require(not (days and dismiss) and (skip or not (days or dismiss))
                    and not (skip and change.get("review")), "跳过选项冲突")
            item["draft"] = draft
            if skip:
                item["status"] = "skipped"
                if days or dismiss:
                    until = (now() + timedelta(days=days)).isoformat() if days else None
                    journal.hide(db, scope(r), item, until)
                    if days:
                        item.update(snooze_days=days, snoozed_until=until)
                    else:
                        item["dismiss"] = True
            elif is_risky(draft) or change.get("review") is True:
                item["status"] = "review"
                item["reason"] = "草稿或语境待独立核验"
        require(r["draft_limit"] is None or sum(bool(i["draft"]) for i in r["items"]) <= r["draft_limit"],
                "超出草稿数量上限，未合入本批修改")
        if seen:
            save(db, r)
        return r


def fingerprint(item):
    if item["kind"] != "comment":
        return ""
    return hashlib.sha256("".join(item["draft"].casefold().split()).encode()).hexdigest()


def confirmation(r, item):
    material = [r["account"], r["session"], r["version"], item]
    return hashlib.sha256(dump(material).encode()).hexdigest()[:12]


def within_person_limit(r, item):
    count = sum(1 for x in r["items"] if (x["user_id"] == item["user_id"] or x["author"] == item["author"]) and
                x["status"] in ("reserved", "done"))
    return count < r["limits"]["per_person"]


def check_follower(db, r, post):
    profile = next((i for i in r["items"] if i.get("mode") == "followers"
                    and i["author"] == post["author"] and i["user_id"] == post["user_id"]), None)
    require(profile and profile["status"] == "ready" and profile["follower"] is True
            and profile["following"] is False, "本轮没有匹配且可复核的未关注粉丝")
    current_target(db, r, profile)
    require(not db.execute("""SELECT 1 FROM actions WHERE owner=? AND kind='follow'
                              AND (uid=? OR receipt=?)""",
                           (scope(r), profile["user_id"], profile["url"])).fetchone(),
            "已有关注操作，请重新核对关系")


def commenter_source(db, r, profile):
    """A follow can only refer to our confirmed reply to this author on our own thread."""
    source = find(r, profile["comment_id"])
    require(source["mode"] == "replies" and source["root_author"] == r["account"]
            and source["kind"] == "comment" and source["status"] == "done" and source["receipt"]
            and source["author"] == profile["author"] and source["user_id"] == profile["user_id"]
            and source["following"] is not True and not source["opt_out"],
            "须匹配本轮本人主帖下已回复且未关注的同一留言者")
    owner = scope(r)
    require(db.execute("""SELECT 1 FROM actions WHERE owner=? AND sid=? AND kind='comment'
                         AND target=? AND uid=? AND state='done' AND receipt=?""",
                       (owner, r["session"], source["id"], source["user_id"],
                        source["receipt"].lower())).fetchone(), "缺少对应的本人回复回执")
    inbox.assert_replied_source(db, owner, source)
    return source


def with_status(db, r):
    gate = pace.status(db, scope(r), now(), requester=r["session"])
    brief = {k: gate[k] for k in ("ready", "interval_seconds", "retry_after", "next_time",
                                   "clock_behind", "latest_required")}
    if "turn" in gate:
        brief["turn"] = gate["turn"]
    if "focus" in gate:
        brief["focus"] = gate["focus"]
    r = {k: v for k, v in r.items() if k != "_handoff"}
    display = []
    for item in r["items"]:
        if item["status"] == "ready":
            try:
                current_target(db, r, item)
            except GardenError as exc:
                item = dict(item, status="review", reason=str(exc))
        display.append(item)
    return {**r, "items": display, "mutual_followback": bool(inbox.mutual_revision(db, scope(r))),
            "pace": {**brief, "pending": bool(gate["pending"])}}


def preview(r):
    copy = {**r, "items": [dict(x) for x in r["items"]]}
    copy.pop("_handoff", None)
    copy.pop("profile_ids", None)
    copy.pop("exclusions", None)
    for item in copy["items"]:
        if (r.get("pace", {}).get("ready", True) and r["status"] == "active"
                and all(r.get("pace", {}).get(name, {}).get("target", item["id"]) == item["id"]
                        for name in ("turn", "focus"))
                and item["status"] == "ready" and item["authorized"]
                and (item["kind"] in ("follow", "like") or item["draft"]) and within_person_limit(r, item)
                and r["used"][item["kind"] + "s"] < r["limits"][item["kind"] + "s"]):
            item["check"] = confirmation(r, item)
    return copy


def verify(r, target, check):
    active(r)
    item = find(r, target)
    kind = item["kind"]
    require(item["authorized"] and kind in r["enabled"], "本轮只看或未获该动作授权")
    require(item["status"] == "ready", "待核、已跳过或已处理，不能执行")
    require(kind in ("follow", "like") or item["draft"].strip(), "请先写入最终回复")
    require(confirmation(r, item) == check, "目标或版本发生变化，请复查")
    require(r["used"][kind + "s"] < r["limits"][kind + "s"], "该类动作额度已满")
    require(within_person_limit(r, item), "已达单人上限")
    return item


def current_target(db, r, item):
    owner, kind = scope(r), item["kind"]
    inbox.assert_current(db, owner, item)
    if item.get("mode") == "follower_posts":
        check_follower(db, r, item)
    if item.get("mode") == "commenters":
        commenter_source(db, r, item)
    hidden = db.execute("SELECT until_ts FROM hidden WHERE owner=? AND kind=? AND target=?",
                        (owner, kind, item["id"])).fetchone()
    require(not hidden or (hidden[0] is not None and hidden[0] <= now().isoformat()),
            "已在另一轮暂缓或不再推荐")


def wait_turn(db, sid, target):
    """Request a single non-renewable turn during another round's cooldown."""
    with transaction(db):
        r = get(db, sid)
        owner, at = scope(r), now()
        item = find(r, target)
        verify(r, target, confirmation(r, item))
        current_target(db, r, item)
        g = pace.status(db, owner, at)
        require(not g["pending"] and "turn" not in g and not g["clock_behind"]
                and g["source"] == "garden" and g["next_time"],
                "只在其他轮次确认后的冷却期内轮候，先查看 pace 和现有在途项")
        require(db.execute("""SELECT 1 FROM actions WHERE owner=? AND ts=?
            AND state='done' AND sid<>?""", (owner, g["last_at"], sid)).fetchone(),
            "上一项由本轮完成，请给其他轮次机会")
        earliest = instant(g["next_time"])
        expires = min(instant(r["expires"]), earliest + timedelta(seconds=pace.TURN_SECONDS))
        require(expires > earliest, "轮次将在下次复查前到期")
        db.execute("INSERT OR REPLACE INTO next_turns VALUES(?,?,?,?,?,?)",
                   (owner, sid, item["id"], g["last_at"], g["interval_seconds"], expires.isoformat()))
        return pace.status(db, owner, at, requester=sid)["turn"]


def available(db, r, item):
    owner, kind = scope(r), item["kind"]
    pace.require_ready(db, owner, now(), requester=r["session"], target=item["id"])
    current_target(db, r, item)
    if kind == "follow":
        require(not db.execute("SELECT 1 FROM actions WHERE owner=? AND kind='follow' AND receipt=?",
                               (owner, item["url"])).fetchone(), "这个主页已有关注回执，先核对关系变化")
    require(not db.execute("SELECT 1 FROM actions WHERE owner=? AND kind=? AND target=?",
                           (owner, kind, item["id"])).fetchone(), "其他轮次已处理该目标")
    fp = fingerprint(item)
    if fp:
        require(not db.execute("SELECT 1 FROM actions WHERE sid=? AND fingerprint=?",
                               (r["session"], fp)).fetchone(), "本轮已有相同回复")
    return fp


def focus(db, sid, target, release=None):
    """Serialize managed browser visits before the first page change, without spending quota."""
    with transaction(db):
        r = get(db, sid)
        owner, at = scope(r), now()
        item = find(r, target)
        key = (owner, sid, item["id"])
        if release is not None:
            require(item["status"] != "reserved", "已有在途操作，先核对回执")
            digest = hashlib.sha256(release.encode()).hexdigest()
            # Keep just the owner as a marker that this account uses managed tabs.
            changed = db.execute("""UPDATE browser_focus SET sid=NULL,target=NULL,digest=NULL,until_ts=NULL
                WHERE owner=? AND sid=? AND target=? AND digest=?""", (*key, digest)).rowcount
            require(changed, "当前项或页面凭据不匹配，不能释放其他任务")
            return dict(released=True)
        require(not pace.current_focus(db, owner, at), "已有浏览中的单项，先返回列表或关闭临时页")
        verify(r, target, confirmation(r, item))
        available(db, r, item)
        until = min(at + timedelta(seconds=pace.FOCUS_SECONDS), instant(r["expires"]))
        token = secrets.token_hex(16)
        db.execute("INSERT OR REPLACE INTO browser_focus VALUES(?,?,?,?,?)",
                   (*key, hashlib.sha256(token.encode()).hexdigest(), until.isoformat()))
        return dict(job=dict(session=sid, account=r["account"], id=item["id"], kind=item["kind"],
                             url=item["url"]), demo=r["demo"], until=until.isoformat(), focus=token)


def reserve(db, sid, target, check, *, latest=None, browser=True, expected_interval=None, focus_key=None):
    initial = get(db, sid)
    checked = verify(initial, target, check)
    require(browser or checked["mode"] not in DISCOVERY, "英文区串门仅支持逐项网页核对")
    require(browser or checked["mode"] != "commenters", "留言者关注仅支持逐项网页核对")
    observation = None if initial["demo"] else pace.observe(db, scope(initial), latest)
    with transaction(db):
        r = get(db, sid)
        item = verify(r, target, check)
        owner, kind = scope(r), item["kind"]
        fp = available(db, r, item)
        at = now()
        managed = browser and db.execute("SELECT 1 FROM browser_focus WHERE owner=?", (owner,)).fetchone()
        if focus_key is not None or managed or pace.current_focus(db, owner, at):
            require(browser and isinstance(focus_key, str) and db.execute(
                """SELECT 1 FROM browser_focus WHERE owner=? AND sid=? AND target=?
                   AND digest=? AND until_ts>?""",
                (owner, sid, item["id"], hashlib.sha256(focus_key.encode()).hexdigest(), at.isoformat())
                ).fetchone(), "页面凭据不匹配或已到期，先收尾再复核")
        ts = at.isoformat()
        result = {}
        if not r["demo"]:
            gate = pace.consume(db, owner, observation, at, r["expires"], requester=sid)
            require(expected_interval is None or expected_interval == gate["interval"],
                    "预检期间账号间隔已变化，请重新核对")
            if browser:
                hold = secrets.token_hex(16)
                r["_handoff"] = dict(digest=hashlib.sha256(hold.encode()).hexdigest(),
                                      target=item["id"], until=gate["valid_until"])
                result = dict(hold=hold, gate=dict(gate, session=sid, id=item["id"],
                                                  kind=kind, url=item["url"]))
        db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?,?,?,?)",
                   (owner, kind, item["id"], item["user_id"], sid, "reserved", ts, "", fp))
        item.update(status="reserved", reserved_at=ts)
        r["used"][kind + "s"] += 1
        save(db, r)
        return {**r, **result}


def recheck(db, sid, target, hold, latest):
    """Renew only the original, definitely unclicked browser handoff. Never retry a write."""
    def check_owner(r):
        active(r)
        item = find(r, target)
        handoff = r.get("_handoff")
        require(not r["demo"] and item["status"] == "reserved" and handoff
                and handoff["target"] == item["id"] and isinstance(hold, str)
                and secrets.compare_digest(handoff["digest"], hashlib.sha256(hold.encode()).hexdigest()),
                "仅原占位者可在确认从未点击时复查这一个目标，结果不明请先查回执")
        return item

    initial = get(db, sid)
    check_owner(initial)
    owner = scope(initial)
    observation = pace.observe(db, owner, latest)
    with transaction(db):
        r = get(db, sid)
        item = check_owner(r)
        held = (sid, item["kind"], item["id"])
        row = db.execute("""SELECT ts FROM actions WHERE owner=? AND sid=? AND kind=?
                            AND target=? AND state='reserved'""", (owner, *held)).fetchone()
        require(row and row[0] == item["reserved_at"], "原占位已变化，请核对实际结果")
        require(observation[0] > instant(row[0]), "需在占位后重新刷新本人帖子和回复两页")
        current_target(db, r, item)
        at = now()
        gate = pace.consume(db, owner, observation, at, r["expires"], held=held, requester=sid,
                            prior_until=r["_handoff"]["until"])
        r["_handoff"]["until"] = gate["valid_until"]
        save(db, r)
        return dict(gate=dict(gate, session=sid, id=item["id"], kind=item["kind"], url=item["url"]))


def settle(db, sid, target, receipt, explanation="", *, excerpt=True):
    """Reconciliation is allowed after expiry, including for interrupted operations."""
    with transaction(db):
        r = get(db, sid)
        item = find(r, target)
        require(item["status"] == "reserved", "仅处理待确认结果")
        r.pop("_handoff", None)
        target = item["id"]
        key = (scope(r), sid, target)
        if receipt:
            if item["kind"] == "comment":
                require(re.fullmatch(r"https://x\.com/" + re.escape(r["account"]) +
                                     r"/status/[1-9][0-9]{0,19}", receipt, re.I)
                        and receipt.rsplit("/", 1)[-1] != target, "需要本人新回复直达链接")
            elif item["kind"] == "like":
                require(receipt.lower() == item["url"], "请核对点赞原帖的作者和直链")
            else:
                require(receipt.lower() == item["url"], "请核对关注对象主页")
            ts = max(now(), instant(item["reserved_at"])).isoformat()
            item.update(status="done", receipt=receipt, confirmed_at=ts)
            updated = db.execute("""UPDATE actions SET state='done',receipt=?,ts=?
                                    WHERE owner=? AND sid=? AND target=? AND state='reserved'""",
                                 (receipt.lower(), ts, *key))
            require(updated.rowcount == 1, "找不到对应占位，请核对回执")
            if r.get("auto_memory"):
                journal.remember(db, scope(r), item, excerpt=excerpt)
        else:
            require(string(explanation, 300).strip(), "先核实未执行并记录原因")
            item.update(status="skipped", reason=explanation)
            r["used"][item["kind"] + "s"] -= 1
            db.execute("DELETE FROM actions WHERE owner=? AND sid=? AND target=?", key)
        # Keep the lane through receipt verification and the final return/close.
        db.execute("""UPDATE browser_focus SET until_ts=?
            WHERE owner=? AND sid=? AND target=?""",
            ((now()+timedelta(seconds=pace.FOCUS_SECONDS)).isoformat(), *key))
        save(db, r)
        if receipt and r.get("auto_memory"):
            journal.refresh(db, scope(r), item["user_id"], save)
            return get(db, sid)
        return r


def close(db, sid):
    with transaction(db):
        r = get(db, sid)
        r["status"] = "closed"
        save(db, r)
        return r
