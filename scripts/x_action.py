"""One user-selected X API action. No CLI, credentials in plans, or retries."""

import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pace


class ActionError(Exception):
    """User-facing, without tokens, response bodies or raw transport errors."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _require(ok, message="X 返回的信息不足，无法核实。"):
    if not ok:
        raise ActionError(message)


def _id(value):
    _require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value),
             "缺少有效的 X 数字 ID。")
    return value


def _handle(value):
    _require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,15}", value),
             "账号名无效或缺失。")
    return value.lower()


def _token():
    token = os.environ.get("X_USER_TOKEN", "")
    _require(re.fullmatch(r"[!-~]+", token), "请在本机配置用户授权的 X_USER_TOKEN。")
    return token


def _request(token, path, *, params=None, body=None):
    url = "https://api.x.com/2/" + path
    if params:
        url += "?" + urlencode(params)
    headers = {"Accept": "application/json"}
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body).encode("utf-8")
    try:
        request = Request(url, data=payload, headers=headers)
        request.add_unredirected_header("Authorization", "Bearer " + token)
        with build_opener(_NoRedirect()).open(request, timeout=12) as response:
            _require(response.status in (200, 201), "X 未确认请求。")
            payload = response.read(2_000_001)
            _require(len(payload) <= 2_000_000, "X 响应过大。")
            result = json.loads(payload)
    except HTTPError as exc:
        exc.close()
        raise ActionError(f"X API 返回 HTTP {exc.code}，请核对访问权限、额度或原帖。") from None
    except (OSError, ValueError, HTTPException, RecursionError):
        raise ActionError("X 请求失败或响应不可读。") from None
    _require(isinstance(result, dict) and not result.get("errors"))
    return result


def _one(token, path, **params):
    data = _request(token, path, params=params).get("data")
    _require(isinstance(data, dict))
    return data


def _post(token, sid):
    post = _one(token, f"tweets/{_id(sid)}", **{
        "tweet.fields": "author_id,conversation_id,entities,referenced_tweets,note_tweet,display_text_range"
    })
    _require(post.get("id") == sid, "原帖 ID 已变化。")
    history = post.get("edit_history_tweet_ids", post.get("edit_history_post_ids", [sid]))
    _require(isinstance(history, list) and history and history[-1] == sid,
             "原帖已编辑，需重新审阅。")
    post["edit_history_tweet_ids"] = history
    return post


def _refs(post, kind):
    refs = post.get("referenced_tweets", post.get("referenced_posts", []))
    _require(isinstance(refs, list) and all(isinstance(r, dict) for r in refs))
    return {_id(r.get("id")) for r in refs if r.get("type") == kind}


def _summoned(token, post, text, uid, account):
    # Reply metadata and a simple follower relationship are not explicit invitations.
    note = post.get("note_tweet") or post.get("note_post") or {}
    entities = note.get("entities") or post.get("entities") or {}
    _require(isinstance(entities, dict))
    mentions = entities.get("mentions", [])
    _require(isinstance(mentions, list))
    visible = post.get("display_text_range", [0])
    _require(isinstance(visible, list) and visible and type(visible[0]) is int)
    for mention in mentions:
        _require(isinstance(mention, dict))
        start = mention.get("start", 0)
        if (isinstance(start, int) and start >= visible[0]
                and _handle(mention.get("username")) == account
                and mention.get("id", uid) == uid
                and re.search(rf"(?<![a-zA-Z0-9_@])@{account}(?![a-zA-Z0-9_])", text, re.I)):
            return True
    quoted = _refs(post, "quoted")
    return len(quoted) == 1 and _post(token, next(iter(quoted))).get("author_id") == uid


def _unanswered(token, uid, post):
    # Use the earliest version as the lower bound, so edits don't hide prior replies.
    history = post.get("edit_history_tweet_ids", [post["id"]])
    old_ids = {_id(sid) for sid in history}
    page = _request(token, f"users/{uid}/tweets", params={
        "since_id": min(old_ids, key=int), "max_results": 100,
        "tweet.fields": "author_id,conversation_id,referenced_tweets,in_reply_to_user_id",
    })
    data, meta = page.get("data", []), page.get("meta")
    _require(isinstance(data, list) and isinstance(meta, dict) and type(meta.get("result_count")) is int
             and meta.get("result_count") == len(data) < 100 and not meta.get("next_token"),
             "本人时间线未完整覆盖，无法排除重复回复。")
    for row in data:
        _require(isinstance(row, dict) and row.get("author_id") == uid)
        own_id = _id(row.get("id"))
        parents = _refs(row, "replied_to")
        _require(parents or (not row.get("in_reply_to_user_id") and row.get("conversation_id") == own_id),
                 "回复楼层信息不完整。")
        _require(not parents.intersection(old_ids), "已经回复过这条内容。")


def _check_comment(token, item, uid, target, account, links):
    sid = _id(item.get("id"))
    draft = item.get("draft")
    _require(isinstance(draft, str) and draft.strip(), "需要选定非空回复正文。")
    post = _post(token, sid)
    _require(post.get("author_id") == target, "原帖作者 ID 不匹配。")
    note = post.get("note_tweet") or post.get("note_post") or {}
    _require(isinstance(note, dict))
    text = note.get("text") or post.get("text")
    _require(isinstance(text, str) and text.strip() and text == item.get("text"),
             "原文已变化或不完整，请重新核对。")
    mode = item.get("mode", "replies" if item.get("root_id") else "visits")
    if mode == "replies":
        root = _id(item.get("root_id"))
        if "parent_id" in item:
            _require(_refs(post, "replied_to") == {_id(item["parent_id"])},
                     "直接父楼与所审阅的内容不一致。")
        _require(post.get("conversation_id") == root and _refs(post, "replied_to")
                 and _post(token, root).get("author_id") == uid, "无法确认是本人主帖下的留言。")
    elif mode == "visits":
        _require("following" in links and post.get("conversation_id") == sid
                 and not any(_refs(post, kind) for kind in ("retweeted", "reposted", "replied_to")),
                 "无法确认是已关注朋友的原创帖。")
    else:
        raise ActionError("不支持此来源的评论。")
    _require(_summoned(token, post, text, uid, account),
             "这条帖未明确 @ 本账号或引用本人的帖，自助 API 不予发送。")
    _unanswered(token, uid, post)
    return sid, draft


# Keep targets and credentials out of the caller's plan. A ticket is single-use
# within this process, even if the POST times out. The caller keeps the durable ledger.
class _Ticket(NamedTuple):
    expires: float
    fingerprint: bytes
    kind: str
    account: str
    uid: str
    author: str
    sid: str
    draft: str
    checked: bool = False
    recent: bool = False


_tickets = {}


def preflight(account: str, item: dict) -> dict:
    """Check one selected item using GETs only. Returns a short-lived opaque plan."""
    account = _handle(account)
    _require(isinstance(item, dict))
    author, target = _handle(item.get("author")), _id(item.get("user_id"))
    kind = item.get("kind")
    _require(kind in ("follow", "comment") and author != account,
             "请指定一项对其他用户的评论或关注。")
    token = _token()
    me = _one(token, "users/me")
    uid = _id(me.get("id"))
    _require(_handle(me.get("username")) == account and target != uid, "授权账号不匹配。")
    user = _one(token, f"users/{target}", **{"user.fields": "description,connection_status"})
    _require(user.get("id") == target and _handle(user.get("username")) == author,
             "对方 ID 或账号名已变化。")
    links = user.get("connection_status")
    _require(isinstance(links, list) and all(isinstance(link, str) for link in links)
             and not {"blocking", "blocked_by", "muting"}.intersection(links),
             "无法核实关系或该账号已屏蔽、静音。")
    if kind == "follow":
        _require(item.get("id") == target and item.get("mode", "followers") == "followers"
                 and (user.get("description") or "") == item.get("text"), "回访对象或简介已变化。")
        _require("followed_by" in links and not {"following", "follow_request_sent"}.intersection(links),
                 "对方已不在粉丝中，或本人已关注、已申请。")
        sid, draft = target, ""
    else:
        sid, draft = _check_comment(token, item, uid, target, account, links)
    now = time.monotonic()
    for key, record in list(_tickets.items()):
        if record.expires <= now:
            _tickets.pop(key, None)
    ticket = secrets.token_hex(16)
    _tickets[ticket] = _Ticket(now + 60, hashlib.sha256(token.encode()).digest(), kind,
                               account, uid, author, sid, draft)
    return {"ticket": ticket}


def _take(plan, *, checked):
    _require(isinstance(plan, dict) and set(plan) == {"ticket"} and isinstance(plan["ticket"], str),
             "无效的单项预检凭单。")
    record = _tickets.pop(plan["ticket"], None)
    _require(record and record.expires > time.monotonic(), "预检已过期或已使用。")
    _require(record.checked == checked, "须在预检后、占位前核对一次本人最新发言。")
    _require(not record.recent, "本人最近发言未满最短间隔，请稍后重新预检。")
    token = _token()
    _require(hashlib.sha256(token.encode()).digest() == record.fingerprint, "预检后授权已改变。")
    return record, token


def latest(plan: dict, *, interval=pace.DEFAULT_SECONDS) -> dict:
    """Read the account timeline once, including replies unrelated to the target."""
    record, token = _take(plan, checked=False)
    _require(type(interval) is int and interval >= pace.MIN_SECONDS, "账号间隔无效。")
    started = time.monotonic()
    checked_at = datetime.now(timezone.utc)
    page = _request(token, f"users/{record.uid}/tweets", params={
        "max_results": 5, "exclude": "retweets",
        "tweet.fields": "author_id,created_at,referenced_tweets",
    })
    received = datetime.now(timezone.utc)
    data, meta = page.get("data"), page.get("meta")
    _require(isinstance(data, list) and isinstance(meta, dict) and type(meta.get("result_count")) is int
             and 0 < len(data) == meta["result_count"] <= 5, "未能取得本人最新发言，已停止。")
    items = []
    recent = False
    for row in data:
        _require(isinstance(row, dict) and row.get("author_id") == record.uid, "本人时间线作者不符。")
        sid = _id(row.get("id"))
        if _refs(row, "retweeted") or _refs(row, "reposted"):
            continue
        try:
            at = pace.exact_time(row.get("created_at"))
        except (ValueError, OverflowError):
            raise ActionError("本人发言时间缺失或无效。") from None
        _require(at <= received, "本人发言时间晚于本机时间，请核对时钟。")
        recent = recent or checked_at - at < timedelta(seconds=interval)
        items.append({"url": f"https://x.com/{record.account}/status/{sid}", "at": at.isoformat()})
    _require(items, "未找到本人原创或回复，已停止。")
    expires = min(record.expires, started + pace.CHECK_SECONDS)
    _require(expires > time.monotonic(), "本人最新发言检查已过期，已停止。")
    # Return even a blocking observation so state.reserve can advance the shared clock.
    _tickets[plan["ticket"]] = record._replace(expires=expires, checked=True, recent=recent)
    return {"account": record.account, "checked_at": checked_at.isoformat(), "items": items}


def submit(plan: dict) -> str:
    """Submit exactly once. Any failure requires manual reconciliation, never retry."""
    record, token = _take(plan, checked=True)
    try:
        if record.kind == "follow":
            data = _request(token, f"users/{record.uid}/following",
                            body={"target_user_id": record.sid}).get("data")
            _require(isinstance(data, dict) and data.get("following") is True
                     and data.get("pending_follow", False) is False, "关注未确认或申请待处理。")
            return f"https://x.com/{record.author}"
        data = _request(token, "tweets", body={
            "text": record.draft, "reply": {"in_reply_to_tweet_id": record.sid}
        }).get("data")
        _require(isinstance(data, dict))
        rid = _id(data.get("id"))
        receipt = _post(token, rid)
        _require(receipt.get("author_id") == record.uid and _refs(receipt, "replied_to") == {record.sid},
                 "未核实本人回复的楼层。")
        return f"https://x.com/{record.account}/status/{rid}"
    except ActionError as exc:
        raise ActionError(f"{exc} 请核对实际状态，勿直接重发。") from None
