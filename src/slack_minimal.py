"""Read and search Slack from the terminal."""

import argparse
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from importlib.metadata import version

from slack_reader import ReadError, SlackReader
from slack_targets import target, timestamp

READ_COMMANDS = frozenset(
    {
        "status",
        "channels",
        "history",
        "thread",
        "search",
        "scan",
        "user",
        "users",
        "link",
    }
)
MESSAGE_FIELDS = frozenset(
    {
        "ts",
        "text",
        "user",
        "bot_id",
        "subtype",
        "thread_ts",
        "reply_count",
        "latest_reply",
        "files",
        "attachments",
        "blocks",
        "reactions",
        "posted_at",
        "channel_id",
        "channel",
        "parent",
        "context",
        "url",
        "link_error",
    }
)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ReadError("usage", message)


def number(value, lower, upper):
    try:
        result = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a whole number.") from None
    if not lower <= result <= upper:
        raise argparse.ArgumentTypeError(f"Use a number from {lower} to {upper}.")
    return result


def limit(value):
    return number(value, 1, 200)


def page_limit(value):
    return number(value, 1, 50)


def fields(value):
    paths = value.split(",")
    if any(
        not part
        or part.split(".")[0] not in MESSAGE_FIELDS
        or any(not name.isidentifier() for name in part.split("."))
        for part in paths
    ):
        raise argparse.ArgumentTypeError(
            "Use message field names separated by commas. See --help."
        )
    return paths


def add_read_commands(commands):
    commands.add_parser("status", help="Check the workspace and bot identity.")
    channels = commands.add_parser("channels", help="List one page of joined channels.")
    channels.add_argument(
        "--all",
        action="store_true",
        help="Include accessible channels the bot has not joined.",
    )
    channels.add_argument("--limit", type=limit, default=100)
    channels.add_argument("--cursor", default="")
    for action in ("history", "thread", "scan", "search"):
        read = commands.add_parser(
            action, help="Read message pages; search matches literal text."
        )
        if action in {"history", "thread"}:
            read.add_argument(
                "channel", help="Channel ID, exact channel name, or Slack message link."
            )
        else:
            if action == "search":
                read.add_argument(
                    "query",
                    nargs="?",
                    default="",
                    help="A literal phrase. Use --term for more phrases.",
                )
            read.add_argument(
                "--channel", help="One channel. The default is all joined channels."
            )
            read.add_argument(
                "--max-pages",
                type=page_limit,
                default=10,
                help="Most pages per channel and per thread (default: 10).",
            )
            read.add_argument(
                "--include-threads",
                action="store_true",
                help="Read replies, including replies on older parents.",
            )
            read.add_argument(
                "--from",
                dest="from_user",
                help="Match an author ID. No name lookup is needed.",
            )
            read.add_argument(
                "--term",
                action="append",
                default=[],
                help="Add a literal phrase. Can be repeated.",
            )
            read.add_argument("--match", choices=("all", "any"), default="all")
            read.add_argument(
                "--context",
                type=lambda value: number(value, 0, 10),
                default=0,
                help="Include nearby messages from the returned pages and source links.",
            )
            read.add_argument(
                "--links", action="store_true", help="Get a source link for each match."
            )
        if action == "thread":
            read.add_argument(
                "ts", nargs="?", help="Parent timestamp. A Slack link can supply it."
            )
        read.add_argument(
            "--oldest",
            "--after",
            default="",
            type=lambda value: timestamp(value) if value else "",
            help="Read after this timestamp or ISO date. Dates use UTC.",
        )
        read.add_argument(
            "--latest",
            "--before",
            default="",
            type=lambda value: timestamp(value) if value else "",
            help="Read before this timestamp or ISO date.",
        )
        read.add_argument("--cursor", default="")
        read.add_argument(
            "--limit", type=limit, default=200 if action == "search" else 100
        )
        read.add_argument(
            "--max-requests",
            type=lambda value: number(value, 1, 10000),
            default=100,
            help="Most API calls, including retries and links (default: 100).",
        )
        read.add_argument(
            "--fields",
            type=fields,
            help="Select fields such as ts,text,user,parent.text,url. Counters, cursors and errors stay.",
        )
        if action in {"history", "thread"}:
            read.add_argument(
                "--exclude-self",
                action="store_true",
                help="Drop messages from this bot. The poll cursor stays.",
            )
            read.add_argument(
                "--exclude-replies",
                action="store_true",
                help="Drop replies from channel history.",
            )
    user = commands.add_parser("user", help="Read one user ID. Requires users:read.")
    user.add_argument("user_id")
    users = commands.add_parser("users", help="Read user IDs. Requires users:read.")
    users.add_argument("user_ids", nargs="+")
    link = commands.add_parser("link", help="Get a source link for a message.")
    link.add_argument(
        "channel", help="Channel ID, exact channel name, or Slack message link."
    )
    link.add_argument("ts", nargs="?")


