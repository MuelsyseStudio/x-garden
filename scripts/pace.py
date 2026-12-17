"""Shared local action interval. Only state.reserve can acquire an action slot."""
from __future__ import annotations

import math
import re
from datetime import timedelta, timezone

from curate import GardenError, handle, instant, require


DEFAULT_SECONDS = 70
MIN_SECONDS = 1
CHECK_SECONDS = 15
# Allow one trip back to Computer Use. The final same-call refresh still has its own 15 s limit.
HANDOFF_SECONDS = 45
TURN_SECONDS = 25
FOCUS_SECONDS = 180  # An abandoned preflight must not strand an account.


def setup(db):
    db.execute(f"""CREATE TABLE IF NOT EXISTS account_pace (
        owner TEXT PRIMARY KEY,
        seconds INTEGER NOT NULL DEFAULT {DEFAULT_SECONDS} CHECK(seconds>={DEFAULT_SECONDS}),
        external_ts TEXT, external_url TEXT)""")
    # Keep the legacy >=70 column valid for older readers. No rewrite of live receipts.
    db.execute(f"""CREATE TABLE IF NOT EXISTS short_intervals (
        owner TEXT PRIMARY KEY, seconds INTEGER NOT NULL
        CHECK(seconds >= {MIN_SECONDS} AND seconds < {DEFAULT_SECONDS}))""")
    db.execute("CREATE INDEX IF NOT EXISTS action_times ON actions(owner,state,ts)")
    db.execute("""CREATE TABLE IF NOT EXISTS latest_checks (
        owner TEXT PRIMARY KEY, used_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS next_turns (
        owner TEXT PRIMARY KEY, sid TEXT, target TEXT, base_ts TEXT,
        seconds INTEGER, until_ts TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS browser_focus (
        owner TEXT PRIMARY KEY, sid TEXT, target TEXT, digest TEXT, until_ts TEXT)""")


def current_focus(db, owner, at):
    row = db.execute("""SELECT sid,target,until_ts FROM browser_focus
                        WHERE owner=? AND until_ts>?""", (owner, at.isoformat())).fetchone()
    return dict(session=row[0], target=row[1], until=row[2]) if row else None


def status(db, owner, at, *, held=None, requester=None):
    """Take a consistent read. state.reserve repeats it inside BEGIN IMMEDIATE."""
    require(at.utcoffset() is not None, "请使用带时区的当前时间")
    at = at.astimezone(timezone.utc)
    # Both v0.2 and current action timestamps are stored in UTC ISO order.
    interval, external, local, pending, sid, kind, target = db.execute("""
        SELECT COALESCE(s.seconds,p.seconds,?), p.external_ts,
               (SELECT MAX(ts) FROM actions WHERE owner=o.owner AND state='done'),
               a.state, a.sid, a.kind, a.target
        FROM (SELECT ? AS owner) AS o
        LEFT JOIN account_pace p ON p.owner=o.owner
        LEFT JOIN short_intervals s ON s.owner=o.owner
        LEFT JOIN actions a ON a.owner=o.owner AND a.state='reserved'
             AND NOT (a.sid=? AND a.kind=? AND a.target=?)
        LIMIT 1""", (DEFAULT_SECONDS, owner, *(held or ("", "", "")))).fetchone()
    last = instant(local) if local else None
    source = "garden" if local else None
    observed = instant(external) if external else None
    if observed and (last is None or observed > last):
        last, source = observed, "external"
    result = dict(ready=False, interval_seconds=interval, default_seconds=DEFAULT_SECONDS,
                  interval_mode="default" if interval == DEFAULT_SECONDS else "custom",
                  last_at=last.isoformat() if last else None,
                  source=source, retry_after=0, next_time=None, pending=None,
                  clock_behind=bool(last and at < last), latest_required=owner.startswith("live/"))
    focus = current_focus(db, owner, at)
    if focus:
        result["focus"] = focus
    if last:
        earliest = last + timedelta(seconds=interval)
        if at < earliest:
            wait = math.ceil((earliest - at).total_seconds())
            hint = "本机时间早于上次记录，请核对时钟。" if at < last else ""
            result.update(retry_after=wait, next_time=earliest.isoformat(),
                          reason=f"{hint}账号冷却中，至少再等 {wait} 秒，最早 {earliest.isoformat()} 重新核对")
    if pending:
        result["pending"] = dict(session=sid, kind=kind, target=target)
        result["reason"] = f"账号仍有待核回执，请先核实轮次 {sid} 的目标 {target}，不要重发"
    elif not held and source == "garden" and not result["clock_behind"]:
        # An optional, short opportunity to *check* one item in a different round.
        # Never applies to in-flight work or changes the actual posting clock.
        turn = db.execute("""SELECT t.sid, t.target, t.until_ts FROM next_turns t
            JOIN rounds r ON r.sid=t.sid AND r.owner=t.owner
            WHERE t.owner=? AND t.base_ts=? AND t.seconds=? AND t.until_ts>?""",
            (owner, local, interval, at.isoformat())).fetchone()
        if turn:
            sid, target, until = turn
            result["turn"] = dict(session=sid, target=target, until=until,
                                  check_from=earliest.isoformat())
            if requester != sid:
                result.update(next_time=until,
                              retry_after=math.ceil((instant(until) - at).total_seconds()),
                              reason=f"轮次 {sid} 在等候复查，最迟 {until} 重新查账号状态")
    if focus and not pending and requester != focus["session"]:
        result["reason"] = "另一项正在浏览原楼，等待收尾后复查"
    elif not pending and not result["retry_after"]:
        result.update(ready=True, reason="本地间隔已满足，实际操作前仍须核对本人最新发言、授权和额度")
    return result


