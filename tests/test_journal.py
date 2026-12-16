"""Cross-round behavior using fictional snapshots and real SQLite transactions."""
import json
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

ACCOUNT = "garden_demo"
OWNER = "demo/" + ACCOUNT
AT = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.home = Path(self.work.name)
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        self.cfg = garden.load(ROOT / "config.example.json")
        self.parser = garden.parser()
        self.replies = garden.load(ROOT / "examples" / "replies.json")
        self.visits = garden.load(ROOT / "examples" / "visits.json")
        clock = patch.object(state, "now", return_value=AT)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def cli(self, *args):
        return garden.run(self.db, self.parser.parse_args(list(map(str, args))))

    def plan(self, data=None, **kw):
        return state.begin(self.db, data or self.visits, self.cfg, **kw)

    def listed(self):
        return [i["id"] for i in self.plan()["items"]]

    def test_v1_upgrade_preserves_promises_even_after_reopen(self):
        old_home = self.home / "old"
        old_home.mkdir()
        db = sqlite3.connect(old_home / "garden.sqlite3")
        db.execute("CREATE TABLE notes(owner TEXT,uid TEXT,author TEXT,text TEXT,promise INTEGER,PRIMARY KEY(owner,uid))")
        db.execute("INSERT INTO notes VALUES(?,?,?,?,?)", (OWNER, "201", "paper_owl", "旧承诺", 1))
        db.commit()
        db.close()
        for _ in range(2):
            db = state.connect(old_home)
            try:
                notes = state.notes_for(db, OWNER)["201"]
                self.assertEqual(notes["pending"], 1)
                self.assertEqual(notes["entries"][0]["text"], "旧承诺")
                self.assertIsNone(notes["entries"][0]["created"])
            finally:
                db.close()

    def test_resolve_one_of_two_and_forget(self):
        def add(text, *flag):
            return self.cli("note", ACCOUNT, "202", "dawn_pixel", text, *flag, "--demo")["note_id"]
        first, second = add("承诺甲", "--promise"), add("承诺乙", "--promise")
        third = add("后来讨论的主题")
        r = self.plan()
        self.assertEqual(r["items"][0]["id"], "1002")
        self.assertIn("承诺甲", r["items"][0]["memory"])
        for args in [(ACCOUNT, first), ("another", first, "--demo"), (ACCOUNT, third, "--demo")]:
            with self.assertRaises(GardenError):
                self.cli("resolve", *args)
        self.cli("resolve", ACCOUNT, second, "--demo")
        left = self.cli("notes", ACCOUNT, "--open", "--demo")["202"]
        self.assertEqual([i["note_id"] for i in left["entries"]], [first])
        with self.assertRaises(GardenError):
            state.edit(self.db, r["session"], [], r)
        self.cli("resolve", ACCOUNT, first, "--demo")
        self.assertEqual(self.cli("notes", ACCOUNT, "--open", "--demo"), {})
        self.assertEqual(len(self.cli("notes", ACCOUNT, "--demo")["202"]["entries"]), 3)
        self.assertNotEqual(self.listed()[0], "1002")
        add("新承诺", "--promise")
        reason = state.find(state.get(self.db, r["session"]), "1002")["reason"]
        self.assertIn("曾答应", reason)
        self.assertNotIn("承诺已兑现", reason)
        self.cli("forget", ACCOUNT, "202", "--demo")
        self.assertEqual(self.cli("notes", ACCOUNT, "--demo"), {})
        self.assertNotIn("承诺乙", json.dumps(state.get(self.db, r["session"]), ensure_ascii=False))

    def test_three_skip_choices_and_cross_round_blocking(self):
        old = self.plan(allow="comment")
        old = state.edit(self.db, old["session"], [dict(id="1001", draft="试试同名文件")])
        key = state.confirmation(old, state.find(old, "1001"))
        r = self.plan()
        edits = [dict(id="1001", skip=True, dismiss=True), dict(id="1002", skip=True, snooze_days=7),
                 dict(id="1003", skip=True)]
        page = self.home / "changes.json"
        page.write_text(json.dumps(dict(session=r["session"], account=ACCOUNT,
                                        version=r["version"], edits=edits)), encoding="utf8")
        self.cli("import-edits", r["session"], page)
        with self.assertRaises(GardenError):
            state.reserve(self.db, old["session"], "1001", key)
        self.assertEqual(len(self.cli("hidden", ACCOUNT, "--demo")), 2)
        self.assertEqual(self.cli("hidden", ACCOUNT), [])
        self.visits["items"].append(dict(self.visits["items"][0], id="2999"))
        self.assertEqual(set(self.listed()) & {"1001","1002","1003","2999"}, {"1003","2999"})
        self.clock.return_value = AT + timedelta(days=7)
        self.assertIn("1002", self.listed())
        self.assertNotIn("1001", self.listed())
        with self.assertRaises(GardenError):
            self.cli("restore", ACCOUNT, "follow", "1001", "--demo")
        self.cli("restore", ACCOUNT, "comment", "1001", "--demo")
        self.assertIn("1001", self.listed())

    def test_snoozed_follower_can_return_once_on_existing_baseline(self):
        snap = garden.load(ROOT / "examples" / "followers.json")
        r = self.plan(snap, existing=True)
        self.cli("edit", r["session"], "212", "--snooze", 1)
        self.assertEqual(self.plan(snap)["items"], [])
        self.clock.return_value = AT + timedelta(days=1)
        self.assertEqual([i["id"] for i in self.plan(snap)["items"]], ["212"])
        self.assertEqual(self.plan(snap)["items"], [])
        self.cli("edit", self.plan(snap, existing=True)["session"], "212", "--dismiss")
        self.assertNotIn("212", [i["id"] for i in self.plan(snap, existing=True)["items"]])
        self.cli("restore", ACCOUNT, "follow", "212", "--demo")
        self.assertEqual(self.cli("hidden", ACCOUNT, "--demo"), [])
        self.assertEqual([i["id"] for i in self.plan(snap)["items"]], ["212"])

    def test_combined_round_does_not_lose_excess_new_followers(self):
        snap = garden.load(ROOT / "examples" / "followers.json")
        self.plan(snap)
        snap["items"].extend([dict(snap["items"][1], id=str(i), user_id=str(i), author=f"user{i}")
                              for i in (501, 502, 503)])
        snap["as_of"] = "2026-12-16T00:00:00Z"
        path = self.home / "new.json"
        path.write_text(json.dumps(snap), encoding="utf8")
        r = self.cli("plan", ROOT / "examples" / "visits.json", path, "--top", 1)
        self.assertEqual(r["sources"][-1]["selected"], 0)
        self.assertTrue(r["warnings"])
        self.assertEqual(self.cli("hidden", ACCOUNT, "--demo"), [])
        r = self.cli("plan", path, "--profiles", 1)
        self.assertEqual([i["id"] for i in r["items"]], ["501"])
        snap["items"][-1]["following"] = True
        self.assertEqual([i["id"] for i in self.plan(snap)["items"]], ["502"])
        self.assertEqual(self.plan(snap)["items"], [])

    def test_zero_person_limit_shows_no_action_code(self):
        self.cfg["limits"]["per_person"] = 0
        r = self.plan(allow="comment")
        r = self.cli("edit", r["session"], "1001", "--draft", "测试")
        self.assertNotIn("check", state.preview(r)["items"][0])

    def test_use_local_promise_before_spending_last_profile(self):
        self.cli("note", ACCOUNT, "205", "coast_echo", "约好看胶片", "--promise", "--demo")
        self.cfg["limits"]["profiles"] = 1
        self.assertEqual(self.listed(), ["1005"])
        self.visits["items"][4]["following"] = False
        self.assertEqual(self.listed(), ["1001"])

    def test_changed_account_id_cannot_join(self):
        r = self.plan(dict(self.visits, account_id="4001"))
        with self.assertRaises(GardenError):
            self.plan(dict(self.replies, account_id="4002"), join=r["session"])
        self.assertEqual(state.get(self.db, r["session"]), r)

    def test_invalid_skip_rolls_back_first_edit(self):
        r = self.plan()
        for bad in [dict(skip=True, snooze_days=d) for d in [0, True, 366, 1.1, "7"]] + [
                dict(skip=True, dismiss=True, snooze_days=1), dict(dismiss=True), dict(skip=True, allow=True)]:
            with self.assertRaises(GardenError):
                state.edit(self.db, r["session"], [dict(id="1002", skip=True, dismiss=True),
                                                   dict(id="1001", **bad)], r)
            self.assertFalse(journal.hidden(self.db, OWNER))
            self.assertEqual(state.get(self.db, r["session"]), r)

    def test_multifile_one_budget_one_page_and_atomic_failure(self):
        first = ROOT / "examples" / "replies.json"
        second = ROOT / "examples" / "visits.json"
        out = self.home / "一次审阅.html"
        r = self.cli("plan", first, second, "--top", 5, "--drafts", 2, "--profiles", 4, "--page", out)
        self.assertTrue(Path(r["page"]).is_file())
        self.assertEqual(r["enabled"], [])
        self.assertEqual(r["mode"], "mixed")
        self.assertEqual(r["draft_limit"], 2)
        self.assertLessEqual(len(r["items"]), 5)
        self.assertEqual(r["used"]["profiles"], 4)
        with self.assertRaises(FileExistsError):
            self.cli("plan", first, second, "--page", out)
        with self.assertRaises(GardenError):
            self.cli("plan", first, second, "--allow", "comment")
        bad = self.home / "wrong-account.json"
        bad.write_text(json.dumps(dict(self.visits, account="other")), encoding="utf8")
        with self.assertRaises(GardenError):
            self.cli("plan", ROOT / "examples" / "followers.json", bad)
        self.assertEqual(len(self.cli("list")), 1)
        self.assertFalse(self.db.execute("SELECT 1 FROM baselines").fetchone())

    def test_thread_context_risk_is_not_lost(self):
        row = self.replies["items"][-1]
        row["replied"] = False
        r = self.plan(self.replies)
        item = state.find(r, "3015")
        self.assertEqual(item["parent_text"], row["parent_text"])
        self.assertEqual(item["parent_id"], "3011")
        self.assertEqual(item["status"], "ready")
        self.assertNotIn("relationship", item)  # a response to another reader
        for variation in [dict(parent_text="股价与回测"), dict(parent_text=""), dict(parent_author=None),
                          dict(parent_id=None), dict(context="")]:
            snap = dict(self.replies, items=[dict(row, **variation)])
            r = self.plan(snap)
            self.assertEqual(r["items"][0]["status"], "review")

    def test_count_only_direct_incoming_and_confirmed_outgoing_once(self):
        r = self.plan(self.replies, allow="comment")
        self.plan(self.replies)
        r = self.cli("edit", r["session"], "3011", "--draft", "这里可以先给路径加引号")
        self.cli("reserve", r["session"], "3011", "--confirm", state.preview(r)["items"][0]["check"])
        self.assertEqual(self.cli("friends", ACCOUNT, "--demo"), [
            dict(user_id="203", author="code_bun", incoming=1, outgoing=0, days=1, pending=0)])
        self.cli("record", r["session"], "3011", "--url", "https://x.com/garden_demo/status/3222")
        self.cli("purge", r["session"], "--yes")
        rel = state.find(self.plan(), "1003")["relationship"]
        self.assertEqual((rel["incoming"], rel["outgoing"], rel["days"]), (1, 1, 0))
        self.assertTrue(rel["both_recent"])
        self.assertEqual(self.cli("friends", ACCOUNT), [])
        self.cli("forget", ACCOUNT, "203", "--demo")
        self.assertEqual(self.cli("friends", ACCOUNT, "--demo")[0]["incoming"], 0)
        self.assertEqual(self.cli("friends", ACCOUNT, "--demo")[0]["outgoing"], 1)

    def test_time_decay_cadence_and_unavailable_dates(self):
        def stats(*days):
            return journal.summarize([(AT - timedelta(days=d), "in") for d in days], AT, 7)
        self.assertEqual(stats(4, 14, 24)["cadence_days"], 7)
        self.assertEqual(stats(4, 14, 24, 55)["cadence_days"], 10)
        self.assertEqual(stats(0)["bonus"], 2 * stats(30)["bonus"])
        self.assertEqual(stats(92)["bonus"], 0)
        first = self.replies["items"][0]
        del first["created_at"]
        self.plan(self.replies)
        self.assertIsNone(state.find(self.plan(), "1003")["relationship"]["days"])

    def test_friend_diversity_and_exploration(self):
        self.visits["items"].insert(1, dict(self.visits["items"][0], id="1999"))
        for i in [0, 2, 3]:
            person = self.visits["items"][i]
            person["text"] = "开源工具有反馈吗？"
            self.db.execute("INSERT INTO incoming VALUES(?,?,?,?,?)",
                            (OWNER, person["id"], person["user_id"], person["author"], AT.isoformat()))
        r = self.plan(top=3)
        self.assertEqual(len({i["user_id"] for i in r["items"]}), 3)
        self.assertEqual(r["items"][-1]["id"], "1004")
        self.assertNotIn("relationship", r["items"][-1])

    def test_moderation_before_priority(self):
        base = self.replies["items"][0]
        self.replies["items"] = [dict(base, id=str(5000 + k), text=t) for k, t in enumerate([
            "今天我也写了不少代码", "能否分享？", "勘误，第二步有笔误", "开发版启动后闪退", "谢谢！", "进群"
        ])]
        r = self.plan(self.replies)
        self.assertEqual([i["category"] for i in r["items"]], ["使用反馈", "纠错", "提问", "交流"])


if __name__ == "__main__":
    unittest.main()
