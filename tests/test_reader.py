"""Synthetic X v2 responses only. Never use local credentials or a live connection."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import x_read as xr


def user(uid, status=None):
    obj = {"id": uid, "username": "demo" + uid, "protected": False, "verified": True}
    if status is not None:
        obj["connection_status"] = status
    return obj


def tweet(pid, who, root=None, parent=None):
    obj = {"id": pid, "author_id": who, "conversation_id": root or pid, "text": "测试正文"}
    if parent:
        obj["referenced_tweets"] = [{"type": "replied_to", "id": parent}]
    return obj


def page(*data, users=(), more=False):
    result = {"data": list(data), "meta": {"result_count": len(data)}}
    if more:
        result["meta"]["next_token"] = "next"
    if users:
        result["includes"] = {"users": list(users)}
    return result


ME = {"data": user("1")}


class ReaderTests(unittest.TestCase):
    def setUp(self):
        # Fail closed if a test ever misses a mock.
        self.enter = patch.object(xr, "build_opener", side_effect=AssertionError("network"))
        self.enter.start()
        self.addCleanup(self.enter.stop)

    def test_account_and_limit_checked(self):
        with patch.object(xr, "get", return_value=ME) as get:
            for mode, n in (("replies", 4), ("followers", 1001), ("visits", 0)):
                with self.assertRaises(xr.ReadError):
                    xr.collect("demo1", mode, n)
            get.assert_not_called()
            with self.assertRaises(xr.ReadError):
                xr.collect("other", "followers", 5)
            get.assert_called_once_with("/users/me")

    def test_followers_partial_and_unknown(self):
        data = page(user("2", ["following"]), user("3", ["followed_by"]), user("4"),
                    user("5", ["follow_request_sent"]), more=True)
        with patch.object(xr, "get", side_effect=[ME, data]) as get:
            s = xr.collect("Demo1", "followers", 4)
        self.assertEqual(get.call_count, 2)
        self.assertFalse(s["complete"])
        self.assertTrue(s["warnings"])
        self.assertTrue(all(i["follower"] and i["id"] == i["user_id"] for i in s["items"]))
        self.assertEqual([True, False, None, None], [i["following"] for i in s["items"]])
        self.assertNotIn("created_at", s["items"][0])

    def test_complete_requires_valid_eof(self):
        with patch.object(xr, "get", side_effect=[ME, {"meta": {"result_count": 0}}]):
            self.assertTrue(xr.collect("demo1", "followers", 5)["complete"])
        with patch.object(xr, "get", side_effect=[ME, {"errors": [{"title": "error"}]}]):
            with self.assertRaises(xr.ReadError):
                xr.collect("demo1", "followers", 5)
        data = page(user("2", ["followed_by"]))
        data["errors"] = [{"title": "error"}]
        with patch.object(xr, "get", side_effect=[ME, data]):
            self.assertFalse(xr.collect("demo1", "followers", 5)["complete"])

    def test_visits_proves_relationship_and_excludes_replies_and_reposts(self):
        friend = user("2", ["following"])
        private = dict(user("4", ["following"]), protected=True)
        post = dict(tweet("10", "2"), note_post={"text": "长文"}, referenced_posts=[{"type": "quoted", "id": "8"}])
        repost = dict(tweet("17", "2"), referenced_tweets=[{"type": "retweeted", "id": "9"}])
        data = page(post, tweet("11", "3"), tweet("12", "4"), tweet("13", "5"), tweet("14", "1"),
                    tweet("15", "6"), tweet("16", "2", "10", "10"), repost, post,
                    users=[friend, user("3"), private, user("5", []), user("6", ["following", "muting"])])
        with patch.object(xr, "get", side_effect=[ME, data]) as get:
            result = xr.collect("demo1", "visits", 10, "post")
        self.assertEqual([i["id"] for i in result["items"]], ["10"])
        item = result["items"][0]
        self.assertEqual((item["text"], item["quoted_id"], item["following"]), ("长文", "8", True))
        self.assertTrue(item["needs_review"])
        self.assertEqual(get.call_args.args, ("/users/1/timelines/reverse_chronological",))
        self.assertIn("post.fields", get.call_args.kwargs)

    def test_only_own_threads_and_unanswered_comments(self):
        timeline = page(tweet("41", "2", "10", "10"), tweet("42", "2", "10", "41"),
                        tweet("43", "2", "12", "12"), tweet("44", "2"), tweet("45", "1", "10", "10"),
                        tweet("46", "2", "13", "13"), users=[user("2")])
        roots = page(tweet("10", "1"), tweet("12", "2"))
        sent = page(tweet("50", "1", "10", "41"))
        with patch.object(xr, "get", side_effect=[ME, timeline, roots, sent]) as get:
            s = xr.collect("demo1", "replies", 6)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ["/users/me", "/users/1/mentions", "/tweets", "/users/1/tweets"])
        self.assertEqual(get.call_args.kwargs["since_id"], "41")
        self.assertEqual([i["id"] for i in s["items"]], ["42"])
        self.assertEqual((s["source"], s["answered_ids"], s["complete"]), ("mentions", ["41"], False))
        item = s["items"][0]
        self.assertEqual((item["root_author"], item["root_id"], item["parent_id"]), ("demo1", "10", "41"))
        self.assertEqual(get.call_args_list[2].kwargs["ids"], "10,12,13")
        self.assertEqual((item["parent_author"], item["parent_text"]), ("demo2", "测试正文"))
        self.assertIs(item["replied"], False)
        self.assertFalse(item["needs_review"])
        self.assertTrue(any("归属" in w for w in s["warnings"]))

    def test_shared_parent_lookup_and_direct_reply(self):
        timeline = page(tweet("40", "2", "10", "10"), tweet("42", "2", "10", "41"),
                        tweet("43", "2", "10", "41"), users=[user("2")])
        root = dict(tweet("10", "1"), text="本人发的原文")
        parent = dict(tweet("41", "3", "10", "40"), note_tweet={"text": "另一位用户的长文"})
        for style in ("tweet", "post"):
            lookup = page(parent, root, users=[user("3")])
            with self.subTest(style=style), patch.object(xr, "get", side_effect=[ME, timeline, lookup, page()]) as get:
                result = xr.collect("demo1", "replies", 5, style)
                self.assertEqual(get.call_count, 4)
                query = get.call_args_list[2].kwargs
                self.assertEqual(query["ids"], "10,41")
                self.assertIn("author_id", query["expansions"])
                self.assertIn("protected", query["user.fields"])
                self.assertIn(style + ".fields", query)
                first, second, third = result["items"]
                self.assertEqual((first["parent_id"], first["parent_author"], first["parent_text"]),
                                 ("10", "demo1", "本人发的原文"))
                for child in (second, third):
                    self.assertEqual((child["parent_id"], child["parent_author"], child["parent_text"]),
                                     ("41", "demo3", "另一位用户的长文"))
                    self.assertIn("本人发的原文", child["context"])
                    self.assertNotIn("另一位用户的长文", child["context"])
                    self.assertFalse(child["needs_review"])

    def test_partial_mismatched_and_private_parents_are_not_copied(self):
        timeline = page(tweet("42", "2", "10", "41"), users=[user("2")])
        root = tweet("10", "1")
        parent = dict(tweet("41", "3", "10", "10"), text="受限内容")
        for label, lookup in [
                ("缺父帖", page(root)),
                ("缺作者", page(root, parent)),
                ("非公开", page(root, parent, users=[dict(user("3"), protected=True)])),
                ("屏蔽", page(root, parent, users=[user("3", ["blocked_by"])])),
                ("另一楼", page(root, dict(parent, conversation_id="90"), users=[user("3")])),
                ("循环引用", page(root, tweet("41", "3", "10", "42"), users=[user("3")])),
                ("无正文", page(root, dict(parent, text="  "), users=[user("3")])),
                ("缺少回复关系", page(root, tweet("41", "3", "10"), users=[user("3")]))]:
            with self.subTest(label=label), patch.object(xr, "get", side_effect=[ME, timeline, lookup, page()]):
                s = xr.collect("demo1", "replies", 5)
                item, = s["items"]
                self.assertTrue(item["needs_review"])
                self.assertEqual(item["parent_id"], "41")
                self.assertNotIn("parent_text", item)
                self.assertNotIn("parent_author", item)
                self.assertNotIn("受限内容", str(s))
                self.assertTrue(any("父帖" in w for w in s["warnings"]))

    def test_sensitive_material_anywhere_requires_review(self):
        for level in ("root", "parent", "child"):
            chain = {"root": tweet("10", "1"), "parent": tweet("41", "1", "10", "10"),
                     "child": tweet("42", "2", "10", "41")}
            chain[level]["attachments"] = {"media_keys": ["a"]}
            timeline = page(chain["child"], users=[user("2")])
            lookup = page(chain["root"], chain["parent"])
            with self.subTest(level=level), patch.object(xr, "get", side_effect=[ME, timeline, lookup, page()]):
                item, = xr.collect("demo1", "replies", 5)["items"]
                self.assertTrue(item["needs_review"])
                self.assertEqual(item["parent_author"], "demo1")

    def test_root_ids_have_priority_within_lookup_budget(self):
        timeline = page(*(tweet(str(40 + i), "2", str(10 + i), str(20 + i)) for i in range(5)),
                        users=[user("2")])
        lookup = page(*(tweet(str(10 + i), "1") for i in range(5)))
        with patch.object(xr, "get", side_effect=[ME, timeline, lookup, page()]) as get:
            s = xr.collect("demo1", "replies", 5)
        self.assertEqual(get.call_count, 4)
        self.assertEqual(get.call_args_list[2].kwargs["ids"], "10,11,12,13,14")
        self.assertEqual(len(s["items"]), 5)
        self.assertTrue(all(item["needs_review"] for item in s["items"]))
        self.assertTrue(any("超过读取上限" in w for w in s["warnings"]))

    def test_missing_own_reply_coverage_stays_unknown(self):
        timeline = page(tweet("41", "2", "10", "10"), users=[user("2")])
        for own in (page(tweet("80", "1"), more=True), page(tweet("81", "1", "10")),
                    {**page(), "errors": [{"title": "missing"}]}):
            with self.subTest(own=own):
                with patch.object(xr, "get", side_effect=[ME, timeline, page(tweet("10", "1")), own]):
                    s = xr.collect("demo1", "replies", 5)
                self.assertIsNone(s["items"][0]["replied"])

    def test_cli_new_file_only_and_explicit_network(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            dest = Path(folder) / "followers.json"
            args = ["followers", "--limit", "20", "--account", "@demo1", "--out", str(dest)]
            with patch.object(xr, "get", side_effect=[ME, page(user("2", ["followed_by"]))]) as get:
                self.assertEqual(xr.main(args), 1)
                get.assert_not_called()
                self.assertFalse(dest.exists())
                self.assertEqual(xr.main(args + ["--network"]), 0)
                self.assertEqual(xr.main(args + ["--network"]), 1)
                self.assertEqual(get.call_count, 2)
                self.assertEqual(json.loads(dest.read_text(encoding="utf-8"))["account"], "demo1")

    def test_get_only_fixed_host_no_redirect_or_secret_echo(self):
        with patch.object(xr.os, "environ", {"X_USER_TOKEN": "demo-secret"}), patch.object(xr, "build_opener") as opener:
            with self.assertRaises(xr.ReadError):
                xr.get("//third.example/danger")
            opener.assert_not_called()
            client = opener.return_value
            client.open.side_effect = HTTPError("https://api.x.com", 302, "demo-secret", {}, io.BytesIO())
            with self.assertRaises(xr.ReadError) as err:
                xr.get("/users/me")
            self.assertNotIn("demo-secret", str(err.exception))
            self.assertIsNone(opener.call_args.args[0].redirect_request(None, None, 302, "", {}, "https://third.example"))
            request = client.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.x.com/2/users/me")
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.unredirected_hdrs["Authorization"], "Bearer demo-secret")
            self.assertEqual(client.open.call_count, 1)


if __name__ == "__main__":
    unittest.main()
