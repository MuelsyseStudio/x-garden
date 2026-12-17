"""Pure selection rules. No network, no posting and no synthetic user history."""
from __future__ import annotations

import re
from datetime import datetime, timezone


class GardenError(ValueError):
    pass


def require(test, message):
    if not test:
        raise GardenError(message)


def string(value, max_len=32000):
    require(isinstance(value, str) and len(value) <= max_len and "\x00" not in value,
            f"需要长度不超过 {max_len} 的文本")
    return value


def handle(value):
    value = string(value, 16).removeprefix("@")
    require(re.fullmatch(r"[A-Za-z0-9_]{1,15}", value), "账号须为 X 用户名")
    return value.lower()


def number(value):
    require(isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,19}", value),
            "用户、原帖、留言 ID 均需使用非零十进制数字字符串")
    return value


def person_key(value):
    """Provisional browser identities live in a separate, explicit namespace."""
    if isinstance(value, str) and value.startswith("@"):
        return "@" + handle(value)
    return number(value)


DISCOVERY = {"discover_posts": "comment", "discover_likes": "like", "discover_profiles": "follow"}
PROFILES = ("followers", "discover_profiles", "commenters")


def action_kind(mode):
    return "follow" if mode in PROFILES else DISCOVERY.get(mode, "comment")


def eligible_commenter(row):
    return (row["following"] is False and row["profile_checked"] is True
            and bool(row["text"].strip() and row["context"].strip()))


def action_key(value):
    # Keep the comment and like on one post addressable in a single round.
    if isinstance(value, str) and value.startswith("like:"):
        return "like:" + number(value[5:])
    return person_key(value)


def eligible_discovery(row):
    if not (row["original"] is True and row["english"] is True and row["profile_checked"] is True
            and row["context"].strip() and row["text"].strip() and row["following"] is not None):
        return False
    return (row["following"] is False if row["kind"] == "follow" else
            row["liked"] is False if row["kind"] == "like" else row["replied"] is False)


def instant(value):
    dt = datetime.fromisoformat(string(value, 48).replace("Z", "+00:00"))
    require(dt.utcoffset() is not None, "时间必须有时区")
    return dt.astimezone(timezone.utc)


def check_config(cfg):
    limits = cfg["limits"]
    require(type(limits.get("likes", 0)) is int and limits.get("likes", 0) >= 0, "无效上限 likes")
    for key in ("comments", "follows", "profiles", "per_person", "minutes"):
        value = limits[key]
        require(type(value) is int and value >= int(key == "minutes"), f"无效上限 {key}")
    require(limits["minutes"] <= 1440, "单轮时间最多 1440 分钟")
    for key in ("topics", "exclude"):
        require(isinstance(cfg[key], list), f"{key} 需要数组")
        for v in cfg[key]:
            require(string(v, 128).strip(), f"{key} 不能含空值")
    require(isinstance(cfg["persona"], dict) and type(cfg["prefer_verified"]) is bool,
            "persona 需为对象，prefer_verified 需为布尔值")
    require(type(cfg["quiet_days"]) is int and cfg["quiet_days"] >= 0, "quiet_days 需为非负整数")
    require(type(cfg.get("auto_memory", True)) is bool, "auto_memory 需为布尔值")


FINANCE = re.compile(
    r"投研|个股|股票|股价|股市|[A港美]股|涨停|跌停|估值|财报|市盈率|回测|行情|仓位|盈利预测|投资|研报|"
    r"产业链|半导体|订单|业绩|营收|宏观|期权|期货|证券|比特币|币价|加密货币|收益率|\$[A-Z]{1,6}\b|"
    r"\b(?:stocks?|etfs?|btc|forex|web3|crypto|earnings|valuations?|investments?|backtests?|"
    r"DCF|FCF|WACC|10[- ]?[KQ]|free cash flow|cash flow statement|equity research)\b", re.I)
END = re.compile(r"^(?:哈+|谢+你?|多谢|好的?|收到|ok|thanks?|[👍🙏😀😄😂]+)[哦啦啊呀！!。~～ .🙏👍]*$", re.I)
RESOLVED = re.compile(
    r"(?:(?:谢谢你?|多谢)[\s，,。！!]*(?:搞定了|解决了|已解决|能用了)"
    r"|thanks[\s,.!]+(?:that worked|it works now|fixed it))[\s。.!！~～🙏👍]*", re.I)
ADS = re.compile(r"加[微薇]|进群|入群|带单|包赚|稳赚|开户返佣|荐股群|^follow me\W*$", re.I)
MUTUAL_REQUEST = re.compile(
    r"^(?:已(?:经)?(?:关(?:注)?|粉)(?:了)?[，,。 ]*)?(?:求个?|请)?"
    r"(?:(?:互(?:关(?:注)?|粉|fo)){1,3}(?:号|吗|呀|吧|一下)?|回[关粉](?:一下)?|有(?:关|粉|fo)必回|"
    r"follow (?:back|for follow)|f4f)[~!！?？。，,🙏🤝 ]*$", re.I)
