#!/usr/bin/env python3
"""Offline summaries of the owner's own observations. No X API or database."""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

from curate import handle, instant, number, require


POST = ("impressions", "profile_visits", "attributed_follows")
PERIOD = ("profile_visits", "new_follows", "followers_start", "followers_end")


def _counts(row, fields):
    data = {name: row.get(name) for name in fields}
    for name, value in data.items():
        require(value is None or type(value) is int and 0 <= value < 2**52,
                f"{name} 须为非负整数或 null，不能使用缩写或估算")
    return data


def _summarize(hours, kind, rows):
    result = dict(hours=hours, kind=kind, samples=len(rows))
    for name in POST:
        known = [row[name] for row in rows if row[name] is not None]
        result[name] = dict(observed=len(known), total=sum(known) if known else None)
        if name == "impressions":
            result[name]["median"] = median(known) if known else None
    # Only sum the common denominator, never divide independently observed totals.
    paired = [r for r in rows if r["impressions"] and r["attributed_follows"] is not None]
    views = sum(r["impressions"] for r in paired)
    follows = sum(r["attributed_follows"] for r in paired)
    result["conversion"] = dict(paired_posts=len(paired), impressions=views if paired else None,
                                attributed_follows=follows if paired else None,
                                rate_pct=round(100 * follows / views, 6) if paired else None)
    return result


def report(data):
    require(isinstance(data, dict) and data.keys() <= {"account", "demo", "posts", "account_period"},
            "请输入单个账号的流量记录，检查顶层字段")
    demo = data.get("demo", False)
    require(type(demo) is bool, "demo 必须为布尔值")
    owner = handle(data.get("account"))
    require(isinstance(data.get("posts"), list) and data["posts"], "posts 至少需要一条观测")
    groups, kinds, seen = defaultdict(list), {}, set()
    for row in data["posts"]:
        require(isinstance(row, dict) and row.keys() <= {"id", "kind", "hours", *POST},
                "请检查 posts 内的字段名")
        post = number(row.get("id"))
        kind, hours = row.get("kind"), row.get("hours")
        require(kind in ("original", "reply"), "kind 仅支持 original 或 reply")
        require(type(hours) is int and hours > 0, "hours 须为发布后观察的正整数小时数")
        require(kinds.setdefault(post, kind) == kind, f"帖子 {post} 类型前后不一致")
        require((post, hours) not in seen, f"帖子 {post} 的 {hours} 小时观测重复")
        seen.add((post, hours))
        groups[hours, kind].append(_counts(row, POST))
    period = data.get("account_period")
    if period is not None:
        require(isinstance(period, dict) and period.keys() <= {"start", "end", *PERIOD},
                "请检查 account_period 字段名")
        require(instant(period.get("start")) < instant(period.get("end")), "账号统计期起止时间无效")
        period = dict(start=period["start"], end=period["end"], **_counts(period, PERIOD))
        start, end = period["followers_start"], period["followers_end"]
        period["net_follows"] = end - start if None not in (start, end) else None
    return dict(account=owner, demo=demo, account_period=period,
                groups=[_summarize(h, k, rows) for (h, k), rows in sorted(groups.items())])


def main(argv=None):
    p = argparse.ArgumentParser(description="X Garden · 按帖型和观察小时数分组复盘，仅读本地 JSON")
    p.add_argument("file", type=Path)
    path = p.parse_args(argv).file
    try:
        require(path.stat().st_size <= 16_000_000, "单份输入请小于 16 MB")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        print(json.dumps(report(data), ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(f"未完成 · {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
