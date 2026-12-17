"""Account-specific follow-back preference. Test only in a temporary ledger."""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import garden
import state
from curate import GardenError

USER = "garden_demo"
NOW = datetime(2026,12,16,1,tzinfo=timezone.utc)


class MutualTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        timer = patch.object(state, "now", return_value=NOW)
        self.clock = timer.start()
        self.addCleanup(timer.stop)
        self.cfg = garden.load(ROOT / "config.example.json")
        self.cfg["limits"]["per_person"] = 2
        self.parser = garden.parser()

    def cli(self, *args):
        return garden.run(self.db, self.parser.parse_args(list(args)))

    def toggle(self, enabled=True):
        result = self.cli("mutual", "@Garden_Demo", "--demo", "--on" if enabled else "--off")
        self.assertIs(result["mutual_followback"], enabled)

    def snap(self, mode="followers", **changes):
        row = dict(id="203",user_id="203",author="seed",text="互粉",follower=True,following=False)
        if mode=="replies":
            row.update(id="401",root_id="400",root_author=USER,parent_id="400",replied=False,context="工具试用")
        if mode=="commenters":
            row.update(comment_id="401",profile_checked=True,context="主页确认已关注我")
        row.update(changes)
        return dict(account=USER,mode=mode,demo=True,items=[row],as_of=state.now().isoformat())

    def followers(self, **changes):
        return state.begin(self.db,self.snap(**changes),self.cfg,allow="follow",existing=True)

    def reserve(self, r, key):
        return state.reserve(self.db,r["session"],key,state.confirmation(r,state.find(r,key)))

    def test_default_off_persistence_case_and_namespace(self):
        self.assertFalse(self.cli("mutual", USER, "--demo")["mutual_followback"])
        self.assertFalse(self.followers()["items"])
        self.toggle()
        db = state.connect(self.home)
        self.addCleanup(db.close)
        self.assertTrue(state.mutual(db,USER,True)["mutual_followback"])
        self.assertFalse(state.mutual(db,USER,False)["mutual_followback"])
        self.assertFalse(state.mutual(db,"another",True)["mutual_followback"])
        self.assertEqual(self.cli("pace",USER,"--demo")["interval_seconds"],70)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM actions").fetchone()[0],0)

    def test_followers_still_respect_baseline_and_authorization(self):
        self.toggle()
        self.assertFalse(state.begin(self.db,self.snap(),self.cfg,allow="follow")["items"])
        review = state.begin(self.db,self.snap(),self.cfg,existing=True)
        self.assertEqual(state.find(review,"203")["category"],"互粉号回关")
        with self.assertRaisesRegex(GardenError,"授权"):
            self.reserve(review,"203")
        r = self.followers()
        self.toggle()  # idempotent
        self.reserve(r,"203")
        self.toggle(False)
        state.settle(self.db,r["session"],"203","https://x.com/seed")
        self.assertEqual(self.cli("history",USER,"--demo")[0]["receipt"],"https://x.com/seed")
        self.toggle()
        self.assertFalse(self.followers()["items"])

    def test_disable_and_reenable_invalidates_old_candidates(self):
        self.toggle()
        r = self.followers(text="有粉必回，互相关注")
        same = state.connect(self.home)
        self.addCleanup(same.close)
        state.mutual(same,USER,True,False)
        view = state.preview(state.with_status(self.db,r))
        self.assertEqual(view["items"][0]["status"],"review")
        self.assertNotIn("check",view["items"][0])
        with self.assertRaisesRegex(GardenError,"互粉"):
            state.focus(self.db,r["session"],"203")
        self.toggle()
        with self.assertRaisesRegex(GardenError,"互粉"):
            self.reserve(r,"203")

    def test_only_real_inbound_relationships_and_no_ad_exception(self):
        self.toggle()
        for changes in (dict(follower=False), dict(follower=None), dict(following=None), dict(following=True),
                        dict(text="互关，进群带单"),dict(context="加微"),dict(opt_out=True),dict(author=USER)):
            with self.subTest(changes=changes):
                self.assertFalse(self.followers(**changes)["items"])
        self.assertEqual(self.followers(needs_review=True)["items"][0]["status"],"review")

    def test_off_preserves_ordinary_people_and_explicit_classification(self):
        self.assertFalse(self.followers(text="每天记录生活",mutual_only=True)["items"])
        self.assertTrue(self.followers(text="每天种菜")["items"])
        self.assertFalse(self.followers(text="互粉号，欢迎交流")["items"])
        self.assertFalse(self.followers(text="follow back!")["items"])
        with self.assertRaises(GardenError):
            self.followers(mutual_only="false")

    def test_reply_first_and_reviewed_profile_share_the_switch(self):
        self.toggle()
        r = state.begin(self.db,self.snap("replies",text="@garden_demo 已关，求回关"),self.cfg,allow="comment")
        self.assertEqual(self.cli("inbox",USER,"--demo")["pending"][0]["id"],"401")
        sid = r["session"]
        with self.assertRaises(GardenError):
            state.begin(self.db,self.snap("commenters"),self.cfg,allow="follow",join=sid)
        self.reserve(state.edit(self.db,sid,[dict(id="401",draft="欢迎过来聊。")]),"401")
        state.settle(self.db,sid,"401","https://x.com/garden_demo/status/600")
        self.clock.return_value += timedelta(seconds=1)
        for relation in (None, False):
            blocked = state.begin(self.db,self.snap("commenters",text="种菜",follower=relation),
                                  self.cfg,allow="follow",join=sid)
            self.assertEqual(blocked["sources"][-1]["selected"],0)
        self.clock.return_value += timedelta(seconds=1)
        r = state.begin(self.db,self.snap("commenters",text="种菜"),self.cfg,allow="follow",join=sid)
        self.assertEqual(state.find(r,"203")["category"],"互粉号回关")
        with self.assertRaisesRegex(GardenError,"冷却"):
            self.reserve(r,"203")
        self.clock.return_value = NOW + timedelta(seconds=70)
        self.reserve(r,"203")

    def test_real_question_not_silenced_when_switch_off(self):
        r = state.begin(self.db,self.snap("replies",text="文件名有空格怎么处理？",mutual_only=True),
                        self.cfg,allow="comment")
        self.assertEqual(r["items"][0]["category"],"提问")
        sid = r["session"]
        self.reserve(state.edit(self.db,sid,[dict(id="401",draft="可以用引号。")]),"401")
        state.settle(self.db,sid,"401","https://x.com/garden_demo/status/600")
        r = state.begin(self.db,self.snap("commenters",text="工具实测"),self.cfg,allow="follow",join=sid)
        self.assertEqual(r["sources"][-1]["selected"],0)

    def test_inbox_toggle_and_contradictory_evidence(self):
        self.assertFalse(state.begin(self.db,self.snap("replies"),self.cfg)["items"])
        self.assertFalse(self.cli("inbox",USER,"--demo")["pending"])
        self.toggle()
        self.assertTrue(state.begin(self.db,self.snap("replies"),self.cfg)["items"])
        self.toggle(False)
        self.assertFalse(self.cli("inbox",USER,"--demo")["pending"])
        self.toggle()
        snap = self.snap("replies")
        snap["items"].append(dict(snap["items"][0],follower=False))
        self.assertFalse(state.begin(self.db,snap,self.cfg)["items"])

    def test_no_effect_on_other_routes_or_nonfollowers(self):
        self.toggle()
        self.assertFalse(state.begin(self.db,self.snap("visits",following=True,replied=False),
                                     self.cfg,allow="comment")["items"])
        for changes in (dict(follower=False),dict(following=None),dict(follower=None),dict(following=True),
                        dict(text="求互关，进群")):
            self.assertFalse(state.begin(self.db,self.snap("replies",**changes),self.cfg)["items"])

    def test_new_relationship_evidence_revokes_pending_candidate(self):
        self.toggle()
        old = self.followers()
        self.clock.return_value += timedelta(seconds=1)
        state.begin(self.db,self.snap("replies",follower=False,user_id=None,text="打个招呼"),self.cfg)
        with self.assertRaisesRegex(GardenError,"关系已变化"):
            self.reserve(old,"203")
