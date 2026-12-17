"""Reproduce independent account activity with a clock and an isolated SQLite ledger."""
import io
import json
import subprocess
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
from curate import GardenError, instant

ACCOUNT = "garden_demo"
OWNER = "live/" + ACCOUNT
BASE = "https://x.com/garden_demo/status/"
AT = datetime(2026, 1, 1, 9, 21, 3, tzinfo=timezone.utc)


def snapshot(seconds=180, *, checked=None, post="321"):
    now = state.now()
    return dict(account="@Garden_DEMO", checked_at=(checked or now).isoformat(),
                items=[dict(url=BASE + post, at=(now - timedelta(seconds=seconds)).isoformat())])


class LatestChecks(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = work.name
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        self.parser = garden.parser()
        self.cfg = garden.load(ROOT / "config.example.json")
        mock = patch.object(state, "now", return_value=AT)
        self.clock = mock.start()
        self.addCleanup(mock.stop)
        self.job = self.create()

    def create(self, target="1001", follow=False):
        path = "followers.json" if follow else "visits.json"
        data = dict(garden.load(ROOT / "examples" / path), demo=False)
        r = state.begin(self.db, data, self.cfg, allow="follow" if follow else "comment", existing=follow)
        if not follow:
            r = state.edit(self.db, r["session"], [dict(id=target, draft="具体反馈 " + target)])
        return r["session"], target, state.confirmation(r, state.find(r, target))

    def cli(self, *args, data=None):
        with patch.object(sys, "stdin", io.StringIO(json.dumps(data))):
            return garden.run(self.db, self.parser.parse_args(list(args)))

    def reserve(self, latest):
        sid, target, code = self.job
        return self.cli("reserve", sid, target, "--confirm", code, "--latest", "-", data=latest)

    def retry_check(self, hold, data, target="1001"):
        return self.cli("recheck", self.job[0], target, "--hold", hold, "--latest", "-", data=data)

    def test_one_account_one_page_until_receipt_and_cleanup(self):
        sid, target, check = self.job
        other = self.create("1002")
        db = state.connect(self.home)
        self.addCleanup(db.close)
        slot = self.cli("focus", sid, target)
        self.assertFalse(slot["demo"])
        self.assertEqual(slot["job"]["id"], target)
        view = pace.status(db, OWNER, AT)
        self.assertFalse(view["ready"])
        self.assertEqual(view["focus"]["session"], sid)
        self.assertNotIn(slot["focus"], str(view))
        self.assertEqual(state.get(db, sid)["used"]["comments"], 0)
        for pair in (other[:2], (sid, target)):
            with self.assertRaises(GardenError):
                state.focus(db, *pair)
        for wrong in (None, "invalid"):
            with self.assertRaises(GardenError):
                state.reserve(db, *self.job, latest=snapshot(), focus_key=wrong)
        with self.assertRaises(GardenError):
            state.reserve(db, *other, latest=snapshot())
        reserved = self.cli("reserve", sid, target, "--confirm", check, "--focus", slot["focus"],
                            "--latest", "-", data=snapshot())
        self.assertEqual(reserved["gate"]["url"], slot["job"]["url"])
        with self.assertRaises(GardenError):
            state.focus(db, sid, target, slot["focus"])
        self.clock.return_value += timedelta(seconds=46)
        self.assertTrue(self.retry_check(reserved["hold"], snapshot())["gate"]["ready_to_send"])
        self.clock.return_value += timedelta(seconds=180)
        self.assertIsNotNone(pace.status(db, OWNER, state.now())["pending"])
        with self.assertRaises(GardenError):
            state.focus(db, *other[:2])
        item = self.cli("record", sid, target, "--not-sent", "未点击，已核实")["navigation"]
        self.assertEqual(item["status"], "skipped")
        self.assertEqual(item["receipt"], "")
        with self.assertRaises(GardenError):
            state.focus(db, *other[:2])
        self.cli("focus", sid, target, "--release", slot["focus"])
        self.assertTrue(state.focus(db, *other[:2])["focus"])

    def test_expired_focus_cannot_take_over_or_release_next_tab(self):
        sid, target, _ = self.job
        old = state.focus(self.db, sid, target)
        self.clock.return_value += timedelta(seconds=pace.FOCUS_SECONDS)
        with self.assertRaisesRegex(GardenError, "页面凭据"):
            state.reserve(self.db, *self.job, latest=snapshot())
        with self.assertRaises(GardenError):
            state.reserve(self.db, *self.job, latest=snapshot(), focus_key=old["focus"])
        new = state.focus(self.db, sid, target)
        with self.assertRaises(GardenError):
            state.focus(self.db, sid, target, old["focus"])
        self.assertTrue(state.focus(self.db, sid, target, new["focus"])["released"])
        with self.assertRaisesRegex(GardenError, "页面凭据"):
            state.reserve(self.db, *self.job, latest=snapshot())

    def test_purge_cannot_clear_active_focus_or_disable_managed_visits(self):
        sid, target, _ = self.job
        slot = state.focus(self.db, sid, target)
        with self.assertRaisesRegex(GardenError, "工作页"):
            self.cli("purge", sid, "--yes")
        state.focus(self.db, sid, target, slot["focus"])
        self.assertTrue(self.cli("purge", sid, "--yes")["purged"])
        next_job = self.create("1002")
        with self.assertRaisesRegex(GardenError, "页面凭据"):
            state.reserve(self.db, *next_job, latest=snapshot())
        self.assertNotIn("focus", pace.status(self.db, OWNER, state.now()))
        self.assertEqual(state.reserve(self.db, *next_job, latest=snapshot(), browser=False)["used"]["comments"], 1)

    def fan_post(self, **changes):
        post = dict(id="3100", user_id="212", author="quiet_seed", text="给温室做了个天气显示屏。",
                    original=True, follower=True, following=False, replied=False)
        post.update(changes)
        return dict(account=ACCOUNT, mode="follower_posts", as_of="2026-12-15T08:01:00+08:00",
                    items=[post])

    def add_fan_post(self, sid, data=None):
        path = Path(self.home) / "post.json"
        path.write_text(json.dumps(data or self.fan_post()), encoding="utf-8")
        self.cli("plan", str(path), "--join", sid, "--allow", "comment")
        r = self.cli("edit", sid, "3100", "--draft", "温室的屏幕下雨时还看得清吗？")
        return sid, "3100", state.confirmation(r, state.find(r, "3100"))

    def test_fan_comment_reserves_before_click_and_before_separate_follow(self):
        self.cfg["limits"]["per_person"] = 2
        sid = self.create("212", follow=True)[0]
        post = self.add_fan_post(sid)
        first = state.reserve(self.db, *post, latest=snapshot())
        self.assertEqual(first["gate"]["id"], "3100")
        other = state.connect(self.home)
        self.addCleanup(other.close)
        self.clock.return_value += timedelta(seconds=4)
        with self.assertRaisesRegex(GardenError, "待核回执"):
            state.reserve(other, *self.job, latest=snapshot())
        r = state.settle(self.db, sid, "3100", BASE+"3400")
        self.assertEqual(self.cli("history", ACCOUNT)[0]["mode"], "follower_posts")
        follow = sid, "212", state.confirmation(r, state.find(r, "212"))
        self.clock.return_value += timedelta(seconds=69)
        for action in (follow, self.job):
            with self.assertRaisesRegex(GardenError, "1 秒"):
                state.reserve(other, *action, latest=snapshot(69, post="3400"))
        self.clock.return_value += timedelta(seconds=1)
        result = state.reserve(other, *follow, latest=snapshot(70, post="3400"))
        self.assertEqual(result["used"], dict(comments=1, follows=1, profiles=2))
        self.assertEqual(self.cli("pace", ACCOUNT)["pending"]["kind"], "follow")

    def test_fan_comment_separate_admission_and_exact_profile(self):
        sid = self.create("212", follow=True)[0]
        data = self.fan_post()
        for join, allow in ((None, "comment"), (self.job[0], "comment"),
                            (sid, "follow"), (sid, None)):
            with self.assertRaises(GardenError):
                state.begin(self.db, data, self.cfg, join=join, allow=allow)
        for invalid in (self.fan_post(author="stranger"), self.fan_post(user_id="210"),
                        dict(data, demo=True), dict(data, account="other"),
                        dict(data, items=data["items"]*2), dict(data, as_of=AT.isoformat())):
            with self.assertRaises(GardenError):
                state.begin(self.db, invalid, self.cfg, join=sid, allow="comment")
        for flag in (dict(original=None), dict(follower=False), dict(following=True),
                     dict(replied=True), dict(replied=None), dict(opt_out=True)):
            r = state.begin(self.db, self.fan_post(**flag), self.cfg, join=sid, allow="comment")
            self.assertEqual(r["sources"][-1]["selected"], 0)
        state.close(self.db, sid)
        with self.assertRaises(GardenError):
            state.begin(self.db, data, self.cfg, join=sid, allow="comment")

    def test_fan_browser_only_and_single_person_cap(self):
        sid = self.create("212", follow=True)[0]
        post = self.add_fan_post(sid)
        with patch.object(garden.x_action, "preflight") as preflight:
            with self.assertRaisesRegex(GardenError, "Computer Use"):
                self.cli("api", sid, "3100", "--network", "--confirm", post[2])
            preflight.assert_not_called()
        state.reserve(self.db, *post, latest=snapshot())
        r = state.settle(self.db, sid, "3100", BASE+"3400")
        self.clock.return_value += timedelta(seconds=71)
        with self.assertRaisesRegex(GardenError, "单人上限"):
            state.reserve(self.db, sid, "212", state.confirmation(r, state.find(r, "212")),
                          latest=snapshot())

    def test_browser_handle_only_fan_comment_keeps_original_permissions_and_clock(self):
        data = dict(garden.load(ROOT / "examples" / "followers.json"), demo=False)
        profile = data["items"][1]
        profile.pop("id")
        profile.pop("user_id")
        data["items"] = [profile]
        sid = state.begin(self.db, data, self.cfg, existing=True)["session"]
        post = self.add_fan_post(sid, self.fan_post(user_id=None))
        self.cli("pace", ACCOUNT, "--seconds", "90")
        with self.assertRaisesRegex(GardenError, "20 秒"):
            state.reserve(self.db, *post, latest=snapshot(70))
        self.clock.return_value += timedelta(seconds=20)
        held = state.reserve(self.db, *post, latest=snapshot(90))
        self.assertEqual(held["gate"]["interval"], 90)
        self.assertEqual(held["used"], dict(comments=1, follows=0, profiles=1))
        self.assertFalse(state.find(held, "@quiet_seed")["authorized"])
        self.assertEqual(held["enabled"], ["comment"])

    def test_fan_revalidate_profile_before_reservation(self):
        sid = self.create("212", follow=True)[0]
        post = self.add_fan_post(sid)
        data = dict(garden.load(ROOT / "examples" / "followers.json"), demo=False,
                    as_of="2026-12-15T08:02:00+08:00")
        data["items"][1]["following"] = True
        state.begin(self.db, data, self.cfg, existing=True)
        now = state.with_status(self.db, state.get(self.db, sid))
        self.assertEqual(state.find(now, "3100")["status"], "review")
        with self.assertRaises(GardenError):
            state.reserve(self.db, *post, latest=snapshot())
        self.assertIsNone(self.cli("pace", ACCOUNT)["pending"])

    def test_fan_and_friend_require_opposite_relationships(self):
        sid = self.create("212", follow=True)[0]
        post = self.add_fan_post(sid)
        data = dict(self.fan_post(following=True), mode="visits", as_of="2026-12-15T08:02:00+08:00")
        state.begin(self.db, data, self.cfg, allow="comment")
        with self.assertRaisesRegex(GardenError, "关系记录"):
            state.reserve(self.db, *post, latest=snapshot())

    def test_new_manual_reply_persists_when_reservation_is_denied(self):
        rows = snapshot()
        rows["items"] += snapshot(14, post="323")["items"] + snapshot(90, post="322")["items"]
        with self.assertRaisesRegex(GardenError, "56 秒"):
            self.reserve(rows)
        other = state.connect(self.home)
        self.addCleanup(other.close)
        result = pace.status(other, OWNER, AT)
        self.assertEqual((result["source"], result["retry_after"]), ("external", 56))
        self.assertFalse(result["pending"])
        self.assertEqual(state.get(other, self.job[0])["used"]["comments"], 0)
        self.assertEqual(self.cli("history", ACCOUNT), [])
        self.assertEqual(other.execute("SELECT external_url FROM account_pace").fetchone()[0], BASE + "323")
        self.assertTrue(pace.status(other, "demo/" + ACCOUNT, AT)["ready"])
        self.assertTrue(pace.status(other, "live/somebody", AT)["ready"])
        self.clock.return_value += timedelta(seconds=55, microseconds=999999)
        with self.assertRaisesRegex(GardenError, "1 秒"):
            self.reserve(snapshot())
        self.clock.return_value += timedelta(microseconds=1)
        with self.assertRaisesRegex(GardenError, "冷却结束前"):
            self.reserve(snapshot(70, checked=state.now()-timedelta(seconds=1)))
        success = self.reserve(snapshot(70, post="323"))
        self.assertEqual(success["gate"]["latest_url"], BASE+"323")
        self.assertEqual(instant(success["gate"]["valid_until"]), state.now()+timedelta(seconds=45))

    def test_two_views_of_one_post_require_the_same_instant(self):
        data = snapshot(95)
        duplicate = dict(url=BASE.replace(ACCOUNT, ACCOUNT.upper()) + "321",
                         at=snapshot(6)["items"][0]["at"])
        data["items"].append(duplicate)
        with self.assertRaisesRegex(GardenError, "同一发言时间不一致"):
            self.reserve(data)
        status = self.cli("pace", ACCOUNT)
        self.assertIsNone(status["last_at"])
        self.assertIsNone(status["pending"])
        duplicate["at"] = data["items"][0]["at"].replace("+00:00", "Z")
        self.assertEqual(self.reserve(data)["gate"]["latest_url"], BASE + "321")

    def test_new_post_missing_from_replies_blocks_recheck_without_second_slot(self):
        first = self.reserve(snapshot(120))
        self.clock.return_value += timedelta(seconds=10)
        visible = snapshot(130)
        visible["items"].extend(snapshot(3, post="401")["items"])
        with self.assertRaisesRegex(GardenError, "67 秒"):
            self.retry_check(first["hold"], visible)
        self.assertEqual(self.cli("pace", ACCOUNT)["retry_after"], 67)
        self.clock.return_value += timedelta(seconds=67)
        with self.assertRaisesRegex(GardenError, "比已知发言更旧"):
            self.retry_check(first["hold"], snapshot(197))
        updated = snapshot(70, post="401")
        updated["items"].extend(snapshot(197)["items"])
        gate = self.retry_check(first["hold"], updated)["gate"]
        self.assertEqual(gate["latest_url"], BASE + "401")
        self.assertEqual(state.get(self.db, self.job[0])["used"]["comments"], 1)

    def test_in_flight_discovery_waits_remaining_14s_and_keeps_one_slot(self):
        first = self.reserve(snapshot())
        sid, target, _ = self.job
        self.clock.return_value += timedelta(seconds=42)
        with self.assertRaisesRegex(GardenError, "14 秒"):
            self.retry_check(first["hold"], snapshot(56, post="332"))
        status = self.cli("pace", ACCOUNT)
        self.assertFalse(status["ready"])
        self.assertEqual(status["retry_after"], 14)
        self.assertEqual(status["pending"]["target"], target)
        self.assertEqual(instant(status["next_time"]), AT + timedelta(seconds=56))
        self.assertEqual(state.get(self.db, sid)["used"]["comments"], 1)
        self.clock.return_value += timedelta(seconds=14)
        renewed = self.retry_check(first["hold"], snapshot(70, post="332"))["gate"]
        self.assertTrue(renewed["ready_to_send"])
        self.assertEqual((renewed["session"], renewed["id"]), (sid, target))
        self.assertEqual(renewed["interval"], 70)
        self.assertEqual(self.db.execute("SELECT count(*) FROM actions").fetchone()[0], 1)
        self.assertFalse(self.cli("pace", ACCOUNT)["ready"])
        state.settle(self.db, sid, target, BASE+"500")
        self.assertEqual(self.cli("pace", ACCOUNT)["retry_after"], 70)
        self.assertEqual(len(self.cli("history", ACCOUNT)), 1)
        with self.assertRaises(GardenError):
            self.retry_check(first["hold"], snapshot())

    def test_wrong_identity_stale_future_or_partial_input_stops(self):
        good = snapshot()
        for data in [None, {}, [], dict(good, account="other"), dict(good, items=[]),
                     dict(good, checked_at=None), dict(good, checked_at="2026-01-01T09:21:03"),
                     snapshot(checked=AT-timedelta(seconds=15)), snapshot(checked=AT+timedelta(seconds=1)),
                     snapshot(-1), dict(good, items=[None]),
                     dict(good, checked_at="2026-01-01T09:21Z"),
                     dict(good, items=[dict(url=BASE+"23", at="2026-01-01T09:19Z")]),
                     dict(good, items=good["items"]+[dict(url=BASE+"23", at="1m")]),
                     dict(good, items=[dict(url=BASE+"44?tracking=x", at=AT.isoformat())]),
                     dict(good, items=[dict(url="https://x.com/other/status/32", at=AT.isoformat())])]:
            with self.subTest(data=data), self.assertRaises(GardenError):
                self.reserve(data)
        with self.assertRaisesRegex(GardenError, "--latest"):
            state.reserve(self.db, *self.job)
        self.assertIsNone(self.cli("pace", ACCOUNT)["last_at"])
        self.assertIsNone(self.db.execute("SELECT 1 FROM actions").fetchone())

    def test_recheck_cannot_take_over_or_revive_a_slot(self):
        first = self.reserve(snapshot())
        shown = state.preview(state.with_status(self.db, state.get(self.db, self.job[0])))
        self.assertFalse(set(shown).intersection({"gate", "hold", "_handoff"}))
        self.assertNotIn(first["hold"], state.dump(state.get(self.db, self.job[0])))
        self.clock.return_value += timedelta(seconds=1)
        with self.assertRaises(GardenError):
            self.retry_check(first["hold"], snapshot())
        self.clock.return_value += timedelta(seconds=15)
        for code, target in [("wrong", "1001"), (first["hold"], "1002")]:
            with self.assertRaises(GardenError):
                self.retry_check(code, snapshot(), target)
        state.close(self.db, self.job[0])
        with self.assertRaises(GardenError):
            self.retry_check(first["hold"], snapshot())
        self.assertTrue(self.cli("pace", ACCOUNT)["pending"])
        state.settle(self.db, *self.job[:2], None, "已确认未点击")
        self.assertTrue(self.cli("pace", ACCOUNT)["ready"])

    def test_recheck_uses_later_of_handoff_expiry_and_cooldown(self):
        first = self.reserve(snapshot())
        self.clock.return_value = AT + timedelta(seconds=1)
        with self.assertRaisesRegex(GardenError, "14 秒.*09:21:48"):
            self.retry_check(first["hold"], snapshot(56, post="330"))
        self.clock.return_value = AT + timedelta(seconds=45)
        with self.assertRaisesRegex(GardenError, "09:21:48"):
            self.retry_check(first["hold"], snapshot(100, checked=AT+timedelta(seconds=44)))
        self.assertTrue(self.retry_check(first["hold"], snapshot(100, post="330"))["gate"]["ready_to_send"])

    def test_follows_and_manual_changes_respect_longer_interval(self):
        follow = self.create("212", follow=True)
        self.cli("pace", ACCOUNT, "--seconds", "120")
        with self.assertRaisesRegex(GardenError, "30 秒"):
            state.reserve(self.db, *follow, latest=snapshot(90))
        self.clock.return_value += timedelta(seconds=30)
        r = state.reserve(self.db, *follow, latest=snapshot(120))
        self.assertEqual(r["gate"]["interval"], 120)
        self.clock.return_value += timedelta(seconds=20)
        self.cli("pace", ACCOUNT, "--latest", "-", data=snapshot(2, post="440"))
        with self.assertRaisesRegex(GardenError, "118 秒"):
            state.recheck(self.db, *follow[:2], r["hold"], snapshot(140))
        state.settle(self.db, *follow[:2], None, "未点击")
        self.assertEqual(self.cli("pace", ACCOUNT)["retry_after"], 118)

    def test_snapshot_is_not_reusable_on_another_target(self):
        other = self.create("1002")
        before = snapshot()
        self.reserve(before)
        state.settle(self.db, *self.job[:2], None, "未点击")
        with self.assertRaisesRegex(GardenError, "已用过"):
            state.reserve(self.db, *other, latest=before)
        self.clock.return_value += timedelta(milliseconds=1)
        state.reserve(self.db, *other, latest=snapshot())

    def test_older_feed_cannot_displace_newer_known_activity_after_cooldown(self):
        self.cli("pace", ACCOUNT, "--latest", "-", data=snapshot(71, post="325"))
        with self.assertRaisesRegex(GardenError, "比已知发言更旧"):
            self.reserve(snapshot(500, post="324"))
        self.assertFalse(self.cli("pace", ACCOUNT)["pending"])
        self.assertTrue(self.reserve(snapshot(71, post="325"))["gate"]["ready_to_send"])

    def test_time_revalidated_inside_reservation_after_lock_delay(self):
        original = pace.observe
        def delayed(*args):
            checked = original(*args)
            self.clock.return_value += timedelta(seconds=15)
            return checked
        with patch.object(pace, "observe", side_effect=delayed), self.assertRaisesRegex(GardenError, "超时"):
            self.reserve(snapshot())
        self.assertFalse(self.cli("pace", ACCOUNT)["pending"])

    def test_api_discovers_recent_external_reply_and_never_submits(self):
        sid, target, code = self.job
        with patch.object(garden.x_action, "preflight", return_value={"ticket":"opaque"}), \
             patch.object(garden.x_action, "latest", return_value=snapshot(13)) as latest, \
             patch.object(garden.x_action, "submit") as submit:
            with self.assertRaisesRegex(GardenError, "57 秒"):
                self.cli("api", sid, target, "--network", "--confirm", code)
            latest.assert_called_once_with({"ticket":"opaque"}, interval=70)
            submit.assert_not_called()
        self.assertIsNone(self.cli("pace", ACCOUNT)["pending"])
        self.assertEqual(self.cli("pace", ACCOUNT)["retry_after"], 57)

    def test_cli_file_stdin_and_legacy_missing_flag(self):
        def cmd(*args, data=None):
            return subprocess.run([sys.executable, "-B", str(ROOT/"scripts"/"garden.py"),
                                   "--home", self.home, *args], input=json.dumps(data),
                                  capture_output=True, encoding="utf8", timeout=20,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # Use actual clock in all processes for this test only.
        self.clock.side_effect = lambda: datetime.now(timezone.utc)
        actual = self.create("1002")
        args = ("reserve", *actual[:2], "--confirm", actual[2])
        self.assertIn("--latest", cmd(*args).stderr)
        path = Path(self.home)/"latest.json"
        path.write_text(json.dumps(snapshot()), encoding="utf-8-sig")
        placed = cmd(*args, "--latest", str(path))
        self.assertEqual(placed.returncode, 0, placed.stderr)
        result = json.loads(placed.stdout)
        self.assertTrue(result["gate"]["ready_to_send"])
        self.assertNotIn("_handoff", result)
        blocked = cmd("recheck", *actual[:2], "--hold", result["hold"], "--latest", "-",
                      data=snapshot(2, post="333"))
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("冷却", blocked.stderr)
        self.assertTrue(json.loads(cmd("pace", ACCOUNT).stdout)["retry_after"] > 0)

    def test_cli_shorter_setting_gates_external_and_local_messages(self):
        self.cli("pace", ACCOUNT, "--seconds", "45")
        with self.assertRaisesRegex(GardenError, "1 秒"):
            self.reserve(snapshot(44))
        self.clock.return_value += timedelta(seconds=1)
        granted = self.reserve(snapshot(45))
        self.assertEqual(granted["gate"]["interval"], 45)
        state.settle(self.db, *self.job[:2], BASE+"444")
        self.assertEqual(self.cli("pace", ACCOUNT)["retry_after"], 45)
        self.assertEqual(self.cli("pace", ACCOUNT, "--reset")["retry_after"], 70)

    def test_midflight_change_does_not_reserve_api_slot(self):
        sid, target, code = self.job
        def adjust(*args, **kwargs):
            self.cli("pace", ACCOUNT, "--seconds", "45")
            return snapshot()
        with patch.object(garden.x_action, "preflight"), \
             patch.object(garden.x_action, "latest", side_effect=adjust), \
             patch.object(garden.x_action, "submit") as send:
            with self.assertRaisesRegex(GardenError, "间隔已变化"):
                self.cli("api", sid, target, "--network", "--confirm", code)
            send.assert_not_called()
        self.assertIsNone(self.cli("pace", ACCOUNT)["pending"])


if __name__ == "__main__":
    unittest.main()
