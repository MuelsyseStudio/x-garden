"""Offline topic evidence, using fictional snapshots only."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import garden
import scout
from curate import GardenError

EX = ROOT / "examples"


class ScoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.path = self.work / "brief.json"
        self.doc = garden.load(EX/"scout.json")
        self.parser = garden.parser()

    def analyze(self, *args):
        self.path.write_text(json.dumps(self.doc), encoding="utf8")
        return scout.analyze(self.parser.parse_args(["scout", str(self.path), *map(str, args)]))

    def test_example_groups_and_evidence(self):
        data = self.analyze()
        self.assertEqual(len(data["ideas"]), 2)
        first = data["ideas"][0]
        self.assertEqual((first["readers"], first["comments"], first["resolution_unknown"]), (2,3,2))
        self.assertEqual(len(first["sources"]), 3)
        self.assertEqual(first["high_reach"], ["4106"])
        self.assertEqual(data["pending"][0]["readers"], 1)
        self.assertEqual(len(data["pending"][0]["gaps"]), 2)
        hit = data["comparisons"][-1]
        self.assertEqual((hit["n"], hit["multiple"], hit["status"]), (5, 4.1, "candidate"))
        self.assertEqual(hit["control"]["value"], 100)
        self.assertNotIn("4106", hit["baseline_ids"])
        self.assertEqual(self.analyze("--top", 1)["more"], 1)

    def test_rolling_last_twenty_and_no_lookahead(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        points = []
        for i in range(1, 24):
            dt = start + timedelta(days=i)
            points.append(dict(id=str(i), author="other", metric="views", published=dt.isoformat(),
                               at=(dt+timedelta(days=1)).isoformat(), views=300 if i==23 else 100))
        items = scout.samples(points[::-1], 24, start+timedelta(days=24))
        self.assertEqual(items[-1]["baseline_ids"], [str(i) for i in range(3, 23)])
        self.assertEqual(items[-1]["status"], "outlier")
        points[21]["published"] = (start+timedelta(days=23, seconds=-5)).isoformat()
        points[21]["at"] = (start+timedelta(days=24, seconds=2)).isoformat()
        items = scout.samples(points, 24, start+timedelta(days=25))
        self.assertNotIn("22", items[-1]["baseline_ids"])

    def test_never_pool_different_authors_or_backfill(self):
        self.doc["posts"][0]["author"] = "newcomer"
        self.assertEqual(self.analyze()["comparisons"][-1]["status"], "insufficient")
        self.doc["posts"][1]["at"] = "2026-12-11T09:30:01Z"
        self.assertEqual(self.analyze()["comparisons"][1]["status"], "missed")
        self.doc["posts"][1]["at"] = "2026-12-11T09:30:00Z"
        self.assertEqual(self.analyze()["comparisons"][1]["value"], 98)
        self.assertEqual(self.analyze("--hours", 1)["sample_status"], {"missed":6})

    def test_same_post_first_sample_and_conflicts(self):
        p = self.doc["posts"][-1]
        self.doc["posts"].insert(0, dict(p, at="2026-12-15T09:12:00Z", views=500))
        self.assertEqual(self.analyze()["comparisons"][-1]["value"], 410)
        self.doc["posts"].append(dict(p, views=300))
        with self.assertRaises(GardenError):
            self.analyze()

    def test_zero_median_and_unknown_data_are_separate(self):
        for p in self.doc["posts"][:-1]:
            p["views"] = 0
        last = self.analyze()["comparisons"][-1]
        self.assertIsNone(last["multiple"])
        self.assertEqual(last["status"], "zero_median")
        self.doc["posts"][2]["views"] = None
        self.assertEqual(self.analyze()["comparisons"][-1]["n"], 4)

    def test_duplicates_hidden_resolved_and_replied(self):
        c = self.doc["comments"]
        c.extend([dict(c[0], opt_out=True),dict(c[1], resolved=True),
                  dict(c[2], id="4800", text="互关"),dict(c[2], id="4801", author="garden_demo")])
        c[2].update(replied=True,created_at="2026-12-05T08:00:00Z")
        data = self.analyze()
        self.assertEqual(data["excluded"], dict(duplicate=2, excluded=3, resolved=1))
        self.assertEqual(data["ideas"][0]["prior_7d"],1)
        self.assertEqual(data["ideas"][0]["resolution_unknown"],1)
        c.append(dict(c[0], text="another question?"))
        with self.assertRaises(GardenError):
            self.analyze()

    def test_inbox_reuses_merge_and_preserves_missing_coverage(self):
        result = self.analyze("--inbox", EX/"inbox.json")
        self.assertEqual(result["coverage"]["unexpanded"], 2)
        self.assertEqual(sum(q["id"]=="3011" for q in result["questions"]), 1)
        self.assertTrue(next(q["replied"] for q in result["questions"] if q["id"]=="3013"))
        self.assertTrue(next(q["review"] for q in result["questions"] if q["id"]=="3015"))
        self.assertTrue(self.analyze("--inbox", EX/"replies.json")["coverage"]["gaps"])

    def test_resolution_survives_snapshot_merge(self):
        snap = garden.load(EX/"replies.json")
        path = self.work/"snapshot.json"
        for value in (None, False, True, "true"):
            snap["items"][0]["resolved"] = value
            path.write_text(json.dumps(snap), encoding="utf8")
            if value == "true":
                with self.assertRaises(GardenError):
                    self.analyze("--inbox", path)
                continue
            report = self.analyze("--inbox", EX/"replies.json", "--inbox", path)
            resolved = [q["resolved"] for q in report["questions"] if q["id"] == "3011"]
            self.assertEqual(resolved, [] if value else [value])

    def test_legacy_watch_can_be_confirmed_without_backfill(self):
        old = garden.load(EX/"monitor.json")["watch"][0]
        post = dict(old, original=True, at="2026-05-13T07:01:00Z", views=635)
        self.doc["posts"].append(post)
        self.doc["posts"].append(dict(old, at="2026-05-13T07:00:00Z", views=601))
        report = self.analyze("--monitor", EX/"monitor.json")
        self.assertNotIn(old["id"], report["ignored_post_ids"])
        self.assertEqual(next(p["value"] for p in report["comparisons"] if p["id"] == old["id"]), 635)
        self.doc["posts"].append(dict(old, original=False))
        with self.assertRaisesRegex(GardenError, "原创标记冲突"):
            self.analyze("--monitor", EX/"monitor.json")

    def test_own_conversion_survives_small_sample(self):
        self.doc["topics"] = [dict(question="What worked?", post_ids=["2054079120798646303"],
                                    evidence="record",test="Repeat")]
        result = self.analyze("--monitor", EX/"monitor.json")
        self.assertEqual(len(result["own"]), 1)
        self.assertEqual(result["own"][0]["attributed_follows"], 3)
        self.assertIsNone(result["own"][0]["bookmarks_per_1k"])
        self.assertEqual(result["ideas"][0]["saved_or_followed"], ["2054079120798646303"])
        self.assertEqual(len(result["ignored_post_ids"]), 2)
        self.assertEqual(len(result["velocity"]), 2)

    def test_separate_accounts_demos_and_dates(self):
        for changes in (dict(demo=False), dict(account="wrong"), dict(as_of="2026-01-01T00:00:00Z")):
            self.doc = dict(garden.load(EX/"scout.json"), **changes)
            with self.assertRaises(GardenError):
                self.analyze("--inbox", EX/"inbox.json")

    def test_reject_unverified_source_future_or_bad_counts(self):
        for changes in (dict(original=False), dict(views=True), dict(at="2027-01-15T02:00:00Z"),
                        dict(author="garden_demo"), dict(views=-1)):
            self.doc = garden.load(EX/"scout.json")
            self.doc["posts"][-1].update(changes)
            with self.assertRaises(GardenError):
                self.analyze()

    def test_review_flag_cannot_become_a_post(self):
        self.doc["comments"][0]["context"] = "财报"
        result = self.analyze()
        self.assertTrue(result["ideas"][0]["review"])
        self.assertTrue({"gate", "check", "session", "authorized"}.isdisjoint(result))

    def test_cli_read_only_and_no_overwrite(self):
        home = self.work / "no-ledger"
        cmd = [sys.executable, "-B", str(ROOT/"scripts/garden.py"), "--home",str(home),"scout"]
        def cli(*args):
            return subprocess.run([*cmd,*map(str,args)],cwd=self.work, capture_output=True,encoding="utf-8")
        self.assertEqual(cli().returncode, 1)
        self.assertEqual(cli("--inbox", EX/"inbox.json").returncode, 0)
        self.assertEqual(cli("--monitor", EX/"monitor.json").returncode, 0)
        self.assertEqual(list(self.work.iterdir()), [])
        out = self.work / "result.json"
        self.assertEqual(cli(EX/"scout.json","--json",out).returncode, 0)
        blob = out.read_bytes()
        self.assertEqual(len(json.loads(blob)["ideas"]), 2)
        self.assertEqual(cli(EX/"scout.json","--json",out).returncode, 1)
        self.assertEqual(out.read_bytes(), blob)
        self.assertFalse(home.exists())
