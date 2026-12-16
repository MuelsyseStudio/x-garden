"""Exercise the actual offline handoff, including browser-only identities."""
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import garden
import journal
import state
from curate import GardenError

ME = "garden_demo"
OWNER = "demo/" + ME
URL = "https://x.com/garden_demo/status/6101"
AT = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.db = state.connect(folder.name)
        self.addCleanup(self.db.close)
        self.parser = garden.parser()
        self.cfg = garden.load(ROOT / "config.example.json")
        self.visits = garden.load(ROOT / "examples/visits.json")
        self.web = dict(self.visits, items=[dict(self.visits["items"][0])])
        del self.web["items"][0]["user_id"]
        clock = patch.object(state, "now", return_value=AT)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def cli(self, *args):
        return garden.run(self.db, self.parser.parse_args([str(x) for x in args]))

    def history(self, *args):
        return self.cli("history", ME, *args, "--demo")

    def prepare(self, data=None):
        r = state.begin(self.db, data or self.web, self.cfg, allow="comment")
        return self.cli("edit", r["session"], "1001", "--draft", "两个同名章节怎么处理？")

    def reserve(self, r, target="1001"):
        return self.cli("reserve", r["session"], target, "--confirm",
                        state.confirmation(r, state.find(r, target)))

    def test_receipt_survives_purge_and_restart_without_numeric_id(self):
        r = self.prepare()
        sid = r["session"]
        self.assertEqual(r["items"][0]["identity"], "handle")
        self.assertEqual(self.history(), [])
        self.reserve(r)
        with self.assertRaises(GardenError):
            self.cli("record", sid, "1001", "--url", "https://x.com/other/status/6101")
        self.assertEqual(self.history(), [])
        self.cli("record", sid, "1001", "--url", URL)
        with self.assertRaises(GardenError):
            self.cli("record", sid, "1001", "--url", URL)
        self.cli("purge", sid, "--yes")
        self.db.close()
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        entry, = self.history("@PAPER_owl")
        self.assertEqual(entry["receipt"], URL)
        self.assertEqual(entry["excerpt"], "两个同名章节怎么处理？")
        self.assertEqual(self.history("201"), [])
        self.assertEqual(self.cli("history", ME), [])
        self.assertEqual(self.cli("history", "another", "--demo"), [])
        self.assertEqual(state.begin(self.db, self.web, self.cfg)["items"], [])
        self.web["items"][0]["id"] = "1009"
        other = state.begin(self.db, self.web, self.cfg)
        self.assertIn("同名暂存", other["items"][0]["memory"])
        self.assertIn("两个同名章节", other["items"][0]["memory"])
        self.assertFalse(state.find(state.begin(self.db, dict(self.web, items=[
            dict(self.web["items"][0], user_id="201")]), self.cfg), "1009")["memory"])
        self.cli("forget", ME, "@Paper_owl", "--demo")
        self.assertFalse(self.history())
        self.assertFalse(state.get(self.db, other["session"])["items"][0]["memory"])
        self.assertEqual(self.cli("pace", ME, "--demo")["retry_after"], 70)
        self.assertEqual(self.cli("friends", ME, "--demo")[0]["outgoing"], 1)

    def test_failed_commit_leaves_reservation_and_no_memory(self):
        r = self.prepare()
        self.reserve(r)
        with patch.object(journal, "remember", side_effect=sqlite3.OperationalError("test")):
            with self.assertRaises(sqlite3.Error):
                self.cli("record", r["session"], "1001", "--url", URL)
        self.assertFalse(self.history())
        self.assertTrue(self.cli("pace", ME, "--demo")["pending"])
        self.cli("record", r["session"], "1001", "--not-sent", "模拟确认未提交")
        self.assertFalse(self.history())
        self.assertTrue(self.cli("pace", ME, "--demo")["ready"])

    def test_disabled_memory_is_sticky_across_join(self):
        r = self.cli("plan", ROOT / "examples/replies.json", "--no-memory")
        self.assertFalse(self.cli("friends", ME, "--demo"))
        r = self.cli("plan", ROOT / "examples/visits.json", "--join", r["session"], "--allow", "comment")
        r = self.cli("edit", r["session"], "1001", "--draft", "测试")
        self.reserve(r)
        self.cli("record", r["session"], "1001", "--url", URL)
        self.assertFalse(self.history())
        self.assertEqual(self.cli("friends", ME, "--demo")[0]["outgoing"], 1)

    def test_browser_follow_uses_canonical_key_and_does_not_repeat(self):
        snap = garden.load(ROOT / "examples/followers.json")
        snap["items"] = [dict(author="Some_Seed", text="纸质书", following=False, follower=True)]
        r = state.begin(self.db, snap, self.cfg, existing=True, allow="follow")
        self.reserve(r, "@SOME_seed")
        self.cli("record", r["session"], "@Some_seed", "--url", "https://x.com/some_seed")
        self.assertEqual(self.history()[0]["mode"], "followers")
        self.assertFalse(state.begin(self.db, snap, self.cfg, existing=True)["items"])
        self.assertEqual(self.cli("friends", ME, "--demo")[0]["author"], "some_seed")

    def test_no_fake_numeric_ids_or_handle_api(self):
        for value in ["", "123.4", 12, "@paper_owl", "0"]:
            with self.assertRaises(GardenError):
                self.prepare(dict(self.web, items=[dict(self.web["items"][0], user_id=value)]))
        bad = dict(self.web, items=[dict(self.web["items"][0], id=None)])
        with self.assertRaises(GardenError):
            self.prepare(bad)
        r = self.prepare(dict(self.web, demo=False))
        with patch.object(garden.x_action, "preflight") as pre, self.assertRaises(GardenError):
            self.cli("api", r["session"], "1001", "--network", "--confirm",
                     state.confirmation(r, r["items"][0]))
        pre.assert_not_called()

    def test_recall_promises_and_excerpt_redaction(self):
        self.cli("note", ME, "@Paper_owl", "paper_owl", "约好测导出", "--promise", "--demo")
        with self.assertRaises(GardenError):
            self.cli("note", ME, "@another", "paper_owl", "不应错配", "--demo")
        r = self.prepare()
        self.assertIn("约好", r["items"][0]["memory"])
        r = self.cli("edit", r["session"], "1001", "--draft",
                     "摘录 @someone foo@example.org 1234567890 https://example.com/a " + "甲" * 100)
        self.reserve(r)
        self.cli("record", r["session"], "1001", "--url", URL)
        text = self.history()[0]["excerpt"]
        self.assertLessEqual(len(text), 90)
        self.assertNotRegex(text, "example|123456|someone")
        self.assertEqual(self.cli("notes", ME, "--open", "--demo")["@paper_owl"]["pending"], 1)

    def test_handle_and_numeric_do_not_double_person_allowance(self):
        self.web["items"].append(dict(self.web["items"][0], id="1009", user_id="201"))
        r = self.prepare()
        self.assertEqual(r["used"]["profiles"], 1)
        self.reserve(r)
        self.cli("record", r["session"], "1001", "--url", URL, "--no-excerpt")
        self.assertFalse(self.history()[0]["excerpt"])
        self.clock.return_value += timedelta(seconds=71)
        r = self.cli("edit", r["session"], "1009", "--draft", "另一条")
        self.assertNotIn("check", state.find(state.preview(r), "1009"))
        with self.assertRaisesRegex(GardenError, "单人上限"):
            self.reserve(r, "1009")

    def test_verified_followup_counts_once_without_becoming_a_candidate(self):
        r = self.prepare()
        self.reserve(r)
        self.cli("record", r["session"], "1001", "--url", URL)
        reply = dict(id="8801", author="paper_owl", root_author="paper_owl", root_id="1001",
                     context="导出", parent_author=ME, parent_id="6101", parent_text="两个同名章节怎么处理？",
                     text="会为各自生成序号", created_at=AT.isoformat(), replied=False)
        for change in [dict(parent_id="6102"), dict(author="other"), dict(root_id="123"),
                       dict(needs_review=True), dict(opt_out=True), dict(parent_text="")]:
            state.begin(self.db, dict(self.web, mode="replies", items=[reply | change]), self.cfg)
        self.assertEqual(self.cli("friends", ME, "--demo")[0]["incoming"], 0)
        for _ in range(2):
            r = state.begin(self.db, dict(self.web, mode="replies", items=[reply]), self.cfg)
            self.assertFalse(r["items"])
        self.assertFalse(self.cli("inbox", ME, "--demo")["pending"])
        self.assertEqual(self.cli("friends", ME, "--demo")[0]["incoming"], 1)


if __name__ == "__main__":
    unittest.main()
