"""Use isolated databases, controlled UTC times and network-free subprocesses."""
import argparse
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import garden
import pace
import state
from curate import GardenError

AT = datetime(2026, 12, 15, 15, 56, 47, tzinfo=timezone.utc)
ACCOUNT = "garden_demo"
OWNER = "demo/" + ACCOUNT
URL = "https://x.com/garden_demo/status/921"


class PaceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = work.name
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        self.parser = garden.parser()
        self.cfg = garden.load(ROOT / "config.example.json")
        self.visits = garden.load(ROOT / "examples" / "visits.json")

    def cmd(self, *args, account=ACCOUNT):
        parsed = self.parser.parse_args(["pace", account, "--demo", *args])
        return garden.run(self.db, parsed)

    def draft(self, target, demo=True):
        r = state.begin(self.db, dict(self.visits, demo=demo), self.cfg, allow="comment")
        r = state.edit(self.db, r["session"], [dict(id=target, draft="测试一下 " + target)])
        return r["session"], target, state.confirmation(r, state.find(r, target))

    def test_unresolved_holds_across_real_processes_and_close(self):
        jobs = [self.draft("1001"), self.draft("1002")]

        def reserve(job):
            session, target, key = job
            return subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "garden.py"),
                                   "--home", self.home, "reserve", session, target, "--confirm", key],
                                  capture_output=True, encoding="utf8", timeout=30,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(reserve, jobs))
        codes = [r.returncode for r in responses]
        self.assertEqual(sorted(codes), [0, 1], [r.stderr for r in responses])
        self.assertIn("待核回执", responses[codes.index(1)].stderr)
        session, target, _ = jobs[codes.index(0)]
        state.close(self.db, session)
        future = pace.status(self.db, OWNER, state.now() + timedelta(days=10))
        self.assertEqual(future["pending"], dict(session=session, target=target, kind="comment"))
        self.assertFalse(future["ready"])
        self.assertIsNone(future["next_time"])
        state.settle(self.db, session, target, None, "核对确认没有发出")
        self.assertTrue(self.cmd()["ready"])
        state.reserve(self.db, *jobs[codes.index(1)])

    def test_confirmation_not_reservation_starts_interval_across_modes(self):
        with patch.object(state, "now", return_value=AT) as clock:
            # A browser-only author and disabled automatic memory still go through the same gate.
            self.visits["items"][0].pop("user_id")
            self.cfg["auto_memory"] = False
            first = self.draft("1001")
            r = state.begin(self.db, garden.load(ROOT / "examples" / "followers.json"),
                            self.cfg, allow="follow", existing=True)
            follow = r["session"], "212", state.confirmation(r, state.find(r, "212"))
            state.reserve(self.db, *first)
            clock.return_value += timedelta(minutes=2)
            state.settle(self.db, first[0], first[1], URL)
            state.close(self.db, first[0])
            gate = self.cmd()
            self.assertEqual(gate["retry_after"], 70)
            self.assertEqual(gate["next_time"], (clock.return_value + timedelta(seconds=70)).isoformat())
            self.assertTrue(self.cmd(account="other")["ready"])
            self.assertTrue(pace.status(self.db, "live/" + ACCOUNT, clock.return_value)["ready"])
            clock.return_value += timedelta(seconds=69, microseconds=999999)
            self.assertEqual(self.cmd()["retry_after"], 1)
            with self.assertRaises(GardenError):
                state.reserve(self.db, *follow)
            self.assertEqual(state.get(self.db, r["session"])["used"]["follows"], 0)
            clock.return_value += timedelta(microseconds=1)
            self.assertTrue(self.cmd()["ready"])
            state.reserve(self.db, *follow)
            state.settle(self.db, follow[0], follow[1], "https://x.com/quiet_seed")
            with self.assertRaises(GardenError):
                state.reserve(self.db, *self.draft("1002"))

    @patch.object(state, "now", return_value=AT)
    def test_external_event_timestamps_and_persistent_configuration(self, clock):
        self.assertEqual(self.cmd("--seconds", "120")["interval_seconds"], 120)
        sync = ("--url", URL, "--at", "2026-12-15T07:56:05-08:00")
        seen = self.cmd(*sync, account="@Garden_DEMO")
        self.assertEqual(seen["retry_after"], 78)
        self.assertEqual(seen["source"], "external")
        self.assertEqual(self.cmd(*sync), seen)
        self.assertEqual(self.cmd("--url", URL + "1", "--at", "2025-12-01T12:00:00Z"), seen)
        self.assertEqual(self.cmd("--seconds", "70")["retry_after"], 28)
        self.assertIsNone(self.db.execute("SELECT 1 FROM actions").fetchone())
        self.db.close()
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        self.assertEqual(self.cmd()["retry_after"], 28)
        clock.return_value += timedelta(seconds=28)
        self.assertTrue(self.cmd()["ready"])

    @patch.object(state, "now", return_value=AT)
    def test_custom_short_interval_and_reset_keep_history_and_account_scope(self, clock):
        self.cmd("--url", URL, "--at", AT.isoformat())
        clock.return_value += timedelta(seconds=22)
        short = self.cmd("--seconds", "45")
        self.assertEqual((short["interval_mode"], short["retry_after"]), ("custom", 23))
        self.assertEqual(self.cmd(account="another")["interval_seconds"], 70)
        self.assertEqual(pace.status(self.db, "live/" + ACCOUNT, state.now())["interval_seconds"], 70)
        other = state.connect(self.home)
        self.addCleanup(other.close)
        self.assertEqual(pace.status(other, OWNER, state.now()), short)
        self.assertEqual(self.cmd("--seconds", "95")["retry_after"], 73)
        self.assertTrue(self.cmd("--seconds", "1")["ready"])
        reset = self.cmd("--reset")
        self.assertEqual((reset["interval_mode"], reset["retry_after"]), ("default", 48))
        self.assertEqual(reset["last_at"], AT.isoformat())
        self.assertEqual(pace.status(other, OWNER, state.now()), reset)

    @patch.object(state, "now", return_value=AT)
    def test_interval_cannot_change_during_an_active_handoff(self, clock):
        self.cmd("--seconds", "90")
        state.reserve(self.db, *self.draft("1001"))
        for args in [("--reset",), ("--seconds", "45")]:
            with self.assertRaisesRegex(GardenError, "在途"):
                self.cmd(*args)
        self.assertEqual(self.cmd()["interval_seconds"], 90)

    @patch.object(state, "now", return_value=AT)
    def test_bad_sync_does_not_change_settings(self, _):
        before = self.cmd()
        date = "2026-01-02T11:00:00Z"
        for args in [
            ("--seconds", "0"), ("--seconds", "-1"), ("--seconds", str(10**32)),
            ("--url", URL), ("--at", date), ("--url", URL, "--at", "2026-01-02T11:00"),
            ("--url", URL, "--at", "2099-12-01T12:00:00Z"),
            ("--url", URL + "?tracking=private", "--at", date),
            ("--url", "https://x.com/other/status/123", "--at", date),
        ]:
            with self.subTest(args=args), self.assertRaises(GardenError):
                self.cmd(*args)
            self.assertEqual(self.cmd(), before)

    @patch.object(state, "now", return_value=AT)
    def test_preview_withholds_check_until_cooldown_ends(self, clock):
        session, target, key = self.draft("1001")

        def check():
            current = state.with_status(self.db, state.get(self.db, session))
            return state.find(state.preview(current), target).get("check")

        self.assertEqual(check(), key)
        self.cmd("--url", URL, "--at", AT.isoformat())
        self.assertIsNone(check())
        clock.return_value += timedelta(seconds=70)
        self.assertEqual(check(), key)

    @patch.object(state, "now", return_value=AT)
    def test_latest_external_or_garden_event_wins(self, clock):
        session, target, key = self.draft("1001")
        state.reserve(self.db, session, target, key)
        state.settle(self.db, session, target, URL)
        old = self.cmd("--url", URL + "1", "--at", (AT - timedelta(seconds=40)).isoformat())
        self.assertEqual((old["source"], old["retry_after"]), ("garden", 70))
        clock.return_value += timedelta(seconds=30)
        recent = self.cmd("--url", URL + "2", "--at", clock.return_value.isoformat())
        self.assertEqual((recent["source"], recent["retry_after"]), ("external", 70))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 1)

    @patch.object(state, "now", return_value=AT)
    def test_sync_is_not_a_receipt_and_not_sent_preserves_external_interval(self, _):
        session, target, key = self.draft("1001")
        state.reserve(self.db, session, target, key)
        gate = self.cmd("--url", URL, "--at", AT.isoformat())
        self.assertFalse(gate["ready"])
        self.assertEqual(gate["pending"]["session"], session)
        state.settle(self.db, session, target, None, "核实在该轮中未发出")
        gate = self.cmd()
        self.assertIsNone(gate["pending"])
        self.assertEqual(gate["retry_after"], 70)

    @patch.object(state, "now", return_value=AT)
    def test_legacy_action_without_round_and_rewound_clock(self, clock):
        # A v0.2 action survives purge even when its round no longer exists.
        self.db.execute("INSERT INTO actions VALUES(?,?,?,?,?,?,?,?,?)",
                        (OWNER, "comment", "99", "77", "previous", "done", AT.isoformat(), URL, ""))
        self.assertEqual(self.cmd()["retry_after"], 70)
        clock.return_value -= timedelta(minutes=1)
        gate = self.cmd()
        self.assertTrue(gate["clock_behind"])
        self.assertEqual(gate["retry_after"], 130)
        with self.assertRaises(GardenError):
            state.reserve(self.db, *self.draft("1001"))

    @patch.object(state, "now", return_value=AT)
    def test_clock_rollback_during_reservation_does_not_release_early(self, clock):
        session, target, key = self.draft("1001")
        state.reserve(self.db, session, target, key)
        clock.return_value -= timedelta(minutes=2)
        state.settle(self.db, session, target, URL)
        self.assertGreaterEqual(self.cmd()["retry_after"], 190)

    @patch.object(state, "now", return_value=AT)
    def test_api_rechecks_after_preflight_before_any_submit(self, _):
        session, target, key = self.draft("1001", demo=False)
        args = argparse.Namespace(network=True, session=session, target=target, confirm=key)
        other = state.connect(self.home)
        self.addCleanup(other.close)
        sync = self.parser.parse_args(["pace", ACCOUNT, "--url", URL, "--at", AT.isoformat()])
        with patch.object(garden.x_action, "preflight", side_effect=lambda *_: garden.run(other, sync)) as pre, \
             patch.object(garden.x_action, "latest", return_value=dict(account=ACCOUNT, checked_at=AT.isoformat(),
                          items=[dict(url=URL, at=(AT-timedelta(days=1)).isoformat())])), \
             patch.object(garden.x_action, "submit") as submit:
            for _ in range(2):
                with self.assertRaises(GardenError):
                    garden.api(self.db, args)
            pre.assert_called_once()
            submit.assert_not_called()
        self.assertEqual(state.get(self.db, session)["used"]["comments"], 0)


if __name__ == "__main__":
    unittest.main()
