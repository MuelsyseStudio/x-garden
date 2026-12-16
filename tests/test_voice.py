"""Exercise voice through the real parser and a private offline database."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import garden
import state
from curate import GardenError


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = state.connect(self.temp.name)
        self.addCleanup(self.db.close)
        self.parser = garden.parser()

    def cli(self, *args):
        return garden.run(self.db, self.parser.parse_args(args))

    def voice(self, op, *args, account="garden_demo", demo=True):
        flags = ["--demo"] if demo else []
        return self.cli("voice", op, account, *args, *flags)

    def plan(self, mode="visits"):
        return self.cli("plan", str(ROOT / "examples" / (mode + ".json")))

    def test_recent_requires_confirmation_and_respects_account_and_excerpt(self):
        sid = self.cli("plan", str(ROOT / "examples/visits.json"), "--allow", "comment")["session"]
        r = self.cli("edit", sid, "1001", "--draft", "可以试试 @paper_owl 的 https://example.org/notes")
        self.assertEqual(self.voice("recent"), [])
        self.cli("reserve", sid, "1001", "--confirm", state.find(state.preview(r), "1001")["check"])
        self.assertEqual(self.voice("recent"), [])
        self.cli("record", sid, "1001", "--url", "https://x.com/garden_demo/status/505")
        changes = self.db.total_changes
        self.assertEqual(self.voice("recent"), [{"mode": "visits", "excerpt": "可以试试 … 的 …"}])
        self.assertEqual(self.voice("recent", demo=False), [])
        self.assertEqual(self.voice("recent", account="another_garden"), [])
        self.assertEqual(self.voice("list"), [])
        self.assertEqual(self.db.total_changes, changes)

    def test_recent_does_not_recover_withheld_text(self):
        sid = self.cli("plan", str(ROOT / "examples/replies.json"), "--allow", "comment")["session"]
        r = self.cli("edit", sid, "3011", "--draft", "这条不要存摘录。")
        self.cli("reserve", sid, "3011", "--confirm", state.find(state.preview(r), "3011")["check"])
        self.cli("record", sid, "3011", "--url", "https://x.com/garden_demo/status/507", "--no-excerpt")
        self.assertEqual(self.voice("recent"), [])
        self.assertTrue(state.find(state.get(self.db, sid), "3011")["draft"])

    def test_recent_limits_after_filter_and_orders_by_confirmation(self):
        owner = "demo/garden_demo"
        for i in (5, 2, 3, 6, 1, 4, 7, 8, 9):
            kind = "follow" if i == 7 else "comment"
            ts = f"2026-01-01T00:00:0{i}+00:00"
            key = (owner, kind, str(i), "201")
            action = "reserved" if i == 8 else "done"
            mode = "visits" if i % 2 else "replies"
            self.db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?,?,?,?)",
                            (*key, "test", action, ts, f"https://x.com/garden_demo/status/{i}", ""))
            self.db.execute("INSERT INTO episodes VALUES(?,?,?,?,?,?,?,?)",
                            (*key, "paper_owl", mode, ts, str(i) if i != 9 else ""))
        recent = self.voice("recent")
        self.assertEqual([x["excerpt"] for x in recent], list("65432"))
        self.assertEqual({x["mode"] for x in recent}, {"visits", "replies"})

    def test_requires_named_current_edit_and_preserves_draft(self):
        sid = self.plan()["session"]
        r = self.cli("edit", sid, "1001", "--draft", "上一稿")
        old = str(r["version"])
        r = self.cli("edit", sid, "1001", "--draft", "试试让两本书各有一篇《序》？")
        self.assertEqual(self.voice("list"), [])
        version = str(r["version"])
        for ver, owner, demo in [(old, "garden_demo", True), (version, "garden_demo", False),
                                 (version, "other", True)]:
            with self.assertRaises(GardenError):
                self.voice("adopt", sid, "1001", "--version", ver, account=owner, demo=demo)
        self.assertEqual(self.voice("list"), [])
        self.voice("adopt", sid, "1001", "--version", version, "--topics", "导出")
        samples = self.voice("find", "visits", "--topics", "导出")
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]["text"], state.find(r, "1001")["draft"])
        self.assertEqual(samples[0]["source"], "draft")
        self.assertNotIn("paper_owl", str(samples))
        self.assertNotIn(state.find(r, "1001")["text"], str(samples))
        self.assertEqual(state.get(self.db, sid), r)

    def test_no_sample_from_empty_skipped_review_or_follow(self):
        sid = self.plan()["session"]
        self.cli("edit", sid, "1001", "--draft", "未采纳")
        self.cli("edit", sid, "1001", "--skip")
        self.cli("edit", sid, "1002", "--draft", "待核")
        r = self.cli("edit", sid, "1002", "--review")
        for target in ("1001", "1002", "1003"):
            with self.assertRaises(GardenError):
                self.voice("adopt", sid, target, "--version", str(r["version"]))
        r = self.cli("plan", str(ROOT / "examples" / "followers.json"), "--include-existing")
        with self.assertRaises(GardenError):
            self.voice("adopt", r["session"], "212", "--version", str(r["version"]))
        self.assertEqual(self.voice("list"), [])

    def test_recording_is_not_learning_and_mixed_round_uses_item_scene(self):
        sid = self.plan("replies")["session"]
        self.cli("plan", str(ROOT / "examples" / "visits.json"), "--join", sid, "--allow", "comment")
        r = self.cli("edit", sid, "1001", "--draft", "要不要再试一个带两个空格的文件名？")
        check = state.find(state.preview(r), "1001")["check"]
        self.cli("reserve", sid, "1001", "--confirm", check)
        r = self.cli("record", sid, "1001", "--url", "https://x.com/garden_demo/status/405")
        self.assertEqual(self.voice("list"), [])
        self.voice("adopt", sid, "1001", "--version", str(r["version"]))
        self.cli("purge", sid, "--yes")
        self.assertEqual(self.voice("find", "replies"), [])
        self.assertEqual(self.voice("find", "visits")[0]["source"], "recorded")

    def test_scene_and_topics_ranked_with_cap(self):
        self.voice("add", "visits", "--text", "第一条", "--topics", "开源,AI，ai")
        self.voice("add", "visits", "--text", "第二条", "--topics", "开源")
        self.voice("add", "visits", "--text", "第三条", "--topics", "AI")
        self.voice("add", "visits", "--text", "AI助手")
        self.voice("add", "visits", "--text", "这是开源工具")
        self.voice("add", "visits", "--text", "paid plan")
        self.voice("add", "replies", "--text", "另一个场景", "--topics", "开源,AI")
        ranked = self.voice("find", "visits", "--topics", "开源，ａｉ")
        self.assertEqual([x["text"] for x in ranked], ["第一条", "第三条", "第二条"])
        self.assertEqual(ranked[0]["topics"], ["开源", "AI"])
        self.assertEqual(self.voice("find", "visits", "--topics", "没有匹配"), [])
        self.assertEqual(self.voice("find", "visits", "--topics", "工具")[0]["text"], "这是开源工具")
        ai = self.voice("find", "visits", "--topics", "ai")
        self.assertEqual([x["text"] for x in ai], ["第三条", "第一条", "AI助手"])
        self.assertEqual(len(self.voice("find", "visits")), 3)
        self.assertEqual(len(self.voice("list")), 7)

    def test_utf8_file_dedup_and_scoped_deletion(self):
        path = Path(self.temp.name) / "示例.txt"
        path.write_text("第一行\n第二行！", encoding="utf-8-sig")
        key = self.voice("add", "replies", "--file", str(path))["saved"]
        again = self.voice("add", "replies", "--text", " 第一行\n第二行！ ")
        self.assertEqual(again, {"saved": key, "created": False})
        for identity in ({"demo": False}, {"account": "someone"}):
            self.assertEqual(self.voice("list", **identity), [])
            with self.assertRaises(GardenError):
                self.voice("forget", key, **identity)
        self.assertEqual(len(self.voice("list", account="@Garden_Demo")), 1)
        self.voice("forget", key)
        self.assertEqual(self.voice("list"), [])

    def test_reject_invalid_input(self):
        for args in (["--text", " "], ["--text", "x" * 25001], ["--text", "xx", "--topics", "，,"]):
            with self.assertRaises(GardenError):
                self.voice("add", "visits", *args)
        self.assertEqual(self.voice("list"), [])


if __name__ == "__main__":
    unittest.main()
