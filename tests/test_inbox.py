"""Synthetic snapshots, isolated SQLite homes and no network access."""
import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import garden
import inbox
import state
from curate import GardenError, normalize


class InboxTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        self.path = ROOT / "examples" / "inbox.json"
        self.example = garden.load(self.path)
        self.one = garden.load(ROOT / "examples" / "replies.json")
        self.row = self.one["items"][0]
        self.one["items"] = [self.row]
        self.scope = "demo/garden_demo"

    def prepare(self, *snapshots):
        with state.transaction(self.db):
            batch, = inbox.combine(list(snapshots))
            return inbox.prepare(self.db, batch)

    def read(self, account="garden_demo", demo=True):
        return inbox.run(self.db, Namespace(account=account, demo=demo))

    def test_resolved_thanks_vs_new_questions_in_plan_and_pending(self):
        rows = [
            dict(self.row, id="501", text="@garden_demo 谢谢，搞定了！"),
            dict(self.row, id="502", text="Thanks, that worked!"),
            dict(self.row, id="503", text="谢谢，搞定了，但之前的记录找不到了"),
            dict(self.row, id="504", text="Thanks, that worked. Can I restore the backup?"),
            dict(self.row, id="505", text="谢谢，解决了吗？"),
            dict(self.row, id="506", text="谢谢，已解决。", needs_review=True),
            dict(self.row, id="507", text="谢谢，还没解决"),
            dict(self.row, id="508", text="谢谢，搞定了", replied=None),
            dict(self.row, id="509", text="早呀"),
        ]
        path = self.home / "input.json"
        path.write_text(json.dumps(dict(self.one, items=rows)), encoding="utf-8")
        result = garden.run(self.db, garden.parser().parse_args(["plan", str(path)]))
        expected = {str(i) for i in range(503, 510)}
        planned = {x["id"]: x["status"] for x in result["items"]}
        self.assertEqual(set(planned), expected)
        self.assertEqual({x["id"] for x in self.read()["pending"]}, expected)
        for target in ("506", "508"):
            self.assertEqual(planned[target], "review")

    def test_resolved_reply_still_requires_context_and_review(self):
        rows = [dict(self.row, id=str(i), text="谢谢，搞定了", **change)
                for i, change in enumerate((dict(context=""), dict(parent_id=None),
                                             dict(parent_id="510", parent_author="code_bun"),
                                             dict(context="US stock earnings")), start=511)]
        path = self.home / "review.json"
        path.write_text(json.dumps(dict(self.one, items=rows)), encoding="utf-8")
        result = garden.run(self.db, garden.parser().parse_args(["plan", str(path)]))
        expected = {row["id"]: "review" for row in rows}
        self.assertEqual({x["id"]: x["status"] for x in result["items"]}, expected)
        self.assertEqual({x["id"]: x["status"] for x in self.read()["pending"]}, expected)

    def test_old_tutorial_and_fix_announcement_are_not_filtered_as_closings(self):
        visits = garden.load(ROOT / "examples" / "visits.json")
        first = visits["items"][0]
        visits["items"] = [dict(first, text="谢谢，搞定了！"),
                           dict(first, id="888", created_at="2020-01-01T00:00:00Z",
                                text="换电脑后如何还原笔记？")]
        path = self.home / "visits.json"
        path.write_text(json.dumps(visits), encoding="utf-8")
        result = garden.run(self.db, garden.parser().parse_args(["plan", str(path)]))
        self.assertEqual({x["id"] for x in result["items"]}, {first["id"], "888"})

    def test_legacy_and_mentions_never_claim_full_coverage(self):
        for part in (self.one, dict(self.one, source="mentions", complete=True)):
            result = self.prepare(part)
            report = result["coverage"]
            self.assertFalse(result["complete"])
            self.assertEqual(report["status"], "partial")
            self.assertTrue(all(gap in result["warnings"] for gap in report["gaps"]))
            for label in ("置顶", "最新回复", "楼中楼", "折叠", "轮末"):
                self.assertIn(label, " ".join(report["gaps"]))
            self.assertFalse(result["items"][0]["needs_review"])

    def test_checked_scope_and_missing_pinned_or_late_recheck(self):
        profile, _, _, _, folded, last = self.example["sources"]
        folded.update(complete=True, remaining=0)
        coverage = self.prepare(self.example)["coverage"]
        self.assertEqual((coverage["status"], coverage["gaps"]), ("visible_checked", []))
        self.assertEqual(len(coverage["checked"]), 6)
        del profile["pinned_id"]
        last["as_of"] = "2026-12-15T00:01:00Z"
        report = self.prepare(self.example)["coverage"]
        self.assertEqual({d["source"] for d in report["pending_sources"]}, {"profile", "recheck"})
        profile["pinned_id"] = "777"
        report = self.prepare(self.example)["coverage"]
        self.assertEqual(sum("777" in gap for gap in report["gaps"]), 3)

    def test_join_completes_checks_but_new_round_does_not_inherit_them(self):
        cfg = garden.load(ROOT / "config.example.json")
        sources = self.example["sources"]
        r = state.begin(self.db, dict(self.example, sources=sources[:-1]), cfg)
        self.assertTrue(r["sources"][-1]["coverage"]["gaps"])
        finish = dict(self.example, as_of="2026-12-15T00:20:00Z", sources=[
            dict(sources[-2], complete=True, remaining=0), sources[-1]])
        r = state.begin(self.db, finish, cfg, join=r["session"])
        self.assertEqual(self.read()["coverage"]["status"], "visible_checked")
        self.assertEqual(len(r["sources"][-1]["coverage"]["checked"]), 6)
        self.assertFalse(any("待补查" in w or "未展开" in w for w in r["warnings"]))
        self.assertNotIn("3013", [p["id"] for p in self.read()["pending"]])
        fresh = state.begin(self.db, finish, cfg)
        self.assertEqual(fresh["sources"][-1]["coverage"]["status"], "partial")

    def test_latest_visit_evidence_blocks_same_batch_join_and_separate_round(self):
        config = garden.load(ROOT / "config.example.json")
        sample = garden.load(ROOT / "examples/visits.json")
        for n, change in enumerate([dict(opt_out=True), dict(replied=True), dict(following=False),
                                    dict(needs_review=True), dict(text="修改后的正文")]):
            for index, path in enumerate(["batch", "join", "another"]):
                with self.subTest(change=change, path=path):
                    target = str(800 + n * 10 + index)
                    row = dict(sample["items"][0], id=target)
                    del row["user_id"]
                    first = [row, row | change] if path == "batch" else [row]
                    r = state.begin(self.db, dict(sample, items=first), config, allow="comment")
                    sid = r["session"]
                    state.edit(self.db, sid, [dict(id=target, draft="测试更新")])
                    if path != "batch":
                        later = dict(sample, items=[row | change], as_of="2026-12-15T01:00:00Z")
                        state.begin(self.db, later, config, join=sid if path == "join" else None)
                    current = state.get(self.db, sid)
                    self.assertNotIn("check", state.preview(state.with_status(self.db, current))["items"][0])
                    with self.assertRaisesRegex(GardenError, "后续快照"):
                        state.reserve(self.db, sid, target, state.confirmation(current, current["items"][0]))

    def test_changed_following_on_web_blocks_previous_numeric_handoff(self):
        cfg = garden.load(ROOT / "config.example.json")
        sample = garden.load(ROOT / "examples/followers.json")
        r = state.begin(self.db, sample, cfg, allow="follow", existing=True)
        item = state.find(r, "212")
        updated = dict(author=item["author"], text=item["text"], follower=True, following=True)
        later = dict(sample, items=[updated], as_of="2026-12-15T01:00:00Z")
        state.begin(self.db, later, cfg)
        with self.assertRaisesRegex(GardenError, "后续快照"):
            state.reserve(self.db, r["session"], "212", state.confirmation(r, item))

    def test_reopen_partial_scan_preserves_ids_and_folded_count(self):
        report = self.prepare(self.example)["coverage"]
        self.assertEqual((report["duplicates"], report["unexpanded"]), (1, 2))
        self.db.close()
        self.db = state.connect(self.home)
        self.addCleanup(self.db.close)
        later = dict(self.one, as_of="2026-12-15T12:00:00Z", source="mentions", items=[])
        self.assertEqual(self.prepare(later)["coverage"]["unexpanded"], 2)
        data = self.read()
        self.assertEqual([(p["id"], p["status"]) for p in data["pending"]],
                         [("3011", "open"), ("3015", "review")])
        self.assertFalse(self.read("other")["pending"])
        self.assertFalse(self.read(demo=False)["pending"])
        self.assertNotIn("code_bun", str(data))
        self.assertNotIn("文件名", str(data))
        self.prepare(dict(later, source="collapsed", root_id="3010", complete=True))
        self.assertEqual(self.read()["coverage"]["unexpanded"], 0)
        self.prepare(self.example)
        self.assertEqual(self.read()["as_of"], "2026-12-15T12:00:00+00:00")

    def test_conflict_or_uncertainty_cannot_be_promoted_by_order(self):
        for i, variation in enumerate((dict(author="other"), dict(user_id="500"),
                                      dict(text="内容冲突"), dict(root_id="3080"),
                                      dict(parent_id=None), dict(context=""),
                                      dict(replied=None), dict(needs_review=True))):
            for order in (False, True):
                row = dict(self.row, id=str(400 + 2*i + int(order)))
                pair = [row, dict(row, **variation)]
                if order:
                    pair.reverse()
                with self.subTest(variation=variation, reverse=order):
                    out = self.prepare(dict(self.one, items=pair))
                    self.assertTrue(out["items"][0]["needs_review"])
                    if not ("needs_review" in variation or "replied" in variation):
                        self.assertIn(row["id"], out["coverage"]["conflicts"])
                    with self.assertRaises(GardenError):
                        inbox.assert_current(self.db, self.scope, out["items"][0])

    def test_replied_opt_out_or_author_conflict_stops_an_older_handoff(self):
        for i, change in enumerate(({"replied": True}, {"opt_out": True}, {"author": "other"})):
            row = dict(self.row, id=str(610 + i))
            earlier = dict(self.one, items=[row])
            item = self.prepare(earlier)["items"][0]
            inbox.assert_current(self.db, self.scope, item)
            self.prepare(dict(earlier, items=[dict(row, **change)]))
            newer = self.prepare(earlier)["items"][0]
            self.assertTrue(newer["replied"] or newer["opt_out"] or newer["needs_review"])
            with self.assertRaises(GardenError):
                inbox.assert_current(self.db, self.scope, item)

    def test_api_answered_ids_suppress_web_candidates_and_stay_suppressed(self):
        api = dict(self.one, source="mentions", answered_ids=["3011"], items=[])
        for inputs in ((self.one, api), (api, self.one), (self.one,)):
            self.assertTrue(self.prepare(*inputs)["items"][0]["replied"])
        self.assertFalse(self.read()["pending"])

    def test_unresolved_conflict_survives_later_partial_coverage(self):
        self.prepare(dict(self.one, items=[self.row, dict(self.row, user_id="222")]))
        later = dict(self.one, as_of="2026-12-15T01:00:00Z", source="mentions", items=[])
        self.assertEqual(self.prepare(later)["coverage"]["conflicts"], ["3011"])
        check = dict(later, items=[self.row], source="recheck")
        self.assertTrue(self.prepare(check)["items"][0]["needs_review"])
        check.update(complete=True, as_of="2026-12-15T02:00:00Z")
        result = self.prepare(check)
        self.assertEqual(result["coverage"]["conflicts"], [])
        inbox.assert_current(self.db, self.scope, result["items"][0])

    def test_pending_checks_current_exclusions_and_known_actions(self):
        item = self.prepare(self.one)["items"][0]
        inbox.set_exclusions(self.db, self.scope, ["@CODE_bun"])
        self.assertFalse(self.read()["pending"])
        with self.assertRaises(GardenError):
            inbox.assert_current(self.db, self.scope, item)
        inbox.set_exclusions(self.db, self.scope, [])
        self.assertEqual(len(self.read()["pending"]), 1)
        self.db.execute("INSERT INTO hidden VALUES(?,'comment','3011',NULL)", (self.scope,))
        self.assertFalse(self.read()["pending"])
        self.db.execute("DELETE FROM hidden WHERE owner=?", (self.scope,))
        self.db.execute("""INSERT INTO actions(owner, kind, target, state)
                           VALUES(?,'comment','3011','done')""", (self.scope,))
        self.assertFalse(self.read()["pending"])

    def test_numeric_identity_enrichment_and_unknown_identity(self):
        known = dict(self.one, source="mentions")
        web = dict(self.one, source="recent", root_id="3010", items=[dict(self.row, user_id=None)])
        snapshot = self.prepare(web)
        self.assertEqual(normalize(snapshot)[2][0]["user_id"], "@code_bun")
        for inputs in ((web, known), (known, web)):
            result = self.prepare(*inputs)
            item, = normalize(result)[2]
            self.assertEqual(item["user_id"], "203")
            self.assertFalse(item["needs_review"])
            inbox.assert_current(self.db, self.scope, item)

    def test_reject_invalid_metadata_and_rollback(self):
        original = dict(self.one, account_id="23")
        for change in (dict(account_id="24"), dict(account="other"), dict(demo=False),
                       dict(demo=1), dict(complete=1), dict(as_of="2026-12-15T12:00:00"),
                       dict(source="recent", root_id="999"), dict(source="unknown"),
                       dict(source="mentions", remaining=True), dict(answered_ids=["x"]),
                       dict(source="mentions", remaining=1, complete=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.prepare(original, dict(original, **change))
        for change in (dict(account="other"), dict(demo=False), dict(mode="visits"),
                       dict(as_of="2026-12-16T12:30:00Z")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.prepare(dict(self.example, sources=[dict(self.example["sources"][0], **change)]))
        self.assertFalse(self.read()["pending"])
        self.assertIsNone(self.read()["coverage"])

    def test_visits_never_enter_inbox_or_get_merged(self):
        visits = garden.load(ROOT / "examples" / "visits.json")
        self.assertIs(inbox.prepare(self.db, visits), visits)
        batch = inbox.combine([visits, self.one, self.one])
        self.assertEqual([s["mode"] for s in batch], ["visits", "replies"])
        self.assertIs(batch[0], visits)
        self.prepare(dict(self.one, items=[dict(self.row, root_author="other")]))
        self.assertFalse(self.read()["pending"])

    def test_plan_and_inbox_commands_share_a_checkpoint_without_authority(self):
        parser = garden.parser()
        other = self.home / "duplicate.json"
        other.write_text(json.dumps(self.one), encoding="utf-8")
        result = garden.run(self.db, parser.parse_args(["plan", str(self.path), str(other), "--top", "1"]))
        source, = result["sources"]
        self.assertEqual(source["coverage"]["duplicates"], 2)
        self.assertEqual(result["enabled"], [])
        self.assertEqual([r["id"] for r in result["items"]], ["3011"])
        status = garden.run(self.db, parser.parse_args(["inbox", "garden_demo", "--demo"]))
        self.assertEqual(status["coverage"], source["coverage"])
        self.assertEqual(len(status["pending"]), 2)

    def test_answered_evidence_after_plan_invalidates_older_authorization(self):
        config = garden.load(ROOT / "config.example.json")
        before = state.begin(self.db, self.one, config, allow="comment")
        sid = before["session"]
        reviewed = state.edit(self.db, sid, [dict(id="3011", draft="谢谢提醒，我再核实一下。")])
        code = state.confirmation(reviewed, reviewed["items"][0])
        state.begin(self.db, dict(self.one, source="mentions", items=[], answered_ids=["3011"]), config)
        current = state.preview(state.with_status(self.db, state.get(self.db, sid)))
        self.assertEqual(current["items"][0]["status"], "review")
        self.assertNotIn("check", current["items"][0])
        with self.assertRaises(GardenError):
            state.reserve(self.db, sid, "3011", code)
        self.assertIsNone(self.db.execute("SELECT 1 FROM actions").fetchone())

    def test_mixed_root_authors_stay_on_review_in_both_orders(self):
        foreign = dict(self.row, root_author="other", root_id="5000", parent_id="5000")
        for pair in ([self.row, foreign], [foreign, self.row]):
            result = self.prepare(dict(self.one, items=pair))
            self.assertTrue(result["items"][0]["needs_review"])
            self.assertEqual(self.read()["pending"][0]["root_id"], "3010")


if __name__ == "__main__":
    unittest.main()
