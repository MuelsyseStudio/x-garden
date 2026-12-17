"""Offline coverage of srw CLI, MCP and workbench.cjs receipts. Never opens a service."""
from collections import defaultdict
import hashlib
import json
import stat

from curate import require

SCOPES = ("cognition", "method", "conflict", "ledger")
TITLES = ("行业认知", "方法", "冲突矩阵", "独立台账")
PREFIX = {"C": "cognition", "M": "method", "CF": "conflict"}


def classify(record):
    if "book" in record:
        return {"judgments": "judgment", "backfills": "backfill", "specialEntries": "special",
                "dailyReviews": "daily"}.get(record["book"])
    key, _, number = str(record.get("id", "")).partition(":")
    return PREFIX.get(key) if number.isdecimal() else None


def inspect_folder(folder, workspace):
    require(workspace.strip() and folder.is_dir(), "指定独立核准的工作区与本轮回执目录")
    searches, bodies, warnings, receipts = set(), defaultdict(set), [], []
    mode_checked = False

    def body(group, key, text, entry):
        require(group and isinstance(key, str) and key.strip() and
                isinstance(text, str) and text.strip(), f"{entry['file']} 无可识别的编号或正文")
        bodies[group].add(key)
        entry.setdefault("records", []).append({
            "group": group, "id": key, "chars": len(text),
            "body_sha256": hashlib.sha256(text.encode()).hexdigest()
        })

    for p in sorted(folder.glob("*.json")):
        require(not p.is_symlink() and p.is_file() and not
                getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                f"{p.name} 需要本地普通文件")
        require(0 < p.stat().st_size <= 16_000_000, f"{p.name} 回执为空或过大")
        raw = p.read_bytes()
        try:
            result = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeError, ValueError) as exc:
            raise ValueError(f"{p.name} 并非 UTF-8 JSON 回执") from exc
        require(isinstance(result, dict) and result.get("ok", True) is True and not result.get("error"),
                f"{p.name} 工具返回错误")
        require(result.get("workspaceId") == workspace, f"{p.name} 工作区不符或缺失")
        mode = result.get("kbMode")
        require(mode == "v2" or ("kbMode" not in result and
                ("review" in result or "anchors" in result)), f"{p.name} 投研模式缺失或不符")
        mode_checked |= mode == "v2"
        action = result.get("action")
        entry = {"file": p.name, "sha256": hashlib.sha256(raw).hexdigest(),
                 "checkedAt": result.get("checkedAt")}
        receipts.append(entry)
        if "results" in result:
            rows = result["results"]
            total = result.get("total")
            require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
                    and type(total) is int and total >= len(rows) and bool(rows) == bool(total),
                    f"{p.name} 检索结果或命中数不完整")
            if action in SCOPES:
                groups = {action}
            else:
                groups = {r.get("kind") for r in rows}
                groups = {"method" if g == "methodology" else g for g in groups}
            require(groups.issubset(SCOPES), f"{p.name} 未知检索类型")
            if not groups:
                warnings.append(f"{p.name} 零命中且响应未带检索类别，请结合原命令核查")
            elif len(groups) > 1:
                warnings.append(f"{p.name} 混合检索，须按库分别核查")
            else:
                searches.update(groups)
            entry.update(search=sorted(groups), total=total, shown=len(rows))
        elif action == "read":
            items = result.get("items")
            require(isinstance(items, list) and items, f"{p.name} 未返回原文")
            for item in items:
                require(isinstance(item, dict), f"{p.name} 原文格式不符")
                body(classify(item), item.get("id"), item.get("text"), entry)
        elif isinstance(result.get("card"), dict):
            group = {"cognition": "cognition", "methodology": "method"}.get(result.get("kind"))
            require(group and group == classify({"id": result.get("cardId")}),
                    f"{p.name} 卡号与类别不符")
            body(group, result.get("cardId"), result["card"].get("rawText"), entry)
        elif isinstance(result.get("review"), dict):
            review = result["review"]
            body("daily", review.get("id") or result.get("date"), review.get("rawMarkdown"), entry)
        elif isinstance(result.get("anchors"), list):
            entry["anchors"] = len(result["anchors"])
        elif "versions" in result and "ledger" in result:
            entry["versions"] = result["versions"]
        else:
            raise ValueError(f"{p.name} 未识别的回执，请将诊断、清单和私稿移到原始回执目录之外")
    require(receipts and mode_checked, "没有可确认 v2 工作区的原始回执")
    for group, title in zip(SCOPES, TITLES):
        if group not in searches:
            warnings.append(f"缺{title}的检索定位")
        if group != "ledger" and not bodies.get(group):
            warnings.append(f"缺{title}正文，搜索摘要不计")
    if not bodies.get("judgment"):
        warnings.append("未见原研判正文，日复盘、回填与观察锚不能代替")
    if not bodies.get("daily"):
        warnings.append("未见日复盘正文")
    return {"workspaceId": workspace, "kbMode": "v2", "searches": sorted(searches),
            "bodies": {k: sorted(v) for k, v in bodies.items()}, "gaps": warnings,
            "receipts": receipts, "scope": "仅列回执覆盖。未认证来源、时序、卡片有效性、适用性、终稿或发布权限。"}