MUTUAL_BIO = re.compile(r"(?:^|[\s|，,。])(?:纯|求)?互[关粉]|有(?:关|粉|fo)必回|关注必回|"
                        r"\bfollow for follow\b|\bf4f\b", re.I)
SPAM = re.compile(ADS.pattern + "|" + MUTUAL_REQUEST.pattern, re.I)


def mutual_only(row, mode, body=None):
    """A normal message remains answerable even if its author's bio asks for follows."""
    if mode not in ("replies", "commenters", "followers"):
        return False
    if body is None:
        body = re.sub(r"^(?:@[a-z0-9_]{1,15}\s+)+", "", row["text"].strip(), flags=re.I).strip()
    if MUTUAL_REQUEST.fullmatch(body):
        return True
    return mode != "replies" and bool(row.get("mutual_only") or MUTUAL_BIO.search(body))


def can_follow_back(row):
    return row.get("follower") is True and row.get("following") is False


def is_risky(*parts):
    return bool(FINANCE.search(" ".join(parts)))


def review_checks(row, mode):
    checks = []
    if mode == "replies":
        if row["replied"] is None:
            checks.append("本人是否已回尚未确认")
        if not row["context"].strip():
            checks.append("缺少主帖正文")
        if (not row.get("parent_id") or (row["parent_id"] != row["root_id"]
                and not (row.get("parent_author") and row.get("parent_text", "").strip()))):
            checks.append("直接父楼待核")
    if mode == "followers" and row["following"] is None:
        checks.append("当前关注状态未确认")
    if row["needs_review"] or is_risky(row["text"], row["context"], row.get("parent_text", "")):
        checks.append("需要独立核验语境和材料")
    return checks


def is_closing(body, mode, row):
    # A fix announcement can start a new thread. Only infer resolution in a complete reply.
    if END.fullmatch(body):
        return True
    return (mode == "replies" and bool(RESOLVED.fullmatch(body))
            and row["replied"] is False and not review_checks(row, mode))


def normalize(snapshot):
    require(isinstance(snapshot, dict), "快照应为 JSON 对象")
    mode = snapshot["mode"]
    require(mode in ("replies", "visits", "follower_posts") or mode in PROFILES or mode in DISCOVERY,
            "不支持的互动模式")
    owner = handle(snapshot["account"])
    instant(snapshot["as_of"])
    for flag in ("complete", "demo"):
        require(type(snapshot.get(flag, False)) is bool, f"{flag} 必须为布尔值")
    require(isinstance(snapshot.get("warnings", []), list), "warnings 需要数组")
    require(isinstance(snapshot["items"], list), "items 需要数组")
    rows = []
    for src in snapshot["items"]:
        require(isinstance(src, dict), "无效候选")
        author = handle(src["author"])
        provisional = src.get("user_id") is None
        uid = "@" + author if provisional else number(src["user_id"])
        if mode in PROFILES and provisional:
            require(src.get("id") is None, "没有数字用户 ID 时请同时省略 id 和 user_id")
            item_id = uid
        else:
            item_id = number(src["id"])
        if mode in PROFILES:
            require(item_id == uid, "主页候选 ID 必须与用户 ID 相同")
        text = string(src["text"], 100000)
        item = dict(id=item_id, user_id=uid, author=author, text=text,
                    identity="handle" if provisional else "id",
                    mode=mode, context=string(src.get("context", ""), 100000),
                    kind=action_kind(mode),
                    url=f"https://x.com/{author}" + ("" if mode in PROFILES else f"/status/{item_id}"),
                    receipt="", draft="", memory="", status="ready")
        flags = ("verified", "following", "follower", "replied", "needs_review", "opt_out")
        if mode in ("followers", "commenters", "replies") and "mutual_only" in src:
            flags += ("mutual_only",)
        if mode in DISCOVERY:
            flags += ("original", "english", "profile_checked", "liked")
            item["post_id"] = number(src["post_id"]) if mode == "discover_profiles" else item_id
            if mode == "discover_likes":
                item["id"] = "like:" + item_id
        if mode == "follower_posts":
            flags += ("original",)
        if mode == "commenters":
            flags += ("profile_checked",)
            item["comment_id"] = number(src["comment_id"])
        if mode == "replies" and "resolved" in src:
            flags += ("resolved",)
        for k in flags:
            value = src.get(k)
            require(value is None or type(value) is bool, f"{k} 只能是布尔或 null")
            item[k] = value
        if mode == "replies":
            item["root_author"] = handle(src["root_author"])
            item["root_id"] = number(src["root_id"])
            require(item_id != item["root_id"], "留言不能与主帖相同")
            if src.get("parent_id") is not None:
                parent = item["parent_id"] = number(src["parent_id"])
                require(parent != item_id, "留言不能是自己的父帖")
                if src.get("parent_author"):
                    item["parent_author"] = handle(src["parent_author"])
                if parent == item["root_id"]:
                    require(item.get("parent_author", item["root_author"]) == item["root_author"],
                            "父帖和主帖的作者不一致")
                    item["parent_author"] = item["root_author"]
                if src.get("parent_text") is not None:
                    item["parent_text"] = string(src["parent_text"], 100000)
        if src.get("created_at"):
            item["created_at"] = instant(src["created_at"]).isoformat()
        rows.append(item)
    return owner, mode, rows


