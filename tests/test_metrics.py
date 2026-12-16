import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import metrics
from curate import GardenError


class MetricsTests(unittest.TestCase):
    row = {"id": "99", "kind": "reply", "hours": 24}

    def report(self, *rows, **kwargs):
        return metrics.report(dict(account="garden_demo", demo=True, posts=list(rows), **kwargs))

    def test_example_distinguishes_windows_and_attribution(self):
        data = json.loads((ROOT / "examples" / "metrics.json").read_text(encoding="utf-8"))
        result = metrics.report(data)
        self.assertTrue(result["demo"])
        a, b, c = result["groups"]
        self.assertEqual((a["kind"], a["hours"], a["samples"]), ("original", 24, 3))
        self.assertEqual(a["impressions"], {"observed": 3, "total": 3100, "median": 1000})
        self.assertEqual(a["profile_visits"], {"observed": 2, "total": 32})
        self.assertEqual(a["conversion"], dict(paired_posts=2, impressions=1600,
                                                attributed_follows=4, rate_pct=0.25))
        self.assertEqual((b["kind"], b["impressions"]["median"]), ("reply", 250))
        self.assertEqual((c["hours"], c["impressions"]["total"]), (72, 2600))
        self.assertEqual(result["account_period"]["new_follows"], 11)
        self.assertEqual(result["account_period"]["net_follows"], 7)

    def test_unknown_and_zero_remain_distinct(self):
        group = self.report(self.row, dict(self.row, id="100", impressions=0, attributed_follows=0),
                            dict(self.row, id="101", attributed_follows=1))["groups"][0]
        self.assertEqual(group["impressions"], dict(observed=1, total=0, median=0))
        self.assertEqual(group["profile_visits"], dict(observed=0, total=None))
        self.assertEqual(group["attributed_follows"]["total"], 1)
        self.assertIsNone(group["conversion"]["rate_pct"])
        self.assertIsNone(group["conversion"]["attributed_follows"])
        group = self.report(dict(self.row, impressions=100, attributed_follows=0))["groups"][0]
        self.assertEqual(group["conversion"]["rate_pct"], 0)

    def test_missing_or_negative_account_change(self):
        period = dict(start="2026-01-02T00:00:00Z", end="2026-01-03T00:00:00Z", followers_end=5)
        result = self.report(self.row, account_period=period)
        self.assertIsNone(result["account_period"]["net_follows"])
        period["followers_start"] = 8
        result = self.report(self.row, account_period=period)
        self.assertEqual(result["account_period"]["net_follows"], -3)
        self.assertIsNone(result["account_period"]["new_follows"])
        for bad in (dict(end=period["start"]), dict(start="2026-01-01"), dict(new_follows=-1)):
            with self.assertRaises(GardenError):
                self.report(self.row, account_period=period | bad)

    def test_reject_mixed_ids_duplicates_and_unknown_fields(self):
        for bad in ({}, {"hours": 72, "kind": "original"}):
            with self.subTest(bad=bad), self.assertRaises(GardenError):
                self.report(self.row, self.row | bad)
        for bad in ({"kind": "post"}, {"id": 100},
                    {"hours": 0}, {"hours": True}, {"impressions": "1k"},
                    {"attributed_follows": -1}, {"profile_visits": False}, {"profile_visit": 3}):
            with self.subTest(bad=bad), self.assertRaises(GardenError):
                self.report(self.row | bad)


if __name__ == "__main__":
    unittest.main()
