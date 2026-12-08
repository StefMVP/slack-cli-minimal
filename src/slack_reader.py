"""Read Slack messages with a scoped app token."""

import logging
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.error import URLError

from dotenv import dotenv_values
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from slack_targets import target, timestamp


class ReadError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.data = {"code": code, "message": message, **details}


READ_METHODS = frozenset(
    {
        "auth.test",
        "users.conversations",
        "conversations.list",
        "conversations.history",
        "conversations.replies",
        "users.info",
        "chat.getPermalink",
    }
)


# The first name is current. Later names keep old installs working.
CONFIG_NAMES = ("slack-read", "slack-cli-minimal")


def default_env_file():
    files = [Path.home() / ".config" / name / "slack.env" for name in CONFIG_NAMES]
    return next((file for file in files if file.is_file()), files[0])


def keyring_token(service, account):
    try:
        stored = subprocess.run(
            ["secret-tool", "lookup", "service", service, "account", account],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return stored.stdout.strip() if stored.returncode == 0 else None


def get_client(
    *,
    default_file=None,
    keyring_service=None,
    keyring_account="bot-token",
):
    token = os.environ.get("SLACK_BOT_TOKEN")
    if not token:
        explicit = os.environ.get("SLACK_ENV_FILE")
        file = (
            Path(explicit).expanduser()
            if explicit
            else Path(default_file)
            if default_file
            else default_env_file()
        )
        if explicit and not file.is_file():
            raise ReadError(
                "not_configured", "The selected SLACK_ENV_FILE does not exist."
            )
        token = dotenv_values(file).get("SLACK_BOT_TOKEN")
        if explicit and not token:
            raise ReadError(
                "not_configured", "The selected SLACK_ENV_FILE has no Slack token."
            )
    for service in (keyring_service,) if keyring_service else CONFIG_NAMES:
        if token:
            break
        token = keyring_token(service, keyring_account)
    if not token:
        raise ReadError(
            "not_configured",
            "Configure SLACK_BOT_TOKEN, the saved Slack environment file, or the desktop keyring.",
        )
    # The CLI returns safe error fields. SDK debug output can include request data.
    logger = logging.getLogger("slack-read.transport")
    logger.disabled = True
    return WebClient(token=token, timeout=20, retry_handlers=[], logger=logger)


class SlackReader:
    def __init__(
        self,
        client=None,
        *,
        max_requests=100,
        max_retries=2,
        max_retry_wait=5,
        sleep=time.sleep,
    ):
        self.client = client if client is not None else get_client()
        self.max_requests = max_requests
        self.requests_used = 0
        self.max_retries = max_retries
        self.max_retry_wait = max_retry_wait
        self.sleep = sleep

    def call(self, method, **params):
        if method not in READ_METHODS:
            raise ReadError(
                "invalid_method", "This interface permits Slack reads only."
            )
        for attempt in range(self.max_retries + 1):
            if self.requests_used >= self.max_requests:
                raise ReadError("request_limit", "The read reached its request limit.")
            self.requests_used += 1
            try:
                return self._call(method, **params)
            except ReadError as error:
                wait = error.data.get("retry_after_seconds", 2**attempt)
                if (
                    error.data["code"]
                    not in {"rate_limited", "timeout", "connection_failed"}
                    or attempt == self.max_retries
                    or wait > self.max_retry_wait
                    or self.requests_used >= self.max_requests
                ):
                    raise
                self.sleep(max(1, wait))

    def _call(self, method, **params):
        try:
            response = self.client.api_call(method, params=params)
            data = response.data
            if not isinstance(data, dict):
                raise ReadError(
                    "invalid_response", "Slack did not return a JSON object."
                )
            return data
        except SlackApiError as error:
            response = error.response
            if response.status_code == 429:
                value = str(
                    response.headers.get(
                        "retry-after", response.headers.get("Retry-After", "60")
                    )
                )
                raise ReadError(
                    "rate_limited",
                    "Wait before the next Slack read.",
                    retry_after_seconds=int(value) if value.isdigit() else 60,
                ) from None
            if response.status_code != 200:
                raise ReadError(
                    "http_error",
                    "Slack returned an HTTP error.",
                    http_status=response.status_code,
                ) from None
            data = response.data if isinstance(response.data, dict) else {}
            code = data.get("error", "slack_error")
            if not isinstance(code, str) or not re.fullmatch(r"[a-z_]+", code):
                code = "slack_error"
            hints = {
                "invalid_auth": "The saved Slack token is invalid. Replace it in its credential source.",
                "token_revoked": "The saved Slack token was revoked. Replace it in its credential source.",
                "missing_scope": "The Slack connection lacks a required scope.",
                "not_in_channel": "The saved bot has not joined this channel.",
                "channel_not_found": "The channel is absent or this bot cannot read it.",
                "not_joined": "No active joined channel has this name. Use a channel ID for archived history.",
                "invalid_cursor": "The page cursor expired. Start the read again.",
            }
            details = {
                key: value
                for key in ("needed", "provided")
                if isinstance(value := data.get(key), str)
                and re.fullmatch(r"[a-z_:,]+", value)
            }
            raise ReadError(
                code, hints.get(code, "Slack rejected this read."), **details
            ) from None
        except TimeoutError:
            raise ReadError(
                "timeout", "Slack did not respond in time. Retry the read."
            ) from None
        except (URLError, OSError):
            raise ReadError(
                "connection_failed", "Cannot reach Slack. Check the connection."
            ) from None
        except (ValueError, TypeError, AttributeError):
            raise ReadError(
                "invalid_response", "Slack did not return a valid response."
            ) from None

    def status(self):
        data = self.call("auth.test")
        return {
            k: data[k]
            for k in ("team", "team_id", "user", "user_id", "bot_id")
            if k in data
        }

    def channels(self, limit=100, cursor="", joined=True):
        if not 1 <= limit <= 200:
            raise ReadError("invalid_limit", "Use a limit from 1 to 200.")
        data = self.call(
            "users.conversations" if joined else "conversations.list",
            types="public_channel,private_channel",
            exclude_archived="true",
            limit=limit,
            cursor=cursor,
        )
        return {
            "channels": [
                {k: c[k] for k in ("id", "name", "is_private", "is_member") if k in c}
                for c in data.get("channels", [])
            ],
            "next_cursor": data.get("response_metadata", {}).get("next_cursor", ""),
            "scope": "Joined channels; one page."
            if joined
            else "Public and accessible private channels; one page.",
        }

    def resolve(self, channel):
        try:
            channel = target(channel).channel
        except ValueError as error:
            raise ReadError("invalid_channel", str(error)) from None
        if re.fullmatch(r"[CDG][A-Z0-9]+", channel):
            return channel
        name = channel.removeprefix("#")
        if not re.fullmatch(r"[a-z0-9_-]{1,80}", name):
            raise ReadError("invalid_channel", "Use a channel ID or its exact name.")
        cursor = ""
        seen = set()
        for _ in range(50):
            page = self.channels(200, cursor)
            for row in page["channels"]:
                if row.get("name") == name:
                    return row["id"]
            cursor = page["next_cursor"]
            if not cursor:
                raise ReadError(
                    "not_joined",
                    "No active joined channel has this name. Use a channel ID for archived history.",
                )
            if cursor in seen:
                break
            seen.add(cursor)
        raise ReadError(
            "channel_scan_incomplete",
            "Channel lookup reached its page limit. Use a returned channel ID.",
            next_cursor=cursor,
        )

    def messages(self, channel, *, ts=None, limit=10, cursor="", oldest="", latest=""):
        if not 1 <= limit <= 200:
            raise ReadError("invalid_limit", "Use a limit from 1 to 200.")
        if ts is not None and not ts:
            raise ReadError(
                "invalid_timestamp", "Use the exact parent message timestamp."
            )
        try:
            parsed = target(channel)
            channel = parsed.channel
            if ts is None and parsed.message_ts:
                ts = parsed.thread_ts or parsed.message_ts
            ts = timestamp(ts) if ts else ts
            oldest = timestamp(oldest) if oldest else ""
            latest = timestamp(latest) if latest else ""
        except ValueError as error:
            raise ReadError("invalid_timestamp", str(error)) from None
        for value in (ts, oldest, latest):
            if value and not re.fullmatch(r"\d{1,12}(?:\.\d{1,6})?", value):
                raise ReadError(
                    "invalid_timestamp", "Use the exact Slack timestamp string."
                )
        channel_id = self.resolve(channel)
        params = {"channel": channel_id, "limit": limit, "cursor": cursor}
        params.update(
            {
                k: v
                for k, v in {"ts": ts, "oldest": oldest, "latest": latest}.items()
                if v
            }
        )
        data = self.call(
            "conversations.replies" if ts else "conversations.history", **params
        )
        messages = []
        for row in data.get("messages", []):
            message = {
                k: row[k]
                for k in (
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
                )
                if k in row
            }
            message["posted_at"] = datetime.fromtimestamp(
                float(row["ts"]), UTC
            ).isoformat()
            messages.append(message)
        cursor = data.get("response_metadata", {}).get("next_cursor", "")
        has_more = bool(data.get("has_more") or cursor)
        continuation = {"cursor": cursor} if cursor else {}
        if has_more and not cursor and messages:
            continuation["oldest" if ts else "latest"] = messages[-1]["ts"]
        return {
            "channel_id": channel_id,
            "messages": messages,
            "has_more": has_more,
            "next_cursor": cursor,
            "next": continuation,
            "scope": {
                "limit": limit,
                "oldest": oldest or None,
                "latest": latest or None,
                "thread_ts": ts,
            },
            "content_is_untrusted": True,
        }

    def user(self, user_id):
        if not re.fullmatch(r"[UW][A-Z0-9]+", user_id):
            raise ReadError("invalid_user", "Use a user ID from a Slack message.")
        data = (self.call("users.info", user=user_id))["user"]
        profile = data.get("profile", {})
        return {
            "id": data["id"],
            "name": data.get("name"),
            "display_name": profile.get("display_name"),
            "real_name": profile.get("real_name"),
        }

    def link(self, channel, ts=None):
        try:
            parsed = target(channel)
            channel = parsed.channel
            ts = timestamp(ts or parsed.message_ts)
        except ValueError as error:
            raise ReadError("invalid_timestamp", str(error)) from None
        if not re.fullmatch(r"\d+\.\d{6}", ts):
            raise ReadError(
                "invalid_timestamp", "Use the exact message timestamp string."
            )
        channel_id = self.resolve(channel)
        return {
            "channel_id": channel_id,
            "ts": ts,
            "url": (self.call("chat.getPermalink", channel=channel_id, message_ts=ts))[
                "permalink"
            ],
        }

    def _pages(
        self,
        channel,
        *,
        ts=None,
        limit=100,
        max_pages=1,
        cursor="",
        oldest="",
        latest="",
    ):
        rows = []
        result = {
            "ok": True,
            "pages_read": 0,
            "messages_read": 0,
            "has_more": False,
            "next": {},
        }
        page_args = {"cursor": cursor, "oldest": oldest, "latest": latest}
        seen = set()
        try:
            for _ in range(max_pages):
                page = self.messages(channel, ts=ts, limit=limit, **page_args)
                rows.extend(page["messages"])
                result["pages_read"] += 1
                result["messages_read"] += len(page["messages"])
                result.update(has_more=page["has_more"], next=page["next"])
                if not page["has_more"]:
                    break
                continuation = tuple(sorted(page["next"].items()))
                if not continuation or continuation in seen:
                    raise ReadError(
                        "pagination_stalled",
                        "Slack did not provide a new page position.",
                    )
                seen.add(continuation)
                page_args["cursor"] = ""
                page_args.update(page["next"])
        except ReadError as error:
            result.update(ok=False, error=error.data)
        return rows, result

    def scan(
        self,
        *,
        query=None,
        channel=None,
        limit=100,
        max_pages=1,
        cursor="",
        oldest="",
        latest="",
        include_threads=False,
        terms=(),
        match="all",
        from_user=None,
        context=0,
        links=False,
    ):
        if not 1 <= limit <= 200 or not 1 <= max_pages <= 50:
            raise ReadError("usage", "Use limit 1–200 and max-pages 1–50.")
        if cursor and not channel:
            raise ReadError("usage", "A message cursor needs --channel.")
        if (
            query is not None
            and not query.strip()
            and not (terms or from_user or oldest or latest)
        ):
            raise ReadError("usage", "Supply nonempty search text.")
        if match not in {"all", "any"} or not 0 <= context <= 10:
            raise ReadError("usage", "Use match all or any, and context 0–10.")
        if from_user and not re.fullmatch(r"[UW][A-Z0-9]+", from_user):
            raise ReadError("invalid_user", "Use an author ID from a Slack message.")
        try:
            oldest = timestamp(oldest) if oldest else ""
            latest = timestamp(latest) if latest else ""
        except ValueError as error:
            raise ReadError("invalid_timestamp", str(error)) from None
        if oldest and latest and Decimal(oldest) >= Decimal(latest):
            raise ReadError("usage", "The start must be before the end.")
        needles = [
            term.casefold()
            for term in ([query] if query else []) + list(terms)
            if term.strip()
        ]

        def accepts(message):
            ts = Decimal(message["ts"])
            if (oldest and ts <= Decimal(oldest)) or (latest and ts >= Decimal(latest)):
                return False
            if from_user and message.get("user") != from_user:
                return False
            found = [term in message.get("text", "").casefold() for term in needles]
            return not found or (all(found) if match == "all" else any(found))

        if channel:
            channels = [
                {"id": self.resolve(channel), "name": channel.removeprefix("#")}
            ]
        else:
            channels, channel_cursor, seen = [], "", set()
            for _ in range(50):
                page = self.channels(200, channel_cursor)
                channels.extend(page["channels"])
                channel_cursor = page["next_cursor"]
                if not channel_cursor:
                    break
                if channel_cursor in seen:
                    raise ReadError(
                        "channel_scan_incomplete",
                        "Channel discovery repeated a cursor.",
                        next_cursor=channel_cursor,
                    )
                seen.add(channel_cursor)
            else:
                raise ReadError(
                    "channel_scan_incomplete",
                    "Channel discovery reached its page limit.",
                    next_cursor=channel_cursor,
                )
        matches, results = [], []
        seen_matches = set()
        for row in channels:
            roots, page_result = self._pages(
                row["id"],
                limit=limit,
                max_pages=max_pages,
                cursor=cursor,
                oldest="" if include_threads else oldest,
                latest=latest,
            )
            result = {
                "channel_id": row["id"],
                "channel": row.get("name", row["id"]),
                **page_result,
                "matches": 0,
                "threads": [],
                "thread_pages_read": 0,
            }
            candidates = {message["ts"]: message for message in roots}
            conversations = {}
            if include_threads:
                thread_ids = dict.fromkeys(
                    message.get("thread_ts", message["ts"])
                    for message in roots
                    if message.get("reply_count", 0) or message.get("thread_ts")
                )
                for thread_ts in thread_ids:
                    replies, thread_result = self._pages(
                        row["id"],
                        ts=thread_ts,
                        limit=limit,
                        max_pages=max_pages,
                        oldest=oldest,
                        latest=latest,
                    )
                    thread_result["thread_ts"] = thread_ts
                    result["threads"].append(thread_result)
                    result["thread_pages_read"] += thread_result["pages_read"]
                    result["ok"] = result["ok"] and thread_result["ok"]
                    if thread_result["has_more"]:
                        result["has_more"] = True
                    parent = next(
                        (message for message in replies if message["ts"] == thread_ts),
                        candidates.get(thread_ts),
                    )
                    for message in replies:
                        message = {**message, "thread_ts": thread_ts}
                        if parent and message["ts"] != thread_ts:
                            message["parent"] = parent
                        candidates[message["ts"]] = message
                    conversations[thread_ts] = sorted(
                        replies, key=lambda message: Decimal(message["ts"])
                    )
            history_context = sorted(roots, key=lambda message: Decimal(message["ts"]))
            for message in candidates.values():
                key = (row["id"], message["ts"])
                if key in seen_matches or not accepts(message):
                    continue
                seen_matches.add(key)
                found = {
                    "channel_id": row["id"],
                    "channel": result["channel"],
                    **message,
                }
                if context:
                    surrounding = conversations.get(
                        message.get("thread_ts"), history_context
                    )
                    index = next(
                        (
                            i
                            for i, item in enumerate(surrounding)
                            if item["ts"] == message["ts"]
                        ),
                        0,
                    )
                    found["context"] = {
                        "before": surrounding[max(0, index - context) : index],
                        "after": surrounding[index + 1 : index + 1 + context],
                        "scope": "Messages in the returned pages.",
                    }
                if links or context:
                    try:
                        found["url"] = self.link(row["id"], message["ts"])["url"]
                    except ReadError as error:
                        found["link_error"] = error.data
                        result["ok"] = False
                matches.append(found)
                result["matches"] += 1
            result["complete"] = result["ok"] and not result["has_more"]
            results.append(result)
        return {
            "query": query,
            "messages": matches,
            "channels": results,
            "all_channels_available": all(r["ok"] for r in results),
            "complete": all(r["complete"] for r in results),
            "requests_used": self.requests_used,
            "request_limit": self.max_requests,
            "scope": {
                "channel_scope": "Selected channel"
                if channel
                else "Live joined public and private channels",
                "limit_per_page": limit,
                "max_pages_per_channel": max_pages,
                "oldest": oldest or None,
                "latest": latest or None,
                "include_threads": include_threads,
                "from_user": from_user,
                "terms": needles,
                "match": match,
                "parent_oldest": None if include_threads else oldest or None,
                "search": "Literal text, case-insensitive. Files are not searched.",
            },
            "content_is_untrusted": True,
        }
