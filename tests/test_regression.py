"""Exercise shared reads through the real SDK, replacing only HTTP responses."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from slack_sdk import WebClient

import slack_read as slack_cli
import slack_reader as slack_read


class SlackTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"SLACK_BOT_TOKEN": "test-token"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.requests = []
        self.responses = []
        self.transport = patch.object(
            WebClient, "_perform_urllib_http_request_internal", side_effect=self.http
        )
        self.transport.start()
        self.addCleanup(self.transport.stop)

    def http(self, url, request):
        params = {
            k: v[0]
            for k, v in parse_qs(
                (request.data or b"").decode(), keep_blank_values=True
            ).items()
        }
        self.requests.append((url.rsplit("/", 1)[-1], params))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if "body" in response:
            return response
        return {
            "status": 200,
            "headers": {"content-type": "application/json"},
            "body": json.dumps(response),
        }

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        reader = slack_read.SlackReader(max_retries=0)
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            patch.object(slack_cli, "SlackReader", return_value=reader),
        ):
            code = slack_cli.main(["--json", "--read-only", *args])
        return code, json.loads(out.getvalue()), err.getvalue()

    @staticmethod
    def message(text="Needle", ts="1791492673.376899"):
        return {"ts": ts, "text": text, "user": "U123"}

    def test_search_without_cache_discovers_and_reads_live_channel(self):
        self.responses = [
            {"ok": True, "channels": [{"id": "C123", "name": "work"}]},
            {"ok": True, "messages": [self.message()]},
        ]
        code, result, _ = self.cli("search", "needle", "--limit", "2")
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["messages"][0]["channel_id"], "C123")
        self.assertEqual(result["data"]["channels"][0]["messages_read"], 1)
        self.assertEqual(
            [m for m, _ in self.requests],
            ["users.conversations", "conversations.history"],
        )

    def test_exact_name_resolution_follows_empty_channel_page(self):
        self.responses = [
            {"ok": True, "channels": [], "response_metadata": {"next_cursor": "next"}},
            {"ok": True, "channels": [{"id": "C123", "name": "work"}]},
            {"ok": True, "messages": [self.message()]},
        ]
        code, result, _ = self.cli("search", "needle", "--channel", "#work")
        self.assertEqual(code, 0)
        self.assertEqual(self.requests[1][1]["cursor"], "next")
        self.assertEqual(self.requests[2][1]["channel"], "C123")
        self.assertEqual(len(result["data"]["messages"]), 1)

    def test_unknown_channel_is_error_not_no_matches(self):
        self.responses = [{"ok": True, "channels": []}]
        code, result, _ = self.cli("search", "needle", "--channel", "absent")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "not_joined")
        self.assertNotIn("data", result)

    def test_partial_search_keeps_success_and_fails_exit_status(self):
        self.responses = [
            {
                "ok": True,
                "channels": [
                    {"id": "C123", "name": "work"},
                    {"id": "C456", "name": "other"},
                ],
            },
            {"ok": True, "messages": [self.message()]},
            {"ok": False, "error": "not_in_channel"},
        ]
        code, result, _ = self.cli("search", "needle")
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["data"]["messages"]), 1)
        self.assertFalse(result["data"]["complete"])
        self.assertEqual(
            result["data"]["channels"][1]["error"]["code"], "not_in_channel"
        )

    def test_search_pages_keep_time_bounds_and_match_later_page(self):
        self.responses = [
            {
                "ok": True,
                "messages": [self.message("other")],
                "has_more": True,
                "response_metadata": {"next_cursor": "next"},
            },
            {"ok": True, "messages": [self.message()]},
        ]
        code, result, _ = self.cli(
            "search",
            "needle",
            "--channel",
            "C123",
            "--oldest",
            "1791000000",
            "--latest",
            "1792000000",
            "--max-pages",
            "2",
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.requests[1][1]["cursor"], "next")
        self.assertEqual(self.requests[1][1]["oldest"], "1791000000")
        self.assertEqual(self.requests[1][1]["latest"], "1792000000")
        self.assertEqual(result["data"]["channels"][0]["pages_read"], 2)
        self.assertEqual(len(result["data"]["messages"]), 1)

    def test_limit_preserves_continuation_and_marks_incomplete_scope(self):
        self.responses = [
            {
                "ok": True,
                "messages": [],
                "has_more": True,
                "response_metadata": {"next_cursor": "next"},
            }
        ]
        code, result, _ = self.cli(
            "search", "needle", "--channel", "C123", "--max-pages", "1"
        )
        self.assertEqual(code, 0)
        self.assertFalse(result["data"]["complete"])
        self.assertEqual(result["data"]["channels"][0]["next"], {"cursor": "next"})

    def test_repeated_message_cursor_is_reported(self):
        self.responses = [
            {
                "ok": True,
                "messages": [],
                "has_more": True,
                "response_metadata": {"next_cursor": "same"},
            }
        ] * 2
        code, result, _ = self.cli(
            "search", "needle", "--channel", "C123", "--max-pages", "3"
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            result["data"]["channels"][0]["error"]["code"], "pagination_stalled"
        )
        self.assertEqual(len(self.requests), 2)

    def test_history_and_thread_keep_exact_timestamps_and_time_pagination(self):
        for command, args, method, key in [
            ("history", ["C123"], "conversations.history", "latest"),
            (
                "thread",
                ["C123", "1791000000.000001"],
                "conversations.replies",
                "oldest",
            ),
        ]:
            with self.subTest(command=command):
                self.responses = [
                    {"ok": True, "messages": [self.message()], "has_more": True}
                ]
                code, result, _ = self.cli(command, *args)
                self.assertEqual(code, 0)
                self.assertEqual(self.requests[-1][0], method)
                self.assertEqual(result["data"]["next"], {key: "1791492673.376899"})
                self.assertEqual(
                    result["data"]["messages"][0]["ts"], "1791492673.376899"
                )

    def test_source_errors_are_safe_and_keep_retry_and_scope_fields(self):
        for response, code in [
            ({"ok": False, "error": "invalid_auth"}, "invalid_auth"),
            (
                {"ok": False, "error": "missing_scope", "needed": "groups:history"},
                "missing_scope",
            ),
            (
                {
                    "status": 429,
                    "headers": {"retry-after": "42"},
                    "body": '{"ok":false,"error":"ratelimited"}',
                },
                "rate_limited",
            ),
            ({"status": 503, "headers": {}, "body": "private response"}, "http_error"),
            (TimeoutError("private request"), "timeout"),
        ]:
            with self.subTest(code=code):
                self.responses = [response]
                exit_code, result, stderr = self.cli("status")
                self.assertEqual(exit_code, 1)
                self.assertEqual(result["error"]["code"], code)
                self.assertNotIn("private", json.dumps(result) + stderr)
                if code == "rate_limited":
                    self.assertEqual(result["error"]["retry_after_seconds"], 42)
                if code == "missing_scope":
                    self.assertEqual(result["error"]["needed"], "groups:history")

    def test_read_only_cli_rejects_writes_before_credential_or_network_access(self):
        for args in [
            ("post", "C123", "hello"),
            ("join", "C123"),
            ("join-all",),
            ("canvases", "C123", "--read"),
        ]:
            with self.subTest(args=args):
                code, result, _ = self.cli(*args)
                self.assertEqual(code, 2)
                self.assertEqual(result["error"]["code"], "usage")
        self.assertEqual(self.requests, [])

    def test_reader_rejects_write_methods_before_sdk(self):
        reader = slack_read.SlackReader()
        for method in (
            "chat.postMessage",
            "conversations.join",
            "conversations.mark",
            "https://other.example/",
        ):
            with self.assertRaises(slack_read.ReadError):
                reader.call(method)
        self.assertEqual(self.requests, [])

    def test_empty_thread_timestamp_and_bad_limits_do_not_read_history(self):
        for args in [
            ("thread", "C123", ""),
            ("history", "C123", "--limit", "0"),
            ("search", "x", "--max-pages", "0"),
        ]:
            code, result, _ = self.cli(*args)
            self.assertNotEqual(code, 0)
            self.assertFalse(result["ok"])
        self.assertEqual(self.requests, [])

    def test_explicit_credential_file_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "slack.env"
            file.write_text("SLACK_BOT_TOKEN=test-file\n")
            with patch.dict(os.environ, {"SLACK_ENV_FILE": str(file)}, clear=True):
                self.assertEqual(slack_read.get_client().token, "test-file")
                with patch.dict(os.environ, {"SLACK_BOT_TOKEN": "test-env"}):
                    self.assertEqual(slack_read.get_client().token, "test-env")
            with patch.dict(
                os.environ, {"SLACK_ENV_FILE": str(file) + ".absent"}, clear=True
            ):
                with self.assertRaises(slack_read.ReadError):
                    slack_read.get_client()

    def test_saved_file_prefers_new_name_and_falls_back_to_old_name(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            old = home / ".config/slack-cli-minimal/slack.env"
            new = home / ".config/slack-read/slack.env"
            old.parent.mkdir(parents=True)
            old.write_text("SLACK_BOT_TOKEN=test-old\n")
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(Path, "home", return_value=home),
                patch("slack_reader.keyring_token", return_value=None) as keyring,
            ):
                self.assertEqual(slack_read.default_env_file(), old)
                self.assertEqual(slack_read.get_client().token, "test-old")
                new.parent.mkdir(parents=True)
                new.write_text("SLACK_BOT_TOKEN=test-new\n")
                self.assertEqual(slack_read.default_env_file(), new)
                self.assertEqual(slack_read.get_client().token, "test-new")
            keyring.assert_not_called()

    def test_keyring_prefers_new_service_and_falls_back_to_old_service(self):
        def lookup(command, **_):
            service = command[command.index("service") + 1]
            found = {"slack-cli-minimal": "test-old-keyring"}.get(service)
            return subprocess.CompletedProcess(command, 0 if found else 1, found or "")

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {}, clear=True),
            patch.object(Path, "home", return_value=Path(folder)),
            patch("slack_reader.subprocess.run", side_effect=lookup) as run,
        ):
            self.assertEqual(slack_read.get_client().token, "test-old-keyring")
        services = [call.args[0][3] for call in run.call_args_list]
        self.assertEqual(services, ["slack-read", "slack-cli-minimal"])

    def test_old_module_name_still_imports(self):
        import slack_minimal

        self.assertIs(slack_minimal.main, slack_cli.main)
        self.assertIs(slack_minimal.parser, slack_cli.parser)
        self.assertEqual(slack_minimal.parser().prog, "slack-read")


if __name__ == "__main__":
    unittest.main()
