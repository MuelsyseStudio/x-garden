"""Hermetic single-action tests. Never read user credentials or use the network."""

import io
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import x_action as x


class SingleActionTests(unittest.TestCase):
    def setUp(self):
        self.env = {"X_USER_TOKEN": "only-for-unit-tests"}
        self.requests = []
        self.me = dict(id="10", username="Me")
        self.user = dict(id="20", username="Friend", description="Bio",
                         connection_status=["followed_by"])
        self.post = dict(id="32", text="@me 想看看", author_id="20", conversation_id="30",
                         entities={"mentions": [dict(username="me", id="10", start=0)]},
                         referenced_tweets=[dict(type="replied_to", id="30")])
        self.root = dict(id="30", author_id="10")
        self.reply = dict(id="33", author_id="10",
                          referenced_tweets=[dict(type="replied_to", id="32")])
        self.own = dict(meta={"result_count": 0})
        self.latest = dict(id="28", author_id="10", created_at="2024-01-01T12:30:15.000Z")
        self.timeline = dict(meta={"result_count": 1}, data=[self.latest])
        self.follow = dict(following=True, pending_follow=False)
        self.comment = dict(id="32", author="friend", user_id="20", kind="comment",
                            text=self.post["text"], root_id="30", mode="replies", draft="你好！")
        self.fan = dict(id="20", author="friend", user_id="20", kind="follow",
                        text="Bio", mode="followers")
        for mock in (patch.object(x.os, "environ", self.env),
                     patch.object(x, "build_opener"), patch.object(x, "_tickets", {})):
            self.addCleanup(mock.stop)
            mock.start()
        x.build_opener.return_value.open.side_effect = self.open

    def open(self, req, timeout):
        self.requests.append(req)
        self.assertEqual(req.get_header("Authorization"), "Bearer only-for-unit-tests")
        self.assertTrue(req.full_url.startswith("https://api.x.com/2/"))
        path = urlsplit(req.full_url).path
        values = {"/2/users/me": self.me, "/2/users/20": self.user, "/2/tweets/30": self.root,
                  "/2/tweets/32": self.post, "/2/tweets/33": self.reply,
                  "/2/users/10/following": self.follow, "/2/tweets": {"id": "33"}}
        if path == "/2/users/10/tweets":
            result = self.own if "since_id" in parse_qs(urlsplit(req.full_url).query) else self.timeline
        else:
            result = {"data": values[path]}
        response = io.BytesIO(json.dumps(result).encode())
        response.status = 201 if path == "/2/tweets" else 200
        return response

    def writes(self):
        return [r for r in self.requests if r.get_method() == "POST"]

    def checked(self, item):
        plan = x.preflight("me", item)
        x.latest(plan)
        return plan

    def test_exact_reply_and_one_use(self):
        plan = self.checked(self.comment)
        self.assertNotIn(self.env["X_USER_TOKEN"], str(plan))
        self.assertFalse(self.writes())
        self.comment["draft"] = "改过的内容"
        self.assertEqual(x.submit(plan), "https://x.com/me/status/33")
        self.assertEqual(json.loads(self.writes()[0].data),
                         {"text": "你好！", "reply": {"in_reply_to_tweet_id": "32"}})
        with self.assertRaises(x.ActionError):
            x.submit(dict(plan))
        self.assertEqual(len(self.writes()), 1)

    def test_follow(self):
        plan = x.preflight("ME", self.fan)
        self.assertEqual(x.latest(plan)["account"], "me")
        self.assertFalse(self.writes())
        self.assertEqual(x.submit(plan), "https://x.com/friend")
        self.assertEqual(json.loads(self.writes()[0].data), {"target_user_id": "20"})

    def test_custom_interval_used_by_single_action(self):
        stamp = datetime(2024, 1, 1, 12, 31, 11, tzinfo=timezone.utc)
        with patch.object(x, "datetime") as clock:
            clock.now.return_value = stamp
            plan = x.preflight("me", self.fan)
            x.latest(plan, interval=70)
            with self.assertRaises(x.ActionError):
                x.submit(plan)
            self.assertFalse(self.writes())
            plan = x.preflight("me", self.fan)
            x.latest(plan, interval=45)
            self.assertEqual(x.submit(plan), "https://x.com/friend")
        self.assertEqual(len(self.writes()), 1)

    def test_only_a_real_follower_not_already_followed(self):
        for links in [None, [], ["followed_by", "following"], ["followed_by", "follow_request_sent"],
                      ["followed_by", "blocking"], ["followed_by", "muting"]]:
            self.user["connection_status"] = links
            with self.assertRaises(x.ActionError):
                x.preflight("me", self.fan)
        self.assertFalse(self.writes())

    def test_pending_follow_not_a_receipt(self):
        self.follow.update(pending_follow=True)
        with self.assertRaisesRegex(x.ActionError, "勿直接重发"):
            x.submit(self.checked(self.fan))
        self.assertEqual(len(self.writes()), 1)

    def test_reject_account_target_or_body_mismatch(self):
        for key, value in [("author", "other"), ("id", "../99"), ("user_id", "20?x"),
                           ("draft", " "), ("text", "旧文"), ("root_id", "52")]:
            with self.subTest(key=key), self.assertRaises(x.ActionError):
                x.preflight("me", {**self.comment, key: value})
        with self.assertRaises(x.ActionError):
            x.preflight("wrong", self.comment)
        self.root.update(author_id="20")
        with self.assertRaises(x.ActionError):
            x.preflight("me", self.comment)
        self.assertFalse(self.writes())

    def test_mentions_must_be_explicit(self):
        self.post.update(display_text_range=[4, 7])
        with self.assertRaises(x.ActionError):
            x.preflight("me", self.comment)
        self.post.update(entities={})
        with self.assertRaises(x.ActionError):
            x.preflight("me", self.comment)
        self.assertFalse(self.writes())

    def test_confirm_direct_parent_before_submission(self):
        with self.assertRaisesRegex(x.ActionError, "直接父楼"):
            x.preflight("me", dict(self.comment, parent_id="31"))
        self.assertTrue(x.preflight("me", dict(self.comment, parent_id="30")))
        self.assertFalse(self.writes())

    def test_friend_quote_requires_following_and_self_as_quoted_author(self):
        self.post.update(text="针对这帖", entities={}, conversation_id="32",
                         referenced_tweets=[dict(type="quoted", id="30")])
        visit = dict(self.comment, mode="visits", text=self.post["text"])
        with self.assertRaises(x.ActionError):
            x.preflight("me", visit)
        self.user.update(connection_status=["following"])
        self.root.update(author_id="45")
        with self.assertRaises(x.ActionError):
            x.preflight("me", visit)
        self.root.update(author_id="10")
        self.assertEqual(x.submit(self.checked(visit)), "https://x.com/me/status/33")

    def test_duplicate_edited_or_incomplete_timeline(self):
        self.post.update(edit_history_tweet_ids=["31", "32"])
        self.reply.update(referenced_tweets=[dict(type="replied_to", id="31")])
        self.own = dict(data=[self.reply], meta={"result_count": 1})
        with self.assertRaisesRegex(x.ActionError, "已经回复"):
            x.preflight("me", self.comment)
        self.assertEqual(parse_qs(urlsplit(self.requests[-1].full_url).query)["since_id"], ["31"])
        for bad in [{}, {"meta": {"result_count": 0, "next_token": "abc"}},
                    {"meta": {"result_count": 0}, "errors": [{"detail": "private"}]},
                    {"meta": {"result_count": 1}, "data": [dict(id="34", author_id="10")]}]:
            self.own = bad
            with self.assertRaises(x.ActionError):
                x.preflight("me", self.comment)
        self.assertFalse(self.writes())

    def test_latest_reads_all_targets_and_omits_bodies(self):
        unrelated = dict(self.latest, id="35", created_at="2024-01-01T21:31:00+08:00",
                         text="private", referenced_tweets=[dict(type="replied_to", id="1")])
        quoted = dict(self.latest, id="30", referenced_tweets=[dict(type="quoted", id="2")])
        repost = dict(self.latest, id="36", referenced_tweets=[dict(type="retweeted", id="3")])
        self.timeline = dict(meta={"result_count": 4, "next_token": "older"},
                             data=[self.latest, unrelated, quoted, repost])
        plan = x.preflight("me", self.comment)
        before = datetime.now(timezone.utc)
        count = len(self.requests)
        observation = x.latest(plan)
        self.assertEqual(len(self.requests), count + 1)
        req = self.requests[-1]
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(urlsplit(req.full_url).path, "/2/users/10/tweets")
        self.assertEqual(parse_qs(urlsplit(req.full_url).query), {
            "max_results": ["5"], "exclude": ["retweets"],
            "tweet.fields": ["author_id,created_at,referenced_tweets"],
        })
        checked = datetime.fromisoformat(observation.pop("checked_at"))
        self.assertLessEqual(before, checked)
        self.assertLessEqual(checked, datetime.now(timezone.utc))
        self.assertEqual(observation, {"account": "me", "items": [
            {"url": "https://x.com/me/status/28", "at": "2024-01-01T12:30:15+00:00"},
            {"url": "https://x.com/me/status/35", "at": "2024-01-01T13:31:00+00:00"},
            {"url": "https://x.com/me/status/30", "at": "2024-01-01T12:30:15+00:00"},
        ]})
        self.assertFalse(self.writes())

    def test_reply_during_latest_get_is_returned_for_sync_but_blocks_direct_submit(self):
        plan = x.preflight("me", self.fan)
        before = datetime(2024, 1, 1, 12, 30, 14, tzinfo=timezone.utc)
        after = before.replace(second=16)
        with patch.object(x, "datetime") as clock:
            clock.now.side_effect = [before, after]
            observation = x.latest(plan)
        self.assertEqual(observation["checked_at"], before.isoformat())
        self.assertEqual(observation["items"][0]["at"], "2024-01-01T12:30:15+00:00")
        with self.assertRaisesRegex(x.ActionError, "间隔"):
            x.submit(plan)
        self.assertFalse(self.writes())

    def test_slow_latest_get_rejects_obsolete_response_before_reserve(self):
        plan = x.preflight("me", self.fan)
        with patch.object(x.time, "monotonic", side_effect=[1, 1, 16]):
            with self.assertRaisesRegex(x.ActionError, "已过期"):
                x.latest(plan)
        with self.assertRaises(x.ActionError):
            x.submit(plan)
        self.assertFalse(self.writes())

    def test_invalid_latest_never_unlocks_submit(self):
        bad_rows = [None, dict(self.latest, author_id="20"), dict(self.latest, id="../5"),
                    dict(self.latest, created_at=None), dict(self.latest, created_at="just now"),
                    dict(self.latest, created_at="2024-01-01T12:34:56"),
                    dict(self.latest, created_at="2024-01-01T12:34Z"),
                    dict(self.latest, created_at="9999-01-01T12:34:56Z")]
        pages = [self.own, {}, dict(data=[self.latest], meta={"result_count": 2}),
                 dict(data=[self.latest], meta={"result_count": True}),
                 dict(self.timeline, errors=[{"detail": "private"}]),
                 dict(data=[dict(self.latest, referenced_posts=[dict(type="reposted", id="3")])],
                      meta={"result_count": 1})]
        pages.extend(dict(data=[self.latest, row], meta={"result_count": 2}) for row in bad_rows)
        for index, page in enumerate(pages):
            with self.subTest(index=index):
                self.timeline = page
                plan = x.preflight("me", self.fan)
                with self.assertRaises(x.ActionError):
                    x.latest(plan)
                with self.assertRaises(x.ActionError):
                    x.submit(plan)
        self.assertFalse(self.writes())

    def test_no_bypass_or_reuse_and_no_token_switch_before_latest(self):
        with self.assertRaisesRegex(x.ActionError, "最新发言"):
            x.submit(x.preflight("me", self.comment))
        plan = self.checked(self.fan)
        with self.assertRaises(x.ActionError):
            x.latest(plan)
        plan = x.preflight("me", self.fan)
        self.env["X_USER_TOKEN"] = "changed"
        count = len(self.requests)
        with self.assertRaisesRegex(x.ActionError, "授权已改变"):
            x.latest(plan)
        self.assertEqual(len(self.requests), count)
        self.assertFalse(self.writes())

    def test_latest_expires_from_get_start_and_cannot_extend_old_ticket(self):
        for start, end in [(2, 17), (50, 61)]:
            with self.subTest(start=start):
                with patch.object(x.time, "monotonic", return_value=1):
                    plan = x.preflight("me", self.fan)
                with patch.object(x.time, "monotonic", return_value=start):
                    x.latest(plan)
                with patch.object(x.time, "monotonic", return_value=end), self.assertRaises(x.ActionError):
                    x.submit(plan)
        self.assertFalse(self.writes())

    def test_latest_read_timeout_consumes_plan_and_never_retries(self):
        plan = x.preflight("me", self.comment)
        opener = x.build_opener.return_value.open
        opener.reset_mock()
        opener.side_effect = TimeoutError("private")
        for operation in (x.latest, x.latest, x.submit):
            with self.assertRaises(x.ActionError) as exc:
                operation(plan)
            self.assertNotIn("private", str(exc.exception))
        self.assertEqual(opener.call_count, 1)
        self.assertEqual(opener.call_args.args[0].get_method(), "GET")

    def test_wrong_floor_after_post_stops(self):
        self.reply.update(referenced_tweets=[dict(type="replied_to", id="30")])
        with self.assertRaisesRegex(x.ActionError, "勿直接重发"):
            x.submit(self.checked(self.comment))
        self.assertEqual(len(self.writes()), 1)

    def test_forged_expired_switched_token(self):
        with self.assertRaises(x.ActionError):
            x.submit({"ticket": "other"})
        with patch.object(x.time, "monotonic", return_value=1):
            plan = x.preflight("me", self.fan)
        with patch.object(x.time, "monotonic", return_value=62), self.assertRaises(x.ActionError):
            x.submit(plan)
        plan = self.checked(self.fan)
        self.env["X_USER_TOKEN"] = "changed"
        with self.assertRaises(x.ActionError):
            x.submit(plan)
        self.assertFalse(self.writes())

    def test_http_failure_never_leaks_or_retries(self):
        plan = self.checked(self.fan)
        self.assertIsNone(x._NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org"))
        opener = x.build_opener.return_value.open
        opener.reset_mock()
        opener.side_effect = HTTPError("redacted", 403, self.env["X_USER_TOKEN"], {}, None)
        with self.assertRaises(x.ActionError) as exc:
            x.submit(plan)
        self.assertNotIn(self.env["X_USER_TOKEN"], str(exc.exception))
        with self.assertRaises(x.ActionError):
            x.submit(plan)
        self.assertEqual(opener.call_count, 1)


if __name__ == "__main__":
    unittest.main()
