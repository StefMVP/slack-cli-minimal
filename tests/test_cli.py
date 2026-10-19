import contextlib
import io
import json
import unittest
from unittest.mock import patch

from slack_cli_minimal import cli
from slack_cli_minimal.targets import target, timestamp


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(["--json", *args])
        return code, json.loads(output.getvalue())

    def test_read_defaults_parse_without_dates(self):
        args = cli.parser().parse_args(["search", "needle", "--channel", "C123"])
        self.assertEqual((args.oldest, args.latest, args.max_pages), ("", "", 10))

    def test_dates_filters_and_field_selection(self):
        args = cli.parser().parse_args(
            [
                "search",
                "timeout",
                "--term",
                "retry",
                "--match",
                "any",
                "--from",
                "U123",
                "--after",
                "2026-01-01",
                "--before",
                "2026-02-01",
                "--include-threads",
                "--fields",
                "ts,parent.text,url",
            ]
        )
        self.assertEqual(args.oldest, "1767225600")
        self.assertEqual(args.latest, "1769904000")
        self.assertEqual(args.from_user, "U123")
        projected = cli.project(
            {
                "ts": "1700000000.000001",
                "text": "Hidden",
                "parent": {"text": "Topic", "user": "U123"},
            },
            args.fields,
        )
        self.assertEqual(
            projected, {"ts": "1700000000.000001", "parent": {"text": "Topic"}}
        )

    def test_all_action_commands_fail_before_credentials(self):
        with patch.object(cli, "SlackReader") as reader:
            for command in (
                "post",
                "send",
                "join",
                "react",
                "edit",
                "delete",
                "upload",
                "mark-read",
            ):
                code, result = self.run_cli(command)
                self.assertEqual(code, 2)
                self.assertEqual(result["error"]["code"], "usage")
            reader.assert_not_called()

    def test_bad_field_is_a_usage_error(self):
        with patch.object(cli, "SlackReader") as reader:
            code, result = self.run_cli("search", "needle", "--fields", "misspelt")
            self.assertEqual(code, 2)
            self.assertEqual(result["error"]["code"], "usage")
            reader.assert_not_called()

    def test_slack_link_keeps_exact_reply_and_parent_timestamps(self):
        parsed = target(
            "https://example.slack.com/archives/C123/p1700000000123456?thread_ts=1699999999.654321"
        )
        self.assertEqual(parsed.channel, "C123")
        self.assertEqual(parsed.message_ts, "1700000000.123456")
        self.assertEqual(parsed.thread_ts, "1699999999.654321")

    def test_non_slack_or_malformed_link_is_rejected(self):
        for value in (
            "https://example.invalid/archives/C123/p1700000000123456",
            "http://example.slack.com/archives/C123/p1700000000123456",
            "https://example.slack.com@other.invalid/archives/C123/p1700000000123456",
            "https://example.slack.com/archives/C123/not-a-message",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                target(value)

    def test_thread_link_supplies_parent(self):
        args = cli.parser().parse_args(
            [
                "thread",
                "https://example.slack.com/archives/C123/p1700000000123456?thread_ts=1699999999.654321",
            ]
        )
        from unittest.mock import Mock

        reader = Mock()
        reader.messages.return_value = {"messages": [], "has_more": False}
        cli.read_command(args, reader)
        self.assertEqual(reader.messages.call_args.kwargs["ts"], "1699999999.654321")

    def test_poll_cursor_survives_self_filter_and_parent_is_not_repeated(self):
        args = cli.parser().parse_args(
            [
                "thread",
                "C123",
                "1700000000.000001",
                "--after",
                "1700000001",
                "--exclude-self",
            ]
        )
        from unittest.mock import Mock

        reader = Mock()
        reader.messages.return_value = {
            "messages": [
                {"ts": "1700000000.000001", "text": "Parent"},
                {"ts": "1700000002.000001", "text": "New", "bot_id": "B123"},
            ]
        }
        reader.status.return_value = {"bot_id": "B123"}
        result = cli.read_command(args, reader)
        self.assertEqual(result["messages"], [])
        self.assertEqual(result["next_oldest"], "1700000002.000001")

    def test_iso_timezone_and_permalink_timestamp_are_exact(self):
        self.assertEqual(
            timestamp("2026-01-01T01:00:00.123456+01:00"), "1767225600.123456"
        )
        self.assertEqual(timestamp("p1700000000123456"), "1700000000.123456")

    def test_empty_thread_poll_does_not_move_cursor_back_to_parent(self):
        args = cli.parser().parse_args(
            [
                "thread",
                "C123",
                "1700000000.000001",
                "--after",
                "1700000010",
            ]
        )
        from unittest.mock import Mock

        reader = Mock()
        reader.messages.return_value = {
            "messages": [{"ts": "1700000000.000001", "text": "Parent"}]
        }
        result = cli.read_command(args, reader)
        self.assertEqual(result["messages"], [])
        self.assertEqual(result["next_oldest"], "1700000010")


if __name__ == "__main__":
    unittest.main()
