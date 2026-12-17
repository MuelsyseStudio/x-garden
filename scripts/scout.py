"""Read-only topic research from existing X Garden evidence."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from itertools import islice
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median

import inbox
import insights
import monitor
from curate import END, RESOLVED, SPAM, classify, handle, instant, is_risky, number, require, string


def add_cli(sub):
    p = sub.add_parser("scout", help="只读选题研究，按同帖龄比较、归纳留言并选取实测问题")
    p.add_argument("brief", type=Path, nargs="?", help="选题与同行材料，可单用 --monitor 或 --inbox")
    p.add_argument("--monitor", type=Path, help="复用 monitor 的输入 JSON 和同目录官方 CSV")
    p.add_argument("--previous", type=Path, action="append", default=[], help="monitor 历史快照")
    p.add_argument("--inbox", type=Path, action="append", default=[], help="回评快照，可重复")
    p.add_argument("--hours", type=int, choices=[h for h, _ in insights.WINDOWS], default=24)
    p.add_argument("--top", type=int, default=3, help="最多推荐几题，默认 3")
    p.add_argument("--json", type=Path, help="另存私人报告，仅写新文件")


def link(author, key):
    return f"https://x.com/{author}/status/{key}"


def rows(doc, key):
    values = doc.get(key, [])
    require(isinstance(values, list) and all(isinstance(v, dict) for v in values),
            f"{key} 应为对象数组")
    return values


def samples(points, hours, as_of):
    """First reading in a fixed age window. Never look ahead or backfill missed windows."""
    observations = defaultdict(dict)
    identities = {}
    grace = dict(insights.WINDOWS)[hours]
    for r in points:
        key, author = number(r["id"]), handle(r["author"])
        posted, seen = instant(r["published"]), instant(r["at"])
        metric = r["metric"]
        require(posted <= seen <= as_of, "发帖、观察、研究截止时间顺序有误")
        identity = author, posted, metric
        require(identities.setdefault(key, identity) == identity, "同帖作者、时间或指标冲突")
        if r.get(metric) is None:
            continue
        value = insights.count(r[metric])
        require(observations[key].setdefault(seen, value) == value, "同帖同刻读数冲突")
    by_author = defaultdict(list)
    result = []
    for key, (author, created, metric) in sorted(identities.items(), key=lambda pair: pair[1][1]):
        history = by_author[author, metric]
        start = created + timedelta(hours=hours)
        end = start + timedelta(minutes=grace)
        valid = sorted(t for t in observations[key] if start <= t <= end)
        item = dict(id=key, url=link(author, key), metric=metric, author=author,
                    published=created.isoformat(), status="upcoming" if as_of < start else
                    "due" if as_of <= end else "missed")
        result.append(item)
        if not valid:
            continue
        at = valid[0]
        value = observations[key][at]
        prior = list(islice((p for p in reversed(history) if p[0] < created and p[1] <= at), 20))[::-1]
        baseline = median(p[2] for p in prior) if prior else None
        n = len(prior)
        status = ("insufficient" if n < 5 else "zero_median" if not baseline else
                  "ordinary" if value < 3 * baseline else "candidate" if n < 20 else "outlier")
        control = min(reversed(prior), key=lambda p: abs(p[2] - baseline)) if prior else None
        item.update(status=status, at=at.isoformat(), value=value, n=n, median=baseline,
                    multiple=insights.ratio(value, baseline), baseline_ids=[p[3] for p in prior],
                    control=dict(url=link(author, control[3]), value=control[2],
                                 at=control[1].isoformat()) if control else None)
        history.append((created, at, value, key))
    return result


def demand(comments, owner, as_of):
    """An ID counts once. An observed reply does not establish resolution."""
    merged, skipped = {}, Counter()
    for r in comments:
        key, author, root = number(r["id"]), handle(r["author"]), number(r["root_id"])
        require(root != key, "留言和原帖 ID 相同")
        body = re.sub(r"^(?:@[a-z0-9_]+\s+)+", "", string(r["text"], 100000).strip(), flags=re.I).strip()
        at = instant(r["created_at"]) if r.get("created_at") else None
        require(not at or at <= as_of, "留言晚于研究截止")
        for k in ("resolved", "replied", "opt_out", "needs_review"):
            require(r.get(k) is None or type(r[k]) is bool, f"{k} 应为布尔值或 null")
        kind = classify(body, "replies")[0]
        if re.search(r"希望|能否加|想要|求支持|feature request|please add", body, re.I):
            kind = "需求"
        elif re.search(r"不同意|不对|有误|反例|不成立|担心|容易封|disagree|counterexample", body, re.I):
            kind = "异议"
        entry = dict(id=key, author=author, root_id=root, url=link(author, key), text=body,
                     kind=kind, replied=r.get("replied"), resolved=r.get("resolved"),
                     created_at=at.isoformat() if at else None,
                     review=bool(r.get("needs_review") or is_risky(body, string(r.get("context", ""), 100000),
                                                                 string(r.get("parent_text", ""), 100000))),
                     opt_out=bool(r.get("opt_out")))
        old = merged.get(key)
        if old:
            skipped["duplicate"] += 1
            require(all(old[k] == entry[k] for k in ("author", "root_id", "text")), "重复留言语境冲突")
            for field in ("opt_out", "review", "replied", "resolved"):
                if old[field] is True or entry[field] is None:
                    entry[field] = old[field]
            require(not (entry["created_at"] and old["created_at"]) or old["created_at"] == entry["created_at"],
                    "相同留言发布时间冲突")
            entry["created_at"] = old["created_at"] or entry["created_at"]
        merged[key] = entry
    out = []
    for entry in merged.values():
        body = entry["text"]
        if (entry.pop("opt_out") or entry["author"] == owner or not body or SPAM.search(body)
                or END.fullmatch(body) or RESOLVED.fullmatch(body)):
            skipped["excluded"] += 1
        elif entry["resolved"]:
            skipped["resolved"] += 1
        elif entry["kind"] == "交流":
            skipped["other"] += 1
        else:
            out.append(entry)
    return out, dict(skipped)


def recommendations(topics, questions, observed, own, as_of):
    """Rank by independent readers, with a separate path for attributable saves or follows."""
    by_post = {r["id"]: r for r in observed}
    own_posts = {r["id"]: r for r in own}
    proposals, seen, matched = [], set(), set()
    for topic in topics:
        require(topic.keys() <= {"question", "keywords", "evidence", "post_ids", "test"},
                "选题包含未知字段")
        title = string(topic["question"], 200).strip()
        require(title and title.casefold() not in seen, "选题问题为空或重复")
        seen.add(title.casefold())
        terms = topic.get("keywords", [])
        require(isinstance(terms, list) and len(terms) <= 30, "关键词应为数组，最多 30 个")
        terms = [string(term, 64).strip().casefold() for term in terms]
        require(all(terms), "关键词不能为空")
        ids = topic.get("post_ids", [])
        require(isinstance(ids, list) and all(number(i) in by_post for i in ids)
                and len(set(ids)) == len(ids), "选题来源需为已导入的原创帖且不得重复")
        replies = [q for q in questions if q["root_id"] in ids or
                   any(term in q["text"].casefold() for term in terms)]
        readers = len({q["author"] for q in replies})
        signals = [by_post[i] for i in ids if by_post[i]["status"] in ("candidate", "outlier")]
        own_signals = [own_posts[i] for i in ids if i in own_posts and
                       (own_posts[i].get("attributed_follows") or own_posts[i].get("bookmarks"))]
        proof = string(topic.get("evidence", ""), 500).strip()
        test = string(topic.get("test", ""), 500).strip()
        needs = []
        if not proof:
            needs.append("补充自己能展示的资料或作品")
        if not test:
            needs.append("写清验证动作和失败条件")
        if not (readers or signals or own_signals):
            needs.append("未找到匹配问题、异常曝光或收藏关注记录")
        matched.update(q["id"] for q in replies)
        dates = [instant(q["created_at"]) for q in replies if q["created_at"]]
        weekly = [sum(as_of - timedelta(days=d+7) < date <= as_of - timedelta(days=d)
                      for date in dates) for d in (0, 7)]
        proposals.append(dict(question=title, evidence=proof, test=test, gaps=needs,
            readers=readers, comments=len(replies), types=dict(Counter(q["kind"] for q in replies)),
            unresolved=sum(q["resolved"] is False for q in replies),
            resolution_unknown=sum(q["resolved"] is None for q in replies),
            recent_7d=weekly[0], prior_7d=weekly[1], undated=len(replies)-len(dates),
            sources=[q["url"] for q in replies], posts=[by_post[i]["url"] for i in ids],
            high_reach=[s["id"] for s in signals], saved_or_followed=[p["id"] for p in own_signals],
            review=any(q["review"] for q in replies) or is_risky(title, proof, test, *terms)))
    proposals.sort(key=lambda p: (p["readers"], len(p["saved_or_followed"]),
                                  len(p["high_reach"]), p["unresolved"]), reverse=True)
    return proposals, [q["id"] for q in questions if q["id"] not in matched]


def analyze(args):
    require(1 <= args.top <= 30, "选题数量应在 1–30 之间")
    require(args.monitor or not args.previous, "历史快照请搭配 --monitor 使用")
    brief = monitor.records(args.brief) if args.brief else {}
    require(brief.keys() <= {"account", "demo", "as_of", "topics", "posts", "comments"},
            "选题材料含未知字段")
    inputs = [brief] if args.brief else []
    snapshots = [monitor.records(path) for path in args.inbox]
    require(all(s.get("mode") == "replies" for s in snapshots), "仅接受 replies 快照")
    inputs.extend(snapshots)
    report, point = {}, {}
    if args.monitor:
        report, point = monitor.analyze(args.monitor, previous=args.previous)
        inputs.append(report)
    require(inputs, "请提供选题材料、--inbox 或 --monitor")
    owner = handle(inputs[0]["account"])
    demo = inputs[0].get("demo", False)
    require(type(demo) is bool and all(handle(d["account"]) == owner and d.get("demo", False) is demo
                for d in inputs), "请勿混用不同账号或演示与真实材料")
    times = [instant(d["as_of"]) for d in inputs]
    end = times[0] if args.brief else max(times)
    require(max(times) <= end, "来源时间晚于选题材料截止")
    comments = list(rows(brief, "comments"))
    coverage = None
    if snapshots:
        # Use the existing inbox merger without ever opening the user's ledger.
        with closing(sqlite3.connect(":memory:")) as db:
            inbox.setup(db)
            batch = inbox.prepare(db, inbox.combine(snapshots)[0])
        coverage = batch["coverage"]
        comments.extend(r for r in batch["items"] if r["root_author"] == owner)
    questions, excluded = demand(comments, owner, end)

    originals = {p["id"] for p in point.get("content", []) if p["kind"] == "original"}
    points = [dict(p, metric="impressions", author=owner)
              for p in point.get("content", []) if p["id"] in originals]
    unknown, non_original = set(), set()
    for post in [*rows(brief, "posts"), *point.get("watch", [])]:
        require(handle(post["author"]) != owner, "本人主帖只接受官方监测数据")
        require(post.get("original") is None or type(post["original"]) is bool, "原帖标记不正确")
        if post.get("original") is not True:
            unknown.add(number(post["id"]))
            if post.get("original") is False:
                non_original.add(post["id"])
            continue
        points.append(dict(post, metric="views"))
    known = {p["id"] for p in points}
    require(not non_original.intersection(known) and not unknown.intersection(originals), "同一帖子原创标记冲突")
    unknown.difference_update(known)
    observed = samples(points, args.hours, end)
    own = []
    for r in report.get("content", []):
        if r["kind"] != "original":
            continue
        row = {k: r.get(k) for k in ("id", "at", "published", "impressions", "bookmarks",
                                     "attributed_follows", "profile_visits", "replies")}
        for field in ("bookmarks", "attributed_follows"):
            row[field+"_per_1k"] = insights.ratio(row[field], row["impressions"], 1000)
        row.update(url=link(owner, row["id"]),
                   age_hours=round((instant(row["at"])-instant(row["published"])).total_seconds()/3600, 2))
        own.append(row)
    own.sort(key=lambda p: (p["attributed_follows"] or 0, p["bookmarks"] or 0), reverse=True)
    candidates, unmatched = recommendations(rows(brief, "topics"), questions, observed, own, end)
    ready = [t for t in candidates if not t["gaps"]]
    return dict(account=owner, demo=demo, as_of=end.isoformat(), hours=args.hours,
                sample_status=dict(Counter(r["status"] for r in observed)),
                ignored_post_ids=sorted(unknown), comparisons=observed, own=own,
                velocity=report.get("watch", []), coverage=coverage, excluded=excluded,
                questions=questions, unmatched=unmatched, ideas=ready[:args.top],
                pending=[t for t in candidates if t["gaps"]], more=len(ready[args.top:]),
                notes=["按作者和帖龄比较，5–19 条历史只列线索。当前累计收藏和关注单列，不推断因果。",
                       "两周数字仅统计已提供且有时间的留言。不同用户名按线索计，已回复不代表问题已解决。",
                       "选题需核对原楼、证据和授权，review 为风险提示，所有建议均未通过发布核验。"])


def run(args):
    result = analyze(args)
    if not args.json:
        return result
    require(args.json.suffix.lower() == ".json", "请指定新的 .json 文件")
    with args.json.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")
    return dict(account=result["account"], ideas=len(result["ideas"]), file=str(args.json.absolute()))