def require_ready(db, owner, at, *, requester=None, target=None):
    gate = status(db, owner, at, requester=requester)
    require(gate["ready"], gate["reason"])
    require("focus" not in gate or gate["focus"]["target"] == target, "当前浏览的是另一条，请先收尾")
    require("turn" not in gate or gate["turn"]["target"] == target, "请先复查正在轮候的目标")


def exact_time(value):
    require(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)", value, re.ASCII),
        "本人发言和检查时间需为带时区、精确到秒的 ISO 时间")
    try:
        return instant(value)
    except (ValueError, OverflowError):
        raise GardenError("本人发言或检查时间无效") from None


def _event(account, url, stamp, at):
    require(isinstance(url, str) and re.fullmatch(
        r"https://x\.com/" + re.escape(account) + r"/status/[1-9][0-9]{0,19}", url, re.I | re.ASCII),
        "仅接受本账号的 X 帖子直链")
    observed = exact_time(stamp)
    require(observed <= at, "不能同步将来的发言")
    return observed, url.lower()


def _remember(db, owner, observed, url):
    # A discovered post extends the account clock, never the action budget or journal.
    db.execute("""INSERT INTO account_pace(owner,external_ts,external_url) VALUES(?,?,?)
                  ON CONFLICT(owner) DO UPDATE SET
                    external_ts=excluded.external_ts, external_url=excluded.external_url
                  WHERE account_pace.external_ts IS NULL
                     OR excluded.external_ts>account_pace.external_ts""",
               (owner, observed.isoformat(), url))


def _fresh(checked, at):
    require(timedelta(0) <= at - checked < timedelta(seconds=CHECK_SECONDS),
            f"本人发言检查超时或时钟异常，请重新刷新并在 {CHECK_SECONDS} 秒内交接")


def observe(db, owner, latest):
    """Commit separately so a denied reservation cannot roll back a newer public post."""
    import state

    require(isinstance(latest, dict) and set(latest) == {"account", "checked_at", "items"},
            "请按 references/browser-check.md 刷新本人帖子和回复两页，传 --latest 文件或 --latest -")
    account = owner.split("/", 1)[1]
    require(handle(latest["account"]) == account, "本人发言账号与轮次不一致")
    rows = latest["items"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 100 and
            all(isinstance(i, dict) and set(i) == {"url", "at"} for i in rows),
            "未读到可核实的本人发言，请重新核对时间线")
    with state.transaction(db):
        at = state.now()
        checked = exact_time(latest["checked_at"])
        _fresh(checked, at)
        events = {}
        for row in rows:
            stamp, url = _event(account, row["url"], row["at"], at)
            require(events.setdefault(url, stamp) == stamp, "同一发言时间不一致，请重新核对时间线")
        stamp, url = max((stamp, url) for url, stamp in events.items())
        _remember(db, owner, stamp, url)
    return checked, stamp, url