def eligible_follower_post(row):
    return (row["original"] is True and row["follower"] is True
            and row["following"] is False and row["replied"] is False)


def classify(body, mode):
    if mode in DISCOVERY:
        return {"discover_posts": "英文原帖评论", "discover_likes": "英文原帖点赞",
                "discover_profiles": "英文作者关注"}[mode], 0
    if mode == "followers":
        return "新粉回访", 0
    if mode == "commenters":
        return "关注留言者", 0
    if re.search(r"纠错|勘误|写错|笔误|有误|不准确|\b(?:typo|correction)\b", body, re.I):
        return "纠错", 5
    if re.search(r"复现|报错|闪退|失败|用不了|反馈|\b(?:bug|crash|error)\b", body, re.I):
        return "使用反馈", 4
    if re.search(r"[?？]|求助|请教|请问|怎么|如何", body):
        return "提问", 3
    if re.search(r"补充|建议|可以试|另一种|\b(?:suggest|instead)\b", body, re.I):
        return "补充建议", 2
    if re.search(r"希望|能否加|想要|期待支持|feature request", body, re.I):
        return "需求", 2
    return ("近况" if mode == "visits" else "交流"), 0


def visit_score(rel, reasons):
    if not rel:
        return 0
    score = rel["bonus"]
    if rel["both_recent"]:
        reasons.append("近 90 天有来有往")
    if rel["days"] is not None and rel["days"] >= rel["cadence_days"]:
        score += 2
        reasons.append(f"已隔至少 {rel['cadence_days']} 天，可以回访")
    if rel["sent_today"] or rel["sent_week"] >= 2:
        score -= 4 if rel["sent_week"] >= 3 else 2
        reasons.append("近期已主动联系，降低优先级")
    return score


def visit_order(chosen, top):
    """Within each safety tier, show one post per friend before another from the same person."""
    result = []
    for status in ("ready", "review"):
        first, more, people = [], [], set()
        for pair in chosen:
            row = pair[1]
            if row["status"] != status:
                continue
            keys = {row["user_id"], "@" + row["author"]}
            (more if keys & people else first).append(pair)
            people.update(keys)
        if status == "ready" and top and 3 <= top < len(first):
            def fresh(pair):
                return not (pair[1].get("relationship") or pair[1]["memory"]) and pair[0] >= 2
            if not any(map(fresh, first[:top])) and not first[top - 1][1]["memory"]:
                new = next((i for i in range(top, len(first)) if fresh(first[i])), None)
                if new is not None:
                    first.insert(top - 1, first.pop(new))
                    first[top - 1][1]["reason"] += " · 暂无来往记录，可认识一下"
        result.extend(first + more)
    return result


