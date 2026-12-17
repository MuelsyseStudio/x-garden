"""Follow a commenter only after our own reply. All data and clocks are local fixtures."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import garden
import pace
import state
from curate import GardenError

START = datetime(2026, 12, 15, 1, tzinfo=timezone.utc)
RECEIPT = "https://x.com/Garden_Demo/status/6101"
PROFILE = "https://x.com/code_bun"


class CommentersTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        clock = patch.object(state, "now", return_value=START)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.db = state.connect(self.folder)
        self.addCleanup(self.db.close)
        self.parser = garden.parser()
        self.cfg = garden.load(ROOT / "config.example.json")
        self.cfg["limits"]["per_person"] = 2
        self.comment = dict(id="3011", user_id="203", author="code_bun", root_author="garden_demo",
                            root_id="3010", parent_id="3010", replied=False, text="目录有空格怎么办？",
                            context="整理工具使用说明")

    def run_cli(self, *args):
        return garden.run(self.db, self.parser.parse_args([str(a) for a in args]))

    def inbox(self, **changes):
        return dict(mode="replies", account="garden_demo", demo=True, as_of=state.now().isoformat(),
                    items=[dict(self.comment, **changes)])

    def profile(self, **changes):
        row = dict(id="203", user_id="203", author="code_bun", comment_id="3011",
                   profile_checked=True, following=False, follower=True, text="分享工具用法",
                   context="他实测了几个会报错的路径，值得继续交流。")
        row.update(changes)
        return dict(mode="commenters", account="garden_demo", demo=True,
                    as_of=state.now().isoformat(), items=[row])

    def reply(self, until="done", **changes):
        r = state.begin(self.db, self.inbox(**changes), self.cfg, allow="comment")
        self.sid = sid = r["session"]
        r = state.edit(self.db, sid, [dict(id="3011", draft="可以用引号把路径包起来。")])
        if until == "draft":
            return r
        self.reserve(r, "3011")
        if until == "pending":
            return state.get(self.db, sid)
        args = ("--url", RECEIPT) if until == "done" else ("--not-sent", "核对后没有发送")
        result = self.run_cli("record", sid, "3011", *args)
        self.clock.return_value += timedelta(seconds=1)
        return result

    def request(self, snap=None, *, allow="follow", **changes):
        return state.begin(self.db, snap or self.profile(**changes), self.cfg,
                           allow=allow, join=self.sid)

    def reserve(self, r, key):
        code = state.confirmation(r, state.find(r, key))
        return state.reserve(self.db, r["session"], key, code)

    def test_reciprocal_follow_shares_pace_and_links_both_receipts(self):
        receipt = self.reply()
        self.assertEqual(receipt["commenter_review"]["comment_id"], "3011")
        self.assertEqual(receipt["enabled"], ["comment"])
        self.assertEqual(len(receipt["items"]), 1)
        path = self.folder / "profile.json"
        path.write_text(json.dumps(self.profile()), encoding="utf8")
        r = self.run_cli("plan", path, "--join", self.sid, "--allow", "follow")
        item = state.find(r, "203")
        self.assertEqual((item["category"], item["kind"]), ("回关留言者", "follow"))
        self.assertEqual((item["reply_url"], item["comment_url"]), (RECEIPT, PROFILE+"/status/3011"))
        self.assertEqual(r["used"], dict(comments=1, follows=0, profiles=1))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM baselines").fetchone()[0], 0)
        self.clock.return_value = START + timedelta(seconds=69)
        with self.assertRaisesRegex(GardenError, "1 秒"):
            self.reserve(r, "203")
        self.clock.return_value += timedelta(seconds=1)
        key = state.confirmation(r, item)
        slot = self.run_cli("focus", self.sid, "203")
        self.assertEqual(slot["job"]["kind"], "follow")
        self.run_cli("reserve", self.sid, "203", "--confirm", key, "--focus", slot["focus"])
        with self.assertRaises(GardenError):
            self.run_cli("record", self.sid, "203", "--url", "https://x.com/other")
        done = self.run_cli("record", self.sid, "203", "--url", PROFILE)
        self.assertEqual(done["used"]["follows"], 1)
        self.assertNotIn("commenter_review", done)
        self.run_cli("focus", self.sid, "203", "--release", slot["focus"])
        self.assertEqual(pace.status(self.db, state.scope(r), state.now())["retry_after"], 70)
        self.assertEqual([i["mode"] for i in self.run_cli("history", "garden_demo", "203", "--demo")],
                         ["commenters", "replies"])
        self.assertEqual(self.request()["sources"][-1]["selected"], 0)

    def test_non_follower_by_handle_without_a_follower_import(self):
        self.reply(user_id=None)
        r = self.request(user_id=None, id=None, follower=False)
        self.assertEqual(state.find(r, "@code_bun")["category"], "关注留言者")
        self.clock.return_value += timedelta(seconds=70)
        self.reserve(r, "@code_bun")
        state.settle(self.db, self.sid, "@code_bun", PROFILE)

    def test_unknown_follower_does_not_claim_mutual_follow(self):
        self.reply()
        r = self.request(follower=None)
        self.assertEqual(state.find(r, "203")["category"], "关注留言者")

    def test_no_receipt_no_follow(self):
        self.reply("draft")
        with self.assertRaises(GardenError):
            self.request(reply_url=RECEIPT)
        self.reserve(state.get(self.db, self.sid), "3011")
        with self.assertRaises(GardenError):
            self.request()
        skipped = self.run_cli("record", self.sid, "3011", "--not-sent", "未发送")
        self.assertNotIn("commenter_review", skipped)
        with self.assertRaises(GardenError):
            self.request()

    def test_single_profile_same_round_and_author_only(self):
        with self.assertRaises(GardenError):
            state.begin(self.db, self.profile(), self.cfg, allow="follow")
        self.reply()
        two = self.profile()
        two["items"] *= 2
        for invalid in (two, self.profile(comment_id="6101"), self.profile(author="other"),
                        self.profile(user_id="204", id="204"), self.profile(user_id=None,id=None),
                        dict(self.profile(), demo=False), dict(self.profile(), account="another"),
                        dict(self.profile(), as_of=(START-timedelta(seconds=1)).isoformat()),
                        dict(self.profile(), as_of=(START+timedelta(seconds=2)).isoformat())):
            with self.assertRaises(GardenError):
                self.request(invalid)
        with self.assertRaises(GardenError):
            self.request(allow="comment")
        with self.assertRaises(GardenError):
            self.request(allow="like")
        self.assertEqual(len(state.get(self.db,self.sid)["items"]), 1)

    def test_existing_follow_and_unverified_profiles(self):
        self.reply()
        for change in (dict(following=True), dict(following=None), dict(profile_checked=False),
                       dict(context=""), dict(text=""), dict(opt_out=True), dict(text="互关")):
            with self.subTest(change=change):
                self.assertEqual(self.request(**change)["sources"][-1]["selected"], 0)
        self.assertEqual(self.request(needs_review=True)["items"][-1]["status"], "review")

    def test_already_following_at_reply(self):
        r = self.reply(following=True)
        self.assertNotIn("commenter_review", r)
        with self.assertRaises(GardenError):
            self.request()

    def test_follow_not_authorized_by_comment(self):
        self.reply()
        r = self.request(allow=None)
        self.clock.return_value += timedelta(seconds=70)
        with self.assertRaisesRegex(GardenError, "授权"):
            self.reserve(r, "203")

    def test_person_cap_does_not_change(self):
        self.cfg["limits"]["per_person"] = 1
        self.assertNotIn("commenter_review", self.reply())
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        with self.assertRaisesRegex(GardenError, "单人上限"):
            self.reserve(r, "203")

    def test_confirmed_reply_then_profile_with_live_checks_offline(self):
        # Exercise the real-account checks with a fictional account in the temporary ledger.
        r = state.begin(self.db, dict(self.inbox(), demo=False), self.cfg, allow="comment")
        sid = r["session"]
        r = state.edit(self.db, sid, [dict(id="3011", draft="我再检查一下这条路径。")])
        def handoff(r, key, url, timestamp):
            focus = self.run_cli("focus", sid, key)
            gate = state.reserve(self.db, sid, key, state.confirmation(r, state.find(r,key)),
                focus_key=focus["focus"], latest=dict(account="garden_demo", checked_at=state.now().isoformat(),
                    items=[dict(url=url, at=timestamp.isoformat())]))["gate"]
            self.assertEqual(gate["url"], focus["job"]["url"])
            return focus["focus"]
        token = handoff(r, "3011", "https://x.com/garden_demo/status/3010", START-timedelta(minutes=5))
        confirmed = self.run_cli("record", sid, "3011", "--url", RECEIPT)
        self.assertEqual(confirmed["navigation"]["status"], "done")
        self.run_cli("focus", sid, "3011", "--release", token)
        self.clock.return_value += timedelta(seconds=10)
        r = state.begin(self.db, dict(self.profile(),demo=False), self.cfg, allow="follow", join=sid)
        self.assertNotIn("check", state.find(state.preview(state.with_status(self.db,r)), "203"))
        self.clock.return_value += timedelta(seconds=60)
        token = handoff(r, "203", RECEIPT, START)
        final = self.run_cli("record", sid, "203", "--url", PROFILE)
        self.assertEqual(final["navigation"]["kind"], "follow")
        self.assertTrue(self.run_cli("focus", sid, "203", "--release", token)["released"])
        self.assertNotIn("focus", pace.status(self.db, state.scope(r), state.now()))

    def test_opt_out_even_after_marked_answered(self):
        self.reply()
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        state.begin(self.db, self.inbox(opt_out=True, replied=True), self.cfg)
        with self.assertRaises(GardenError):
            self.reserve(r, "203")

    def test_zero_follow_cap_omits_review_prompt_and_denies_action(self):
        self.cfg["limits"]["follows"] = 0
        self.assertNotIn("commenter_review", self.reply())
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        with self.assertRaisesRegex(GardenError,"额度"):
            self.reserve(r, "203")

    def test_later_following_blocks_before_handoff(self):
        self.reply()
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        state.begin(self.db, self.inbox(user_id=None, following=True, replied=True), self.cfg)
        with self.assertRaises(GardenError):
            self.reserve(r, "203")

    def test_updated_relationship_in_separate_follower_visit(self):
        self.reply()
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        snap = dict(self.profile(), mode="followers", items=[dict(author="code_bun", follower=True,
                    following=True, text="已关注")])
        state.begin(self.db, snap, self.cfg)
        with self.assertRaises(GardenError):
            self.reserve(r, "203")

    def test_website_only_and_no_stale_profile(self):
        self.reply()
        r = self.request()
        self.clock.return_value += timedelta(seconds=70)
        with self.assertRaisesRegex(GardenError, "网页核对"):
            state.reserve(self.db, self.sid, "203", state.confirmation(r, state.find(r,"203")), browser=False)
        self.request(following=True)
        with self.assertRaises(GardenError):
            self.reserve(state.get(self.db, self.sid), "203")

    def test_reply_receipt_for_visit_is_not_a_comment_on_own_post(self):
        snap = dict(self.inbox(), mode="visits", items=[dict(self.comment, following=True)])
        r = state.begin(self.db, snap, self.cfg, allow="comment")
        self.sid = r["session"]
        self.reserve(state.edit(self.db, self.sid, [dict(id="3011",draft="感谢分享！")]), "3011")
        state.settle(self.db, self.sid, "3011", RECEIPT)
        with self.assertRaises(GardenError):
            self.request()
