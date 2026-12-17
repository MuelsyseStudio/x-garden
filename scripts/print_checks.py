"""Narrow preflight for illustrated copy, independent of PNG dependencies."""
from fractions import Fraction
import re

from curate import require

# Only complete, plain ratios. Do not evaluate arbitrary text or parts of
# compound expressions, such as (new-old)/old or 1 + a / b.
_NUMBER = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_RATIO = re.compile(
    rf"(?<![0-9,.%])(?P<n>{_NUMBER})\s*[/÷]\s*(?P<d>{_NUMBER})"
    rf"\s*(?P<op>=|≈)\s*(?P<p>[+-]?[0-9]+(?:\.[0-9]+)?)\s*%"
)
_TRANS = str.maketrans("＝％−／＋", "=%-/+")
_EXACT_RATE = re.compile(r"精确(?:值|边界|门槛|比率|比例|毛利率|追平线|阈值)?"
                         r"\s*(?:为|是|等于|[=:：])?\s*[+-]?\d+(?:\.\d+)?\s*%")


def ratios(value, where):
    text = value.replace("**", "").translate(_TRANS)
    found = []
    for match in _RATIO.finditer(text):
        before = text[:match.start()].rstrip()
        after = text[match.end():].lstrip()
        if (before.endswith(tuple("0123456789.+-×÷*/^")) or
                after.startswith(tuple("+-×÷*/^"))):
            continue
        n, d, op, percent = match.groups()
        a, b = (Fraction(s.replace(",", "")) for s in (n, d))
        require(b, f"{where} 分母不能为零。{match.group()}")
        exact = 100 * a / b
        places = len(percent.partition(".")[2])
        error = abs(exact - Fraction(percent))
        require(error * (10 ** places) * 2 <= 1,
                f"{where} 请重算百分比和舍入位数。{match.group()}")
        require(op != "=" or not error,
                f"{where} 等号两边不相等。{match.group()}。保留精确分数，四舍五入用 ≈，再代回比较。")
        found.append((a, b))
    return found


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def review_copy(data):
    notes = []

    def inspect(value, where):
        if _EXACT_RATE.search(value.replace("**", "").translate(_TRANS)):
            notes.append(f"{where} 标成精确的百分数请核原始分数。有限小数只要经过舍入，就写约数并保留精确分数。")
        return ratios(value, where)

    if len(data["post"]) > 140:
        notes.append("图文配文较长。先保留读者问题、关键前提和看图理由，删掉与图表重复的推导。")
    for key in ("post", "running", "series", "foot"):
        inspect(data[key], key)
    for i, page in enumerate(data["pages"], 1):
        for key in ("title", "alt", "topic"):
            for value in strings(page.get(key)):
                inspect(value, f"第 {i} 页 {key}")
        seen = set()
        for side in ("left", "right"):
            for j, block in enumerate(page[side], 1):
                kind = block[0]
                where = f"第 {i} 页 {side} 第 {j} 块"
                if kind in ("transcript", "quotes"):
                    continue  # Verbatim material may itself contain a mistake.
                if kind == "flow":
                    notes.append(f"{where} 为双向箭头。核对两方向是否都成立，比较两种口径宜用并列表。")
                for value in strings(block[1:]):
                    for ratio in inspect(value, where):
                        if ratio in seen:
                            notes.append(f"{where} 这组除法已出现过，考虑改放代回结果或反例。")
                        seen.add(ratio)
    return list(dict.fromkeys(notes))