def parser():
    root = Parser(
        prog="slack-minimal",
        description="Read and search Slack with a scoped bot token.",
    )
    root.add_argument("--json", action="store_true", help="Return structured output.")
    root.add_argument(
        "--read-only", action="store_true", help="All commands read Slack data."
    )
    root.add_argument(
        "--version", action="version", version=version("slack-cli-minimal")
    )
    add_read_commands(root.add_subparsers(dest="command", required=True))
    return root


def project(message, paths):
    output = {}
    for path in paths:
        parts = path.split(".")
        source = message
        for part in parts:
            if not isinstance(source, dict) or part not in source:
                break
            source = source[part]
        else:
            destination = output
            for part in parts[:-1]:
                existing = destination.get(part)
                if not isinstance(existing, dict):
                    destination[part] = {}
                destination = destination[part]
            destination[parts[-1]] = source
    for name in ("link_error",):
        if name in message:
            output[name] = message[name]
    return output


def read_command(args, reader):
    reader.max_requests = getattr(args, "max_requests", 100)
    command = args.command
    if command == "status":
        return reader.status()
    if command == "channels":
        return reader.channels(args.limit, args.cursor, joined=not args.all)
    if command in {"history", "thread"}:
        ts = getattr(args, "ts", None)
        if command == "thread" and ts is None:
            parsed = target(args.channel)
            ts = parsed.thread_ts or parsed.message_ts
            if not ts:
                raise ReadError(
                    "usage", "Supply a parent timestamp or a Slack message link."
                )
        data = reader.messages(
            args.channel,
            ts=ts,
            limit=args.limit,
            cursor=args.cursor,
            oldest=args.oldest,
            latest=args.latest,
        )
        messages = data["messages"]
        positions = [message["ts"] for message in messages]
        if args.oldest:
            positions.append(args.oldest)
        data["next_oldest"] = max(positions, key=Decimal, default=None)
        if args.oldest:
            messages = [
                message
                for message in messages
                if Decimal(message["ts"]) > Decimal(args.oldest)
            ]
        if args.exclude_self:
            identity = reader.status()
            messages = [
                message
                for message in messages
                if not (
                    identity.get("user_id")
                    and message.get("user") == identity["user_id"]
                    or identity.get("bot_id")
                    and message.get("bot_id") == identity["bot_id"]
                )
            ]
        if args.exclude_replies:
            messages = [
                message
                for message in messages
                if not message.get("thread_ts") or message["thread_ts"] == message["ts"]
            ]
        data["messages"] = messages
    elif command in {"scan", "search"}:
        data = reader.scan(
            query=getattr(args, "query", None),
            channel=args.channel,
            limit=args.limit,
            max_pages=args.max_pages,
            cursor=args.cursor,
            oldest=args.oldest,
            latest=args.latest,
            include_threads=args.include_threads,
            terms=args.term,
            match=args.match,
            from_user=args.from_user,
            context=args.context,
            links=args.links,
        )
    elif command == "user":
        return reader.user(args.user_id)
    elif command == "users":
        users = []
        for user_id in args.user_ids:
            try:
                users.append({"id": user_id, "ok": True, "data": reader.user(user_id)})
            except ReadError as error:
                users.append({"id": user_id, "ok": False, "error": error.data})
        return {
            "users": users,
            "all_users_available": all(user["ok"] for user in users),
        }
    else:
        return reader.link(args.channel, args.ts)
    if getattr(args, "fields", None):
        data["messages"] = [
            project(message, args.fields) for message in data["messages"]
        ]
    return data


def print_read(command, data):
    if command == "channels":
        for row in data["channels"]:
            print(f"{row['id']}  #{row.get('name', '')}")
        if data["next_cursor"]:
            print("Next cursor: " + data["next_cursor"])
    elif "messages" in data:
        for message in data["messages"]:
            print(json.dumps(message, ensure_ascii=False))
        for row in data.get("channels", []):
            if not row["ok"] or not row["complete"]:
                print(json.dumps(row), file=sys.stderr)
        if "complete" in data:
            print("Complete: " + str(data["complete"]).lower(), file=sys.stderr)
        elif data.get("has_more"):
            print("Next: " + json.dumps(data["next"]), file=sys.stderr)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in argv
    command = None
    try:
        args = parser().parse_args(argv)
        command = args.command
        data = read_command(args, SlackReader())
        ok = data.get("all_channels_available", True) and data.get(
            "all_users_available", True
        )
        result, code = {"ok": ok, "data": data}, 0 if ok else 1
        if not json_mode:
            print_read(command, data)
            return code
    except ReadError as error:
        result = {"ok": False, "error": error.data}
        code = 2 if error.data["code"] == "usage" else 1
    except Exception as error:
        result = {
            "ok": False,
            "error": {
                "code": "local_error",
                "message": "Check local settings and the service response.",
                "type": type(error).__name__,
            },
        }
        code = 1
    if json_mode:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "command": command,
                    "checked_at": datetime.now(UTC).isoformat(),
                    **result,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(json.dumps(result["error"]), file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
