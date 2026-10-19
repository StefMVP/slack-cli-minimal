"""Use the real Slack SDK with fixed HTTP responses."""

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from slack_sdk import WebClient

from slack_cli_minimal.reader import ReadError, SlackReader


def message(text, ts="1700000000.000001", **fields):
    return {"ts": ts, "text": text, "user": "U123", **fields}


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.responses = []
        self.requests = []
        self.transport = patch.object(
            WebClient, "_perform_urllib_http_request_internal", side_effect=self.http
        )
        self.transport.start()
        self.addCleanup(self.transport.stop)
        self.reader = SlackReader(
            WebClient(token="fixture", retry_handlers=[], timeout=1)
        )

    def http(self, url, request):
        params = {
            key: values[0]
            for key, values in parse_qs(
                (request.data or b"").decode(), keep_blank_values=True
            ).items()
        }
        method = url.rsplit("/", 1)[-1]
        self.requests.append((method, params))
        if method == "chat.getPermalink":
            data = {
                "ok": True,
                "permalink": "https://example.slack.com/archives/C123/p1700000000000001",
            }
        else:
            data = self.responses.pop(0)
        if isinstance(data, Exception):
            raise data
        if "body" in data:
            return data
        return {
            "status": 200,
            "headers": {"content-type": "application/json"},
            "body": json.dumps(data),
        }

    def test_search_finds_reply_when_parent_does_not_match(self):
        root = message("Release notes", reply_count=1)
        reply = message("Retry the timeout", "1700000010.000001", thread_ts=root["ts"])
        self.responses = [
            {"ok": True, "messages": [root]},
            {"ok": True, "messages": [root, reply]},
        ]
        result = self.reader.scan(query="timeout", channel="C123", include_threads=True)
        self.assertEqual([row["ts"] for row in result["messages"]], [reply["ts"]])
        self.assertEqual(result["messages"][0]["parent"]["text"], root["text"])
        self.assertTrue(result["complete"])

    def test_date_filter_does_not_hide_new_reply_on_old_parent(self):
        root = message("Old topic", reply_count=1)
        reply = message("Needle", "1701000000.000001", thread_ts=root["ts"])
        self.responses = [
            {"ok": True, "messages": [root]},
            {"ok": True, "messages": [root, reply]},
        ]
        result = self.reader.scan(
            query="needle",
            channel="C123",
            include_threads=True,
            oldest="1700500000",
            latest="1702000000",
        )
        self.assertEqual(len(result["messages"]), 1)
        self.assertNotIn("oldest", self.requests[0][1])
        self.assertEqual(self.requests[1][1]["oldest"], "1700500000")

    def test_search_follows_history_and_thread_pages(self):
        root = message("Topic", reply_count=2)
        reply = message("Needle", "1700000010.000001", thread_ts=root["ts"])
        self.responses = [
            {
                "ok": True,
                "messages": [root],
                "response_metadata": {"next_cursor": "history-next"},
            },
            {"ok": True, "messages": []},
            {
                "ok": True,
                "messages": [root],
                "response_metadata": {"next_cursor": "thread-next"},
            },
            {"ok": True, "messages": [reply]},
        ]
        result = self.reader.scan(
            query="needle", channel="C123", include_threads=True, max_pages=3
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["channels"][0]["thread_pages_read"], 2)
        self.assertEqual(self.requests[-1][1]["cursor"], "thread-next")

    def test_reply_context_and_source_link(self):
        root = message("Topic", reply_count=3)
        before = message("Before", "1700000010.000001", thread_ts=root["ts"])
        hit = message("Needle", "1700000020.000001", thread_ts=root["ts"])
        after = message("After", "1700000030.000001", thread_ts=root["ts"])
        self.responses = [
            {"ok": True, "messages": [root]},
            {"ok": True, "messages": [root, before, hit, after]},
        ]
        result = self.reader.scan(
            query="needle", channel="C123", include_threads=True, context=1
        )
        found = result["messages"][0]
        self.assertEqual(found["context"]["before"][0]["text"], "Before")
        self.assertEqual(found["context"]["after"][0]["text"], "After")
        self.assertTrue(found["url"].startswith("https://example.slack.com/"))

    def test_thread_failure_keeps_matching_history(self):
        root = message("Needle", reply_count=1)
        self.responses = [
            {"ok": True, "messages": [root]},
            {"ok": False, "error": "not_in_channel"},
        ]
        result = self.reader.scan(query="needle", channel="C123", include_threads=True)
        self.assertEqual(len(result["messages"]), 1)
        self.assertFalse(result["complete"])
        self.assertFalse(result["all_channels_available"])
        self.assertEqual(
            result["channels"][0]["threads"][0]["error"]["code"], "not_in_channel"
        )

    def test_filters_use_author_and_all_or_any_terms(self):
        self.responses = [
            {
                "ok": True,
                "messages": [
                    message("Timeout: retry", user="U123"),
                    message("Timeout only", "1700000001.000001", user="U456"),
                ],
            }
        ]
        result = self.reader.scan(
            query="timeout", terms=["retry"], from_user="U123", channel="C123"
        )
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual(result["messages"][0]["user"], "U123")

    def test_budget_stops_before_next_network_request(self):
        self.reader.max_requests = 1
        self.responses = [{"ok": True, "messages": [message("Needle", reply_count=1)]}]
        result = self.reader.scan(query="needle", channel="C123", include_threads=True)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(result["complete"])
        self.assertEqual(
            result["channels"][0]["threads"][0]["error"]["code"], "request_limit"
        )

    def test_duplicate_root_and_broadcast_reply_are_returned_once(self):
        root = message("Needle root", reply_count=1)
        reply = message("Needle reply", "1700000010.000001", thread_ts=root["ts"])
        self.responses = [
            {"ok": True, "messages": [reply, root]},
            {"ok": True, "messages": [root, reply]},
        ]
        result = self.reader.scan(query="needle", channel="C123", include_threads=True)
        self.assertEqual(len(result["messages"]), 2)
        self.assertEqual(
            sum(method == "conversations.replies" for method, _ in self.requests), 1
        )

    def test_reader_rejects_write_method_without_network(self):
        with self.assertRaises(ReadError):
            self.reader.call("chat.postMessage", channel="C123", text="fixture")
        self.assertEqual(self.requests, [])

    def test_short_rate_limit_is_retried_within_budget(self):
        self.reader.sleep = lambda seconds: self.assertEqual(seconds, 1)
        self.responses = [
            {
                "status": 429,
                "headers": {"retry-after": "1"},
                "body": '{"ok":false,"error":"ratelimited"}',
            },
            {"ok": True, "messages": [message("Needle")]},
        ]
        result = self.reader.scan(query="needle", channel="C123")
        self.assertEqual(len(result["messages"]), 1)
        self.assertEqual(result["requests_used"], 2)

    def test_long_rate_limit_returns_retry_delay_without_early_retry(self):
        self.responses = [
            {
                "status": 429,
                "headers": {"retry-after": "60"},
                "body": '{"ok":false,"error":"ratelimited"}',
            },
        ]
        result = self.reader.scan(query="needle", channel="C123")
        self.assertEqual(result["channels"][0]["error"]["retry_after_seconds"], 60)
        self.assertEqual(len(self.requests), 1)

    def test_incomplete_thread_keeps_its_own_cursor(self):
        root = message("Topic", reply_count=5)
        self.responses = [
            {"ok": True, "messages": [root]},
            {
                "ok": True,
                "messages": [root],
                "response_metadata": {"next_cursor": "reply-page"},
            },
        ]
        result = self.reader.scan(
            query="needle", channel="C123", include_threads=True, max_pages=1
        )
        self.assertFalse(result["complete"])
        thread = result["channels"][0]["threads"][0]
        self.assertEqual(thread["next"], {"cursor": "reply-page"})

    def test_any_term_and_author_only_queries(self):
        self.responses = [{"ok": True, "messages": [message("Retry", user="U123")]}]
        result = self.reader.scan(
            query="timeout", terms=["retry"], match="any", channel="C123"
        )
        self.assertEqual(len(result["messages"]), 1)
        self.responses = [{"ok": True, "messages": [message("Other", user="U123")]}]
        result = self.reader.scan(query="", from_user="U123", channel="C123")
        self.assertEqual(len(result["messages"]), 1)


if __name__ == "__main__":
    unittest.main()