def consume(db, owner, observation, at, expires, *, held=None, prior_until=None, requester=None):
    """Inside the account write lock, accept one fresh check for exactly one handoff."""
    checked, stamp, url = observation
    _fresh(checked, at)
    gate = status(db, owner, at, held=held, requester=requester)
    if prior_until and not gate["pending"]:
        earliest = instant(prior_until)
        if gate["next_time"]:
            earliest = max(earliest, instant(gate["next_time"]))
        if checked < earliest:
            wait = gate["retry_after"]
            reason = f"账号冷却还需 {wait} 秒。" if wait else ""
            raise GardenError(f"{reason}原占位需等上次交接到期且冷却结束，最早 {earliest.isoformat()} 重新刷新")
    require(gate["ready"], gate["reason"])
    interval = gate["interval_seconds"]
    require(not gate["last_at"] or checked >= instant(gate["last_at"]) + timedelta(seconds=interval),
            "本次读取始于冷却结束前，请重新核对本人最新发言")
    known = db.execute("SELECT external_ts, external_url FROM account_pace WHERE owner=?", (owner,)).fetchone()
    require(known and (stamp >= instant(known[0]) or url == known[1]),
            "本次时间线比已知发言更旧，可能未加载完成或有删帖，请核对直链并重新刷新")
    until = min(checked + timedelta(seconds=HANDOFF_SECONDS), instant(expires))
    require(at < until, "轮次已到期，请勿发送")
    updated = db.execute("""INSERT INTO latest_checks(owner,used_at) VALUES(?,?)
                            ON CONFLICT(owner) DO UPDATE SET used_at=excluded.used_at
                            WHERE excluded.used_at>latest_checks.used_at""", (owner, checked.isoformat()))
    require(updated.rowcount == 1, "本人发言检查已用过，请重新刷新")
    return dict(ready_to_send=True, account=owner.split("/", 1)[1], interval=interval,
                latest_at=stamp.isoformat(), latest_url=url, valid_until=until.isoformat())


def add_cli(sub):
    p = sub.add_parser("pace", help="查看账号间隔、修改秒数或同步一条已核实的本人发言")
    p.add_argument("account")
    p.add_argument("--demo", action="store_true")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--seconds", type=int, help=f"持久设置账号间隔，至少 {MIN_SECONDS} 秒")
    group.add_argument("--reset", dest="seconds", action="store_const", const=DEFAULT_SECONDS,
                       help=f"恢复默认 {DEFAULT_SECONDS} 秒，保留最近发言和回执")
    group.add_argument("--url", help="其他入口已发出的本人帖子直链，须同时提供 --at")
    group.add_argument("--latest", help="同步本人最新发言检查 JSON 文件，- 表示标准输入")
    p.add_argument("--at", help="本人实际发言时间，ISO 格式，须带时区")


def run(db, args, latest=None):
    import state

    owner = state.namespace(args.account, args.demo)
    require((args.url is None) == (args.at is None), "同步发言需同时指定 --url 和 --at")
    if latest is not None:
        observe(db, owner, latest)
    if args.seconds is None and args.url is None:
        return status(db, owner, state.now())
    with state.transaction(db):
        at = state.now()
        if args.seconds is not None:
            require(args.seconds >= MIN_SECONDS, f"账号间隔至少 {MIN_SECONDS} 秒")
            require(not status(db, owner, at)["pending"], "有在途动作，请核实回执后再调整间隔")
            try:
                at + timedelta(seconds=args.seconds)
            except OverflowError:
                raise GardenError("间隔超出可表示的日期范围") from None
            db.execute("""INSERT INTO account_pace(owner,seconds) VALUES(?,?)
                          ON CONFLICT(owner) DO UPDATE SET seconds=excluded.seconds""",
                       (owner, max(DEFAULT_SECONDS, args.seconds)))
            if args.seconds < DEFAULT_SECONDS:
                db.execute("""INSERT INTO short_intervals(owner,seconds) VALUES(?,?)
                              ON CONFLICT(owner) DO UPDATE SET seconds=excluded.seconds""",
                           (owner, args.seconds))
            else:
                db.execute("DELETE FROM short_intervals WHERE owner=?", (owner,))
        else:
            account = owner.split("/", 1)[1]
            _remember(db, owner, *_event(account, args.url, args.at, at))
        return status(db, owner, at)
