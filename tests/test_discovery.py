"""Offline checks for the English outreach workflow. No network or real accounts."""
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import garden
import pace
import state
import journal
from curate import GardenError


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = state.connect(tmp.name)
        self.addCleanup(self.db.close)
        self.cfg = garden.load(ROOT / "config.example.json")
        self.cfg["limits"].update(likes=2, per_person=3)
        self.clock = state.now()

    def snap(self, mode, **fields):
        entry = dict(author="maker", text="I made a tiny debugger.", context="Read the demo and changelog",
                     original=True, english=True, profile_checked=True, following=False,
                     replied=False, liked=False)
        entry["post_id" if mode == "discover_profiles" else "id"] = "500"
        entry.update(fields)
        return dict(mode=mode, account="garden_demo", demo=True,
                    as_of=self.clock.isoformat(), items=[entry])

    def start(self, mode, allow=None, sid=None, **fields):
        return state.begin(self.db, self.snap(mode, **fields), self.cfg, allow=allow, join=sid)

    def confirm(self, r, target, url):
        sid = r["session"]
        code = state.find(state.preview(r), target)["check"]
        state.reserve(self.db, sid, target, code)
        return state.settle(self.db, sid, target, url)

    def test_shared_limits_separate_actions_and_receipts(self):
        r = self.start("discover_posts", "comment")
        sid = r["session"]
        self.start("discover_likes", "like", sid)
        self.start("discover_profiles", "follow", sid)
        r = state.edit(self.db, sid, [dict(id="500", draft="Could it show a diff?")])
        r = self.confirm(r, "500", "https://x.com/garden_demo/status/800")
        with self.assertRaises(GardenError):
            self.confirm(r, "like:500", "https://x.com/maker/status/500")
        with patch("state.now", return_value=self.clock + timedelta(seconds=90)):
            r = self.confirm(r, "like:500", "https://x.com/maker/status/500")
        with patch("state.now", return_value=self.clock + timedelta(seconds=180)):
            r = self.confirm(r, "@maker", "https://x.com/maker")
        self.assertEqual(r["used"], dict(comments=1, likes=1, follows=1, profiles=1))
        self.assertEqual(len(journal.history(self.db,state.scope(r))), 3)
        self.assertFalse(self.start("discover_likes", "like")["items"])
        self.assertFalse(self.start("visits", "comment", following=True)["items"])
        self.assertFalse(self.db.execute("SELECT * FROM baselines").fetchall())

    def test_no_implicit_actions_or_mixed_grants(self):
        self.assertNotIn("check",state.preview(self.start("discover_likes"))["items"][0])
        for mode, action in (("discover_posts","like"), ("discover_profiles","comment"),
                             ("discover_likes","follow"), ("visits","like")):
            with self.assertRaises(GardenError):
                self.start(mode, action)
        self.cfg["limits"]["likes"] = 0
        with self.assertRaises(GardenError):
            self.start("discover_likes","like")
        self.assertFalse(self.start("visits","comment")["items"])

    def test_incomplete_or_stale_observations(self):
        for k,v in [("english",False),("original",None),("profile_checked",False),
                    ("context",""),("following",None),("replied",True)]:
            self.assertFalse(self.start("discover_posts","comment",**{k:v})["items"])
        self.assertFalse(self.start("discover_profiles","follow",following=True)["items"])
        self.assertFalse(self.start("discover_likes","like",liked=None)["items"])
        self.clock += timedelta(seconds=1)
        r = self.start("discover_likes","like")
        self.clock += timedelta(seconds=1)
        self.assertFalse(self.start("discover_likes","like", liked=True)["items"])
        with self.assertRaises(GardenError):
            self.confirm(r,"like:500","https://x.com/maker/status/500")

    def test_wrong_receipt_holds_slot_and_no_api(self):
        r = self.start("discover_likes","like")
        key = state.preview(r)["items"][0]["check"]
        with self.assertRaises(GardenError):
            state.reserve(self.db,r["session"],"like:500",key,browser=False)
        with self.assertRaises(GardenError):
            self.confirm(r,"like:500","https://x.com/other/status/500")
        self.assertEqual(state.get(self.db,r["session"])["items"][0]["status"],"reserved")

    def test_review_unchanged(self):
        for mode, action in (("discover_posts","comment"),("discover_profiles","follow"),("discover_likes","like")):
            for fields in [dict(text="New earnings"),dict(needs_review=True),dict(text="DCF using WACC and FCF from a 10-K")]:
                item=state.preview(self.start(mode,action,**fields))["items"][0]
                self.assertEqual(item["status"],"review")
                self.assertNotIn("check",item)

    def test_courtesy_turn_is_single_and_never_shortens_cooldown(self):
        a = self.start("discover_profiles", "follow")
        b = self.start("discover_likes", "like")
        c = self.start("discover_profiles", "follow", author="second", post_id="600")
        with patch("state.now", return_value=self.clock):
            self.confirm(a, "@maker", "https://x.com/maker")
            slot = state.wait_turn(self.db, b["session"], "like:500")
            b = state.get(self.db, b["session"])  # prior receipt refreshes this author's history
            self.assertEqual(slot["check_from"], (self.clock + timedelta(seconds=70)).isoformat())
            self.assertNotIn("check", state.preview(state.with_status(self.db, b))["items"][0])
            with self.assertRaises(GardenError):
                state.wait_turn(self.db, c["session"], "@second")
            with self.assertRaises(GardenError):
                self.confirm(b, "like:500", "https://x.com/maker/status/500")
        with patch("state.now", return_value=self.clock + timedelta(seconds=70)):
            with self.assertRaises(GardenError):
                self.confirm(c, "@second", "https://x.com/second")
            self.confirm(b, "like:500", "https://x.com/maker/status/500")
            g = pace.status(self.db, state.scope(c), state.now())
            self.assertNotIn("turn", g)
            self.assertEqual(g["retry_after"], 70)

    def test_turn_expires_and_must_follow_another_round(self):
        a = self.start("discover_profiles", "follow")
        b = self.start("discover_likes", "like")
        a = self.start("discover_profiles", "follow", a["session"], author="second", post_id="600")
        with patch("state.now", return_value=self.clock):
            self.confirm(a, "@maker", "https://x.com/maker")
            with self.assertRaises(GardenError):
                state.wait_turn(self.db, a["session"], "@second")
            state.wait_turn(self.db, b["session"], "like:500")
        with patch("state.now", return_value=self.clock + timedelta(seconds=95)):
            self.confirm(state.get(self.db, a["session"]), "@second", "https://x.com/second")

    def test_turn_cannot_replace_latest_or_ignore_new_manual_post(self):
        def latest(seconds):
            return dict(account="garden_demo", checked_at=state.now().isoformat(),
                        items=[dict(url="https://x.com/garden_demo/status/700",
                                    at=(state.now() - timedelta(seconds=seconds)).isoformat())])

        a = state.begin(self.db, dict(self.snap("discover_profiles"), demo=False),
                        self.cfg, allow="follow")
        b = state.begin(self.db, dict(self.snap("discover_likes", author="second"), demo=False),
                        self.cfg, allow="like")
        sid, key = b["session"], "like:500"
        with patch("state.now", return_value=self.clock):
            state.reserve(self.db, a["session"], "@maker", state.confirmation(a, a["items"][0]),
                          latest=latest(130))
            with self.assertRaises(GardenError):
                state.wait_turn(self.db, sid, key)
            state.settle(self.db, a["session"], "@maker", "https://x.com/maker")
            state.wait_turn(self.db, sid, key)
        with patch("state.now", return_value=self.clock + timedelta(seconds=70)):
            code = state.preview(state.with_status(self.db, b))["items"][0]["check"]
            with self.assertRaises(GardenError):
                state.reserve(self.db, sid, key, code)
            with self.assertRaisesRegex(GardenError, "冷却"):
                state.reserve(self.db, sid, key, code, latest=latest(8))
            gate = pace.status(self.db, state.scope(b), state.now())
            self.assertNotIn("turn", gate)
            self.assertEqual(gate["retry_after"], 62)
            self.assertIsNone(gate["pending"])
            self.assertEqual(state.get(self.db, sid)["used"]["likes"], 0)

    def test_cross_entry_negative_evidence(self):
        r = self.start("discover_likes","like")
        f = self.start("discover_profiles","follow")
        self.clock += timedelta(seconds=1)
        self.start("discover_posts", liked=True)
        self.start("followers", id=None, following=True, follower=True)
        for row,target in [(r,"like:500"),(f,"@maker")]:
            with self.assertRaises(GardenError):
                self.confirm(row,target,"https://x.com/maker")
            self.assertNotIn("check",state.preview(state.with_status(self.db,row))["items"][0])