def select(owner, mode, rows, cfg, notes, history, baseline, include_existing, at,
           prior=(), seen_profiles=(), match=(), top=None):
    """Filter hard boundaries before ranking. Limit distinct profiles before review."""
    blocked = {handle(s) for s in cfg["exclude"]}
    prior_ids = {i["id"] for i in prior}
    profiles = set(seen_profiles)
    profile_for = {i["author"]: i["user_id"] for i in prior if i["user_id"] in profiles}
    seen, chosen, skipped = set(), [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    def defer_follower(row):
        # Don't promote old followers from an explicit --include-existing review.
        if mode == "followers" and baseline is not None and row["user_id"] not in baseline:
            history["deferred"].add(row["user_id"])

    if mode == "visits":
        # Before spending the profile allowance, use only the IDs and prior local evidence.
        def priority(row):
            uid = row["user_id"]
            return (bool(notes.get(uid, {}).get("promise")),
                    visit_score(history.get("relations", {}).get(uid), []))
        rows = sorted(rows, key=priority, reverse=True)

    for row in rows:
        uid, author = row["user_id"], row["author"]
        key = (row["kind"], row["id"])
        if row["id"] in prior_ids or key in seen or key in history["actions"]:
            skip("已处理、待确认或重复")
            continue
        seen.add(key)
        if author in blocked or author == owner or row["opt_out"]:
            skip("本人、排除或谢绝互动")
            continue
        hidden = history.get("hidden", {})
        if key in hidden:
            until = hidden[key]
            if until is None or (until and instant(until) > at):
                skip("不再推荐" if until is None else "暂缓中")
                continue
        if ((mode == "replies" and row["root_author"] != owner)
                or (row["kind"] == "comment" and row["replied"] is True)):
            skip("非本人主帖或已回")
            continue
        if mode == "visits" and row["following"] is not True:
            skip("未确认是已关注朋友")
            continue
        if mode in DISCOVERY and not eligible_discovery(row):
            skip("需核实英文原创、主页、理由和动作前状态")
            continue
        if mode == "follower_posts" and not eligible_follower_post(row):
            skip("请重新确认新粉关系、原创和未回复状态")
            continue
        if mode == "commenters" and not eligible_commenter(row):
            skip("已关注或缺少未关注、主页和关注理由的核实记录")
            continue
        if mode == "followers":
            if row["follower"] is not True or row["following"] is True:
                skip("不是粉丝或已关注")
                continue
            if not include_existing and (baseline is None or uid in baseline) and key not in hidden:
                skip("首次基线或已见粉丝")
                continue
        content = row["text"].strip()
        body = re.sub(r"^(?:@[A-Za-z0-9_]{1,15}\s+)+", "", content).strip()
        mutual = mutual_only(row, mode, body)
        if (ADS.search(body) or (mutual and ADS.search(row["context"]))
                or (not mutual and MUTUAL_REQUEST.fullmatch(body))
                or (mode != "followers" and (not body or is_closing(body, mode, row)))):
            skip("收尾语、空白或广告")
            continue
        if mutual:
            if not history.get("mutual_revision"):
                skip("互粉号回关已关闭")
                continue
            if not can_follow_back(row):
                skip("互粉号须确认对方已关注且本人尚未关注")
                continue
            row["mutual_revision"] = history["mutual_revision"]
            row["mutual_checked_at"] = history["observed_at"]
        if match and not any(word.casefold() in content.casefold() for word in match):
            skip("不含指定词")
            continue
        if top == 0:
            skip("超过候选展示上限")
            defer_follower(row)
            continue
        # A browser and a numeric observation can refer to the same visible profile.
        # Count that profile once without merging the two contact histories.
        profile = profile_for.get(author, uid)
        if profile != uid and not (profile.startswith("@") or uid.startswith("@")):
            profile = uid
        if profile not in profiles and len(profiles) >= cfg["limits"]["profiles"]:
            skip("达到本轮查看人数上限")
            defer_follower(row)
            continue
        profiles.add(profile)
        profile_for[author] = profile
        row["category"], score = classify(body, mode)
        if mode == "commenters" and row["follower"] is True:
            row["category"] = "回关留言者"
        reasons = []
        if mutual:
            row["category"] = "互粉留言" if mode == "replies" else "互粉号回关"
            reasons.append("对方已关注，操作前再核一次关系")
        if score:
            reasons.append(row["category"])
        note = notes.get(uid, {})
        if note:
            row["memory"] = note["text"]
            if note["promise"]:
                reasons.append("曾答应给下文，核对进展")
                score += 20
        rel = history.get("relations", {}).get(uid)
        if rel:
            row["relationship"] = rel
        if mode == "visits":
            score += visit_score(rel, reasons)
        hits = [v for v in cfg["topics"] if v.casefold() in content.casefold()]
        if hits:
            score += 2
            reasons.append("共同话题 · " + "、".join(hits[:3]))
        if cfg["prefer_verified"] and row["verified"]:
            score += 1
        checks = review_checks(row, mode)
        if checks:
            row["status"] = "review"
        fallback = {"replies": "本人主帖下的留言", "visits": "已关注朋友的新动态",
                    "discover_posts": "英文原创，核对讨论后再评论",
                    "discover_profiles": "已看近期原创，核实未关注",
                    "discover_likes": "只认可这条原帖，核实未点赞",
                    "follower_posts": "回访新粉的原创帖，关注另行核对",
                    "commenters": "已回复本人楼下的留言，核对主页关系后再决定",
                    "followers": "核对主页与近期原创后再决定"}[mode]
        row["reason"] = " · ".join(checks + (reasons or [fallback]))
        chosen.append((score, row))
    chosen.sort(key=lambda pair: (pair[1]["status"] != "ready", -pair[0],
                                  -instant(pair[1]["created_at"]).timestamp() if pair[1].get("created_at") else 0))
    if mode == "visits":
        chosen = visit_order(chosen, top)
    if top is not None and len(chosen) > top:
        skipped["超过候选展示上限"] = len(chosen) - top
        for _, row in chosen[top:]:
            defer_follower(row)
        chosen = chosen[:top]
    return [row for _, row in chosen], profiles, skipped
