"""Cross-host print and coverage regression tests. All records are fictional."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import edition
from print_checks import review_copy, ratios
from receipts import inspect_folder


class PrintTest(unittest.TestCase):
    def setUp(self):
        self.book = json.loads((ROOT / "examples/book.json").read_text(encoding="utf-8"))

    def test_percentage_equalities(self):
        for s in ["3,000÷14,000 = 21.428571%", "3/14＝**21.43％**", "1/0≈5%", "3/14≈21.42%"]:
            with self.subTest(s=s), self.assertRaises(ValueError):
                ratios(s, "test")
        for s in ["3÷14≈21.43%", "3/14≈21.428571%", "1/4 = 25%", "−1/4 = −25%"]:
            self.assertEqual(len(ratios(s, "test")), 1)
        self.assertFalse(ratios("1 + 1 / 3 ≈ 133.33%", "test"))

    def test_same_checks_for_copy_alt_and_table(self):
        page = self.book["pages"][0]
        for container, key in [(self.book, "post"), (page, "alt"), (page["title"], 1)]:
            orig = container[key]
            container[key] = "3/14 = 21.43%"
            with self.assertRaisesRegex(ValueError, "等号"):
                review_copy(self.book)
            container[key] = orig
        page["left"].append(["table", ["数"], [["3/14=21.43%"]], [694], -1])
        with self.assertRaisesRegex(ValueError, "left"):
            review_copy(self.book)

    def test_repetition_and_quotes(self):
        self.book["post"] = "句子" * 80
        self.book["pages"][0]["right"].extend([
            ["formula", "3 / 14 ≈ 21.43%"], ["sums", [["比率", "3÷14≈21.4286%"]]],
            ["quotes", [["误写", "3 / 14 = 21.43%"], ["修正", "3 / 14 ≈ 21.43%"]]]])
        notes = review_copy(self.book)
        self.assertTrue(any("配文" in n for n in notes))
        self.assertTrue(any("除法" in n for n in notes))
        self.assertTrue(any("箭头" in n for n in notes))

    def test_precise_label_is_reviewed_even_without_equals(self):
        self.book["pages"][0]["right"].append(["p", "精确边界为 **21.4286%**"])
        self.assertTrue(any("精确" in s for s in review_copy(self.book)))
        self.book["pages"][0]["right"][-1] = ["p", "精确边界为 3/14，约为 21.4286%"]
        self.assertFalse(any("精确" in s for s in review_copy(self.book)))

    def test_number_units_stay_on_one_line(self):
        try:
            import typeset
        except ImportError:
            self.skipTest("no Pillow")
        with patch.object(typeset, "width", side_effect=lambda s, *_: len(s)):
            for amount in ["2,800 元", "100 只", "**100** 只", "−21.43%", "3.0 个百分点", "55 元/只",
                           "3/14", "3 / 14", "3,000/14,000"]:
                text = amount.replace("**", "")
                lines = typeset.rows("前文" + amount, box=len(text) + 1)
                self.assertEqual(len(lines), 2)
                self.assertEqual("".join(t[0] for t in lines[1][1]), text)

    def test_staging_cleanup_after_error_keeps_siblings(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            other = root / ".xgarden-original"
            other.mkdir()
            with self.assertRaises(RuntimeError):
                with edition.render_stage(root) as stage:
                    self.assertEqual(stage.parent.resolve(), root.resolve())
                    (stage / "partial").write_text("x")
                    raise RuntimeError("interrupted render")
            self.assertEqual(list(root.iterdir()), [other])


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "receipts"
        self.out.mkdir()

    def save(self, name, **fields):
        path = self.out / (name + ".json")
        path.write_text(json.dumps({"workspaceId": "example", "kbMode": "v2", **fields}),
                        encoding="utf-8-sig")
        return path

    def test_daily_and_search_only_leave_gaps(self):
        self.save("search", ok=True, query="x", results=[{"kind": "conflict", "cardId": "CF:1"}], total=1)
        (self.out / "review.json").write_text(json.dumps({"ok": True, "workspaceId": "example",
            "review": {"id": "entry", "rawMarkdown": "sensitive body"}}))
        cli = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/garden.py"),
                              "--home", str(self.base / "unused"), "evidence", str(self.out),
                              "--workspace", "example"], check=True, capture_output=True, encoding="utf-8")
        report = json.loads(cli.stdout)
        self.assertFalse((self.base / "unused").exists())
        self.assertNotIn("sensitive body", cli.stdout)
        self.assertIn("daily", report["bodies"])
        self.assertTrue(any("冲突矩阵正文" in s for s in report["gaps"]))
        self.assertTrue(any("原研判" in s for s in report["gaps"]))

    def test_raw_receipts_cross_checked_by_group(self):
        for action in ("cognition", "method", "conflict", "ledger"):
            self.save(action, action=action, results=[{"id": "example"}], total=1)
        self.save("bodies", action="read", items=[
            {"id": "C:101", "text": "a"}, {"id": "M:101", "text": "b"},
            {"id": "CF:101", "text": "c"}, {"book": "judgments", "id": "original", "text": "d"},
            {"book": "dailyReviews", "id": "daily", "text": "e"}])
        result = inspect_folder(self.out, "example")
        self.assertEqual(result["gaps"], [])
        self.assertEqual(result["bodies"]["conflict"], ["CF:101"])
        self.assertNotIn("passed", result)

    def test_do_not_count_empty_or_failed_responses(self):
        for fields in [{"workspaceId": "other"}, {"ok": False}, {"kbMode": "demo"},
                       {"action": "read", "items": [{"id": "C:100", "text": ""}]}]:
            self.save("entry", **fields)
            with self.assertRaises(ValueError):
                inspect_folder(self.out, "example")
        (self.out / "entry.json").write_bytes(b"")
        with self.assertRaises(ValueError):
            inspect_folder(self.out, "example")

    def test_zero_hits_do_not_infer_library_from_name(self):
        self.save("conflict", ok=True, query="x", results=[], total=0)
        result = inspect_folder(self.out, "example")
        self.assertFalse(result["searches"])
        self.assertTrue(any("零命中" in s for s in result["gaps"]))
