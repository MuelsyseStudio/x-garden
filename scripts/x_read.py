"""Build a bounded, single-account X Garden snapshot from read-only X API v2 calls."""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ReadError(Exception):
    """Only safe, fixed messages belong here. Never echo HTTP bodies or secrets."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(path, **query):
    if not re.fullmatch(r"/(?:tweets|users/(?:me|[0-9]+/(?:followers|tweets|mentions|timelines/reverse_chronological)))", path):
        raise ReadError("不支持该读取路径。")
    token = os.environ.get("X_USER_TOKEN", "")
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise ReadError("请在本机进程环境设置有效的 X_USER_TOKEN。")
    url = "https://api.x.com/2" + path + ("?" + urlencode(query) if query else "")
    request = Request(url, method="GET")
    request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            if response.status != 200:
                raise ReadError("X API 返回意外状态。")
            raw = response.read(12_000_001)
            if len(raw) > 12_000_000:
                raise ReadError("响应过大，请缩小读取范围。")
            result = json.loads(raw)
    except HTTPError as exc:
        exc.close()
        raise ReadError(f"X API 返回 HTTP {exc.code}，已停止。请核对权限、用量或请求参数。") from None
    except (OSError, HTTPException, ValueError, RecursionError):
        raise ReadError("读取失败，请检查网络或数据格式。") from None
    if not isinstance(result, dict):
        raise ReadError("响应格式异常。")
    return result


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value)


def handle(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]{1,15}", value)


def rows(page, limit, label, warnings):
    data = page.get("data", [])
    meta = page.get("meta", {})
    if not isinstance(data, list) or not isinstance(meta, dict) or not all(isinstance(x, dict) for x in data):
        raise ReadError(f"{label}格式异常。")
    if not data and meta.get("result_count") != 0:
        raise ReadError(f"{label}未返回可核实的结果，已停止。")
    if page.get("errors") or meta.get("result_count", len(data)) != len(data):
        warnings.append(f"{label}仅返回部分结果。")
    if meta.get("next_token") or len(data) > limit:
        warnings.append(f"{label}还有后续记录，已按上限停止。")
    return data[:limit]


def body(post):
    note = post.get("note_tweet") or post.get("note_post") or {}
    return note.get("text") or post.get("text")


def refs(post):
    return {ref["type"]: ref["id"] for ref in (
        post.get("referenced_tweets") or post.get("referenced_posts") or []
    )}


def needs_review(post):
    text = body(post)
    return bool(post.get("attachments") or post.get("possibly_sensitive")
                or post.get("article") or refs(post).get("quoted")
                or not isinstance(text, str) or not text.strip())


def person(user, me):
    uid, author = user.get("id"), user.get("username")
    if not valid_id(uid) or uid == me or not handle(author):
        return None
    status = user.get("connection_status")
    following = None
    if isinstance(status, list):
        if set(status) & {"blocking", "blocked_by", "muting"}:
            return None
        if "follow_request_sent" not in status:
            following = "following" in status
    return dict(author=author, user_id=uid, following=following, verified=user.get("verified") is True)


def check_replies(me, candidates, limit, fields, warnings):
    """Only infer a negative when the user's own timeline covers the target."""
    oldest = min(int(item["id"]) for item in candidates)
    page = get(f"/users/{me}/tweets", since_id=str(oldest), max_results=limit, **fields)
    before = len(warnings)
    own = rows(page, limit, "本人时间线", warnings)
    partial = bool(page.get("errors")) or page.get("meta", {}).get("result_count") != len(own)
    answered = set()
    for post in own:
        parent = refs(post).get("replied_to")
        if post.get("author_id") != me or not valid_id(post.get("id")):
            partial = True
        elif valid_id(parent):
            answered.add(parent)
        elif post.get("conversation_id") != post.get("id"):
            partial = True
    if partial and len(warnings) == before:
        warnings.append("本人时间线缺少判定所需字段，未回状态待核。")
    boundary = min((int(p["id"]) for p in own), default=0) if not partial else 0
    capped = len(own) >= limit or page.get("meta", {}).get("next_token")
    for item in candidates:
        if item["id"] in answered:
            item["replied"] = True
        elif not partial and (not capped or int(item["id"]) >= boundary):
            item["replied"] = False
        else:
            item["replied"] = None
    if any(item["replied"] is None for item in candidates):
        warnings.append("部分留言是否已回待核，不能按未回复处理。")


