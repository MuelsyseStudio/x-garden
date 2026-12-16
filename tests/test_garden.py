"""Exercise the same actions as the agent, using isolated local databases."""
import argparse
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import garden
import state
from curate import GardenError


def fixture(name):
    return garden.load(ROOT / "examples" / (name + ".json"))


def key(r, target):
    return state.find(state.preview(r), target)["check"]


def latest():
    now = state.now()
    return dict(account="garden_demo", checked_at=now.isoformat(),
                items=[dict(url="https://x.com/garden_demo/status/99", at=(now-timedelta(days=1)).isoformat())])


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = state.connect(self.temp.name)
        self.addCleanup(self.db.close)
        self.cfg = garden.load(ROOT / "config.example.json")
        self.visits = fixture("visits")

    def ready(self, snapshot=None, allow="comment"):
        r = state.begin(self.db, snapshot or self.visits, self.cfg, allow=allow)
        return state.edit(self.db, r["session"], [
            dict(id=item["id"], draft="看了这里的设计 " + item["id"])
            for item in r["items"] if item["status"] == "ready"
        ])

    def test_only_unanswered_own_comments(self):
        snap = fixture("replies")
        snap["items"].append(deepcopy(snap["items"][0]))
        snap["items"].append(dict(snap["items"][0], id="282", text="欢迎进群"))
        r = state.begin(self.db, snap, self.cfg)
        self.assertEqual([(x["id"],x["status"]) for x in r["items"]],
                         [("3011","ready"),("3015","review")])
        self.assertEqual(sum(r["filtered"].values()), 5)

    def test_hidden_risk_and_unknown_block_release(self):
        snap = fixture("replies")
        snap["items"][0]["context"] = "主帖里有一页公司财报"
        r = state.begin(self.db, snap, self.cfg, allow="comment")
        for i in r["items"]:
            self.assertEqual(i["status"], "review")
            with self.assertRaises(GardenError):
                state.reserve(self.db, r["session"], i["id"], state.confirmation(r,i))
        v = self.ready()
        changed = state.edit(self.db, v["session"], [dict(id="1002",draft="我做过回测")])
        self.assertEqual(state.find(changed,"1002")["status"], "review")

    def test_profile_scope_and_exclusion(self):
        self.cfg["exclude"] = ["@PAPER_OWL"]
        self.cfg["limits"]["profiles"] = 1
        r = self.ready()
        self.assertEqual([x["author"] for x in r["items"]], ["dawn_pixel"])
        self.assertEqual(r["used"]["profiles"], 1)
        self.cfg["limits"]["profiles"] = 0
        self.assertEqual(self.ready()["items"], [])

    def test_followers_baseline_partial_and_new(self):
        snap = fixture("followers")
        self.assertEqual(state.begin(self.db, snap, self.cfg)["items"], [])
        snap.update(complete=False, as_of="2026-12-16T13:00:00Z", items=[])
        state.begin(self.db, snap, self.cfg)
        snap = fixture("followers")
        snap.update(as_of="2026-12-17T13:00:00Z")
        snap["items"].append(dict(snap["items"][1], id="814", user_id="814", author="other"))
        r = state.begin(self.db, snap, self.cfg, allow="follow")
        self.assertEqual([x["id"] for x in r["items"]], ["814"])
        self.assertTrue(r["warnings"])
        with self.assertRaises(GardenError):
            state.begin(self.db, fixture("followers"), self.cfg)

    def test_authed_follow_is_separate_from_comment(self):
        with self.assertRaises(GardenError):
            state.begin(self.db, fixture("followers"), self.cfg, allow="comment")
        r = state.begin(self.db, fixture("followers"), self.cfg, allow="follow", existing=True)
        sid = r["session"]
        self.assertEqual(state.find(r, "213")["status"], "review")
        state.reserve(self.db, sid, "212", key(r, "212"))
        with self.assertRaises(GardenError):
            state.settle(self.db, sid, "212", "https://x.com/another")
        r = state.settle(self.db, sid, "212", "https://x.com/quiet_seed")
        self.assertEqual(r["used"]["follows"], 1)
        self.assertEqual(r["used"]["comments"], 0)

    def test_no_allowance_for_read_only_and_zero(self):
        r = self.ready(allow=None)
        self.assertNotIn("check", state.preview(r)["items"][0])
        with self.assertRaises(GardenError):
            state.reserve(self.db, r["session"], "1001", state.confirmation(r, state.find(r,"1001")))
        self.cfg["limits"]["comments"] = 0
        r = self.ready()
        with self.assertRaises(GardenError):
            state.reserve(self.db, r["session"], "1001", state.confirmation(r, state.find(r,"1001")))

    def test_exact_receipt_and_dedupe(self):
        a, b = self.ready(), self.ready()
        state.reserve(self.db, a["session"], "1001", key(a, "1001"))
        for invalid in ["https://x.com/not_me/status/402", "https://x.com/garden_demo/status/1001"]:
            with self.assertRaises(GardenError):
                state.settle(self.db, a["session"], "1001", invalid)
        state.settle(self.db, a["session"], "1001", "https://x.com/garden_demo/status/402")
        with self.assertRaises(GardenError):
            state.reserve(self.db, b["session"], "1001", key(b,"1001"))
        self.assertNotIn("1001", [i["id"] for i in self.ready()["items"]])

    def test_reconcile_reopen_and_limit(self):
        self.cfg["limits"]["comments"] = 1
        r = self.ready()
        sid = r["session"]
        state.reserve(self.db, sid, "1001", key(r,"1001"))
        self.db.close()
        self.db = state.connect(self.temp.name)
        self.addCleanup(self.db.close)
        self.assertEqual(state.get(self.db,sid)["used"]["comments"], 1)
        b = self.ready()
        with self.assertRaises(GardenError):
            state.reserve(self.db,b["session"],"1002",key(b,"1002"))
        r = state.settle(self.db,sid,"1001",None,"未点发布，已查原楼及本人回复")
        self.assertEqual(r["used"]["comments"], 0)
        state.reserve(self.db,sid,"1002",key(r,"1002"))
        r = state.settle(self.db,sid,"1002","https://x.com/garden_demo/status/901")
        with self.assertRaises(GardenError):
            state.reserve(self.db,sid,"1003",state.confirmation(r,state.find(r,"1003")))

    def test_per_person_and_copy_check(self):
        self.visits["items"].append(dict(self.visits["items"][0], id="2001"))
        r = self.ready()
        sid = r["session"]
        state.reserve(self.db,sid,"1001",key(r,"1001"))
        r = state.settle(self.db,sid,"1001","https://x.com/garden_demo/status/501")
        with self.assertRaises(GardenError):
            state.reserve(self.db,sid,"2001",state.confirmation(r,state.find(r,"2001")))
        r = state.edit(self.db,sid,[dict(id="1002",draft=state.find(r,"1001")["draft"]+" ")])
        with self.assertRaises(GardenError):
            state.reserve(self.db,sid,"1002",key(r,"1002"))

    def test_atomic_reservation_across_process_connections(self):
        r = self.ready()
        def try_one(t):
            conn = state.connect(self.temp.name)
            try:
                state.reserve(conn,r["session"],t,key(r,t))
                return True
            except GardenError:
                return False
            finally:
                conn.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(try_one, ["1001","1002"])), 1)

    def test_expiration_and_close(self):
        r = self.ready()
        with patch.object(state, "now", return_value=state.now()+timedelta(days=1)):
            with self.assertRaises(GardenError):
                state.reserve(self.db,r["session"],"1001",key(r,"1001"))
        state.reserve(self.db,r["session"],"1001",key(r,"1001"))
        state.close(self.db,r["session"])
        r = state.settle(self.db,r["session"],"1001",None,"核实未发")
        self.assertEqual(r["status"],"closed")
        with self.assertRaises(GardenError):
            state.reserve(self.db,r["session"],"1002",state.confirmation(r,state.find(r,"1002")))

    def test_memory_account_and_demo_boundaries(self):
        state.note(self.db,"garden_demo","202","dawn_pixel","寄种子",True,True)
        r = self.ready()
        self.assertEqual(r["items"][0]["memory"],"寄种子")
        for variation in ({"demo":False},{"account":"elsewhere"}):
            self.assertFalse(any(i["memory"] for i in self.ready(self.visits | variation)["items"]))
        state.forget(self.db,"garden_demo","202",True)
        self.assertEqual(state.get(self.db,r["session"])["items"][0]["memory"], "")

    def test_edits_are_atomic_scoped_and_stale_safe(self):
        r = self.ready()
        sid, old = r["session"], key(r,"1001")
        changes = [dict(id="1001",draft="给个小建议")]
        with self.assertRaises(GardenError):
            state.edit(self.db,sid,changes + [dict(id="99999")],r)
        self.assertEqual(state.get(self.db,sid), r)
        state.edit(self.db,sid,changes,r)
        with self.assertRaises(GardenError):
            state.edit(self.db,sid,changes,r)
        with self.assertRaises(GardenError):
            state.reserve(self.db,sid,"1001",old)

    def test_untrusted_html_and_url(self):
        raw = '</script><script>window.bad=true</script>'
        self.visits["items"][0].update(text=raw,url="javascript:alert(1)")
        r = self.ready()
        out = Path(self.temp.name)/"输出.html"
        garden.export_page(r, out)
        body = out.read_text(encoding="utf-8")
        self.assertNotIn(raw,body)
        self.assertNotIn("javascript:alert(1)",body)
        self.assertNotIn(key(r,"1001"),body)
        self.assertIn(r"\u003c/script\u003e",body)
        with self.assertRaises(FileExistsError):
            garden.export_page(r, out)

    def test_demo_cannot_connect(self):
        r = self.ready()
        args = argparse.Namespace(session=r["session"],target="1001",confirm=key(r,"1001"),network=True)
        with patch.object(garden.x_action, "preflight") as pre:
            with self.assertRaises(GardenError):
                garden.api(self.db,args)
            pre.assert_not_called()

    def test_joined_modes_cannot_reset_clock_profiles_or_authority(self):
        self.cfg["limits"].update(comments=1, profiles=2)
        a = state.begin(self.db, self.visits, self.cfg, allow="comment", match=["开源"])
        sid = a["session"]
        self.assertEqual([i["id"] for i in a["items"]], ["1001"])
        b = state.begin(self.db, fixture("replies"), garden.load(ROOT/"config.example.json"),
                        allow="comment", join=sid)
        self.assertEqual(b["session"], sid)
        self.assertEqual(b["mode"], "mixed")
        self.assertEqual(b["expires"], a["expires"])
        self.assertEqual(b["used"]["profiles"], 2)
        self.assertEqual([i["id"] for i in b["items"]], ["1001","3011"])
        c = state.edit(self.db, sid, [dict(id="3011",draft="说得好"),dict(id="1001",draft="了解了")])
        state.reserve(self.db, sid, "3011", key(c,"3011"))
        d = state.settle(self.db, sid, "3011", "https://x.com/garden_demo/status/401")
        self.assertNotIn("check",state.find(state.preview(d),"1001"))
        with self.assertRaises(GardenError):
            state.reserve(self.db, sid, "1001",state.confirmation(d,state.find(d,"1001")))
        with self.assertRaises(GardenError):
            state.begin(self.db, self.visits | {"demo":False}, self.cfg, join=sid)

    def test_join_does_not_authorize_earlier_preview(self):
        r = state.begin(self.db, fixture("replies"), self.cfg)
        r = state.begin(self.db, self.visits, self.cfg, join=r["session"], allow="comment")
        r = state.edit(self.db,r["session"],[dict(id="3011",draft="介绍一下")])
        self.assertNotIn("check",state.find(state.preview(r),"3011"))
        with self.assertRaises(GardenError):
            state.reserve(self.db,r["session"],"3011",state.confirmation(r,state.find(r,"3011")))

    def test_friend_already_answered_distinct_top_and_draft_limits(self):
        self.visits["items"][0]["replied"] = True
        r = state.begin(self.db,self.visits,self.cfg,top=2,drafts=1)
        self.assertEqual(len(r["items"]),2)
        self.assertNotIn("1001", [i["id"] for i in r["items"]])
        with self.assertRaises(GardenError):
            state.edit(self.db,r["session"],[dict(id=i["id"],draft="一条候选") for i in r["items"]])
        self.assertEqual(state.get(self.db,r["session"]),r)
        with patch.object(state,"now",return_value=state.now()+timedelta(days=2)):
            saved = state.edit(self.db,r["session"],[dict(id=r["items"][0]["id"],draft="离线存稿")])
            self.assertEqual(saved["status"],"expired")
            self.assertEqual(saved["items"][0]["draft"],"离线存稿")

    def test_pending_rejects_before_network(self):
        r = self.ready(self.visits | {"demo":False})
        r = state.reserve(self.db,r["session"],"1001",key(r,"1001"),latest=latest())
        args = argparse.Namespace(session=r["session"],target="1002",confirm=key(r,"1002"),network=True)
        with patch.object(garden.x_action,"preflight") as pre:
            with self.assertRaises(GardenError):
                garden.api(self.db,args)
            pre.assert_not_called()

    def test_api_does_not_retry_or_drop_unknown(self):
        r = self.ready(self.visits | {"demo":False})
        args = argparse.Namespace(session=r["session"],target="1001",confirm=key(r,"1001"),network=True)
        with patch.object(garden.x_action, "preflight") as pre, \
             patch.object(garden.x_action, "latest", side_effect=lambda *a, **kw: latest()), \
             patch.object(garden.x_action,"submit") as send:
            pre.side_effect = garden.x_action.ActionError("无权限")
            with self.assertRaises(garden.x_action.ActionError):
                garden.api(self.db,args)
            self.assertEqual(state.get(self.db,args.session)["used"]["comments"],0)
            pre.side_effect = None
            send.side_effect = garden.x_action.ActionError("超时")
            for _ in range(2):
                with self.assertRaises(GardenError):
                    garden.api(self.db,args)
            send.assert_called_once()
        self.assertEqual(state.get(self.db,args.session)["used"]["comments"],1)


if __name__ == "__main__":
    unittest.main()
