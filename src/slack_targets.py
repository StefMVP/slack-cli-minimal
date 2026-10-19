"""Parse Slack links and exact timestamps without network access."""

import calendar
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse


def timestamp(value):
    value = str(value)
    if re.fullmatch(r"p\d{7,18}", value):
        value = value[1:-6] + "." + value[-6:]
    if re.fullmatch(r"\d{1,12}(?:\.\d{1,6})?", value):
        return value
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        date = date.replace(tzinfo=UTC) if date.tzinfo is None else date.astimezone(UTC)
        seconds = calendar.timegm(date.utctimetuple())
        if seconds < 0:
            raise ValueError
        return str(seconds) + (f".{date.microsecond:06d}" if date.microsecond else "")
    except ValueError:
        raise ValueError(
            "Use a Slack timestamp, an ISO date, or an ISO date and time."
        ) from None


@dataclass(frozen=True)
class Target:
    channel: str
    message_ts: str = ""
    thread_ts: str = ""


def target(value):
    if "://" not in value:
        return Target(value)
    url = urlparse(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or not url.hostname.endswith(".slack.com")
        or url.username
        or url.password
        or url.port not in (None, 443)
    ):
        raise ValueError("Use an HTTPS message link on a slack.com workspace.")
    match = re.fullmatch(r"/archives/([CDG][A-Z0-9]+)/(p\d{7,18})/?", url.path)
    if not match:
        raise ValueError("Use a Slack message link with a channel ID and timestamp.")
    query = parse_qs(url.query)
    thread = timestamp(query["thread_ts"][0]) if query.get("thread_ts") else ""
    return Target(match[1], timestamp(match[2]), thread)