def thread_lookup(candidates, timeline, users, fields, limit, warnings):
    """Use the existing root lookup. Missing parents can only fill spare slots."""
    roots = dict.fromkeys(item["root_id"] for item in candidates)
    cached = {p["id"]: p for p in timeline if valid_id(p.get("id"))}
    extra = dict.fromkeys(item["parent_id"] for item in candidates
                          if item["parent_id"] not in roots and item["parent_id"] not in cached)
    ids = [*roots, *extra][:limit]
    if len(roots) + len(extra) > limit:
        warnings.append("主帖与父帖合计超过读取上限，部分父帖待核。")
    if len(ids) > len(roots):
        fields = {"expansions": "author_id", "user.fields": "username,protected,connection_status",
                  **fields}
    lookup = get("/tweets", ids=",".join(ids), **fields)
    found = {p["id"]: p for p in rows(lookup, len(ids), "主帖与父帖", warnings)
             if p.get("id") in ids}
    users.update({u["id"]: u for u in lookup.get("includes", {}).get("users", [])})
    return found, {**cached, **found}


def attach_parent(item, parent, users, me, account):
    """Only retain the text of a verified, accessible parent in the same thread."""
    uid = parent.get("author_id")
    text = body(parent)
    if (item["parent_id"] == item["id"] or parent.get("conversation_id") != item["root_id"]
            or not valid_id(uid) or not isinstance(text, str) or not text.strip()):
        return False
    if uid == me:
        author = account
    else:
        user = users.get(uid, {})
        if user.get("protected") is not False or not person(user, me):
            return False
        author = user["username"]
    if item["parent_id"] != item["root_id"]:
        links = refs(parent)
        if ("retweeted" in links or "reposted" in links
                or not valid_id(links.get("replied_to"))
                or links["replied_to"] in (item["id"], item["parent_id"])):
            return False
    item.update(parent_author=author, parent_text=text)
    if needs_review(parent):
        item["needs_review"] = True
    return True


def posts(me, account, mode, limit, style, warnings, answered_ids=None):
    # X's field guide and per-endpoint reference use different names. Never
    # retry a billable operation automatically using another representation.
    fields = ({"tweet.fields": "created_at,author_id,conversation_id,referenced_tweets,note_tweet,attachments,possibly_sensitive"}
              if style == "tweet" else
              {"post.fields": "created_at,conversation_id,note_post,attachments,possibly_sensitive",
               "expansions": "author_id,referenced_posts"})
    opts = {"max_results": limit, "user.fields": "username,verified,connection_status,protected",
            "expansions": "author_id", **fields}
    visits = mode == "visits"
    if visits:
        page = get(f"/users/{me}/timelines/reverse_chronological", exclude="replies,retweets", **opts)
        warnings.append("只查首页时间线的一页，未检查所有好友或本人历史回复。")
    else:
        page = get(f"/users/{me}/mentions", **opts)
        warnings.append("只查提及页内可见的回复，未覆盖所有楼中楼或折叠区。")
    users = {u["id"]: u for u in page.get("includes", {}).get("users", [])}
    candidates = {}
    timeline = rows(page, limit, "首页时间线" if visits else "提及", warnings)
    for post in timeline:
        pid, root, author = post.get("id"), post.get("conversation_id"), post.get("author_id")
        if author == me:
            continue
        user = users.get(author, {})
        who = person(user, me)
        text = body(post)
        if (not who or user.get("protected") is not False or not valid_id(pid) or not valid_id(root)
                or not isinstance(text, str) or not text.strip()):
            warnings.append("已跳过资料受限、正文不全或标识不明的帖子。")
            continue
        links = refs(post)
        if "retweeted" in links or "reposted" in links:
            continue
        item = dict(id=pid, text=text, needs_review=needs_review(post), **who)
        if post.get("created_at"):
            item["created_at"] = post["created_at"]
        if visits:
            if who["following"] is not True:
                warnings.append("已跳过未确认关注关系的作者。")
                continue
            if pid != root or "replied_to" in links:
                continue
        else:
            if root == pid:
                continue
            if not valid_id(links.get("replied_to")):
                warnings.append("缺少父帖信息，已跳过相关留言。")
                continue
            item.update(root_id=root, parent_id=links["replied_to"])
        if valid_id(links.get("quoted")):
            item.update(quoted_id=links["quoted"], context="含引用帖，须另外核查引用内容。")
        candidates[pid] = item
    if visits or not candidates:
        return list(candidates.values())
    originals, parents = thread_lookup(candidates.values(), timeline, users, fields, limit, warnings)
    verified = []
    for item in candidates.values():
        root = originals.get(item["root_id"], {})
        if not valid_id(root.get("author_id")) or root.get("conversation_id") != item["root_id"]:
            warnings.append("主帖归属不明，已跳过相关留言。")
            continue
        if root["author_id"] != me:
            continue
        item["root_author"] = account
        text = body(root)
        if not isinstance(text, str) or not text.strip():
            text = "正文待核"
        item["context"] = f"本人主帖：{text}\n" + item.get("context", "")
        if needs_review(root):
            item["needs_review"] = True
        if not attach_parent(item, parents.get(item["parent_id"], {}), users, me, account):
            item["needs_review"] = True
            item["context"] += "直接父帖无法核实，请回原楼检查。"
            warnings.append("部分留言缺少可核实的直接父帖，已标记待核。")
        verified.append(item)
    if verified:
        check_replies(me, verified, limit, fields, warnings)
        if answered_ids is not None:
            answered_ids.extend(item["id"] for item in verified if item["replied"] is True)
    return [item for item in verified if item["replied"] is not True]


def collect(account, mode, limit, style="tweet"):
    low = 5 if mode == "replies" else 1
    high = 1000 if mode == "followers" else 100
    if not low <= limit <= high:
        raise ReadError(f"{mode} 的 --limit 须在 {low} 至 {high} 之间。")
    if not handle(account):
        raise ReadError("请提供有效的 X 用户名。")
    info = get("/users/me")
    user = info.get("data", {})
    me = user.get("id")
    if (info.get("errors") or not valid_id(me) or not handle(user.get("username"))
            or account.lower() != user["username"].lower()):
        raise ReadError("无法核实令牌对应的账号，已停止读取。")
    warnings, items, complete = [], [], False
    evidence = dict(source="mentions", answered_ids=[]) if mode == "replies" else {}
    if mode == "followers":
        page = get(f"/users/{me}/followers", max_results=limit,
                   **{"user.fields": "username,description,verified,connection_status"})
        seen = set()
        for follower in rows(page, limit, "粉丝列表", warnings):
            who = person(follower, me)
            if not who or who["user_id"] in seen:
                warnings.append("粉丝列表存在跳过项或重复项。")
                continue
            seen.add(who["user_id"])
            items.append(dict(id=who["user_id"], text=follower.get("description") or "",
                              follower=True, **who))
        complete = not warnings and page.get("meta", {}).get("result_count") == len(items)
        if not complete:
            warnings.append("粉丝快照不完整。首次看到的账号未必是新粉。")
        if any(i["following"] is None for i in items):
            warnings.append("部分粉丝的回关状态待核。")
    else:
        items = posts(me, account, mode, limit, style, warnings, evidence.get("answered_ids"))
    return dict(account=user["username"], account_id=me, mode=mode, complete=complete,
                as_of=datetime.now(timezone.utc).isoformat(), items=items,
                warnings=list(dict.fromkeys(warnings)), **evidence)


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读 X API 单页快照，可能产生费用。")
    parser.add_argument("mode", choices=("replies", "visits", "followers"))
    parser.add_argument("--account", required=True, help="本人用户名")
    parser.add_argument("--limit", required=True, type=int, help="每个列表端点的条数上限")
    parser.add_argument("--network", action="store_true", help="允许本轮调用计费 API")
    parser.add_argument("--fields", choices=("tweet", "post"), default="tweet")
    parser.add_argument("--out", required=True, type=Path, help="新的 JSON 文件路径")
    args = parser.parse_args(argv)
    try:
        if not args.network:
            raise ReadError("未启用 --network，未连接 X。")
        if os.path.lexists(args.out) or not args.out.parent.is_dir():
            raise ReadError("请选择现有目录下未被占用的新路径。")
        print("正在读取 X API，可能按返回资源计费。", file=sys.stderr)
        snapshot = collect(args.account.removeprefix("@"), args.mode, args.limit, args.fields)
        encoded = json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")
        with open(args.out, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            stream.write(encoded)
        print(f"已保存 {len(snapshot['items'])} 项，{len(snapshot['warnings'])} 条范围提示。")
        return 0
    except ReadError as exc:
        print(str(exc), file=sys.stderr)
    except OSError:
        print("无法写入快照，请核对目录、文件名和权限。", file=sys.stderr)
    except (ValueError, TypeError, KeyError, AttributeError):
        print("X 数据结构异常，未生成可用快照。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
