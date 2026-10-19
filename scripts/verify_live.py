"""Check reply search against a populated channel. Print counts only."""

import argparse
import json
import re
import subprocess
import sys

from slack_cli_minimal.reader import ReadError, SlackReader


def verify(channel):
    reader = SlackReader(max_requests=80, max_retries=0)
    history = reader.messages(channel, limit=100)
    parents = [
        message for message in history["messages"] if message.get("reply_count", 0)
    ]
    for parent in parents[:5]:
        thread = reader.messages(channel, ts=parent["ts"], limit=100)
        for reply in thread["messages"]:
            if reply["ts"] == parent["ts"]:
                continue
            terms = sorted(
                set(re.findall(r"[A-Za-z]{4,}", reply.get("text", ""))),
                key=len,
                reverse=True,
            )
            term = next(
                (
                    term
                    for term in terms
                    if term.casefold() not in parent.get("text", "").casefold()
                ),
                None,
            )
            if not term:
                continue
            run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "slack_cli_minimal",
                    "--json",
                    "search",
                    term,
                    "--channel",
                    channel,
                    "--limit",
                    "100",
                    "--max-pages",
                    "1",
                    "--max-requests",
                    "40",
                    "--include-threads",
                    "--context",
                    "1",
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            envelope = json.loads(run.stdout)
            if not envelope.get("ok"):
                raise ReadError(
                    "verification_failed",
                    "The installed CLI did not complete the source reads.",
                )
            result = envelope["data"]
            hit = next(
                (
                    message
                    for message in result["messages"]
                    if message["ts"] == reply["ts"]
                ),
                None,
            )
            if (
                not hit
                or not hit.get("parent")
                or not hit.get("url")
                or not hit.get("context")
            ):
                raise ReadError(
                    "verification_failed",
                    "Reply search did not return the expected context and source link.",
                )
            return {
                "reply_only_match": True,
                "parent_context": True,
                "source_link": True,
                "matches": len(result["messages"]),
                "complete": result["complete"],
                "requests_used": reader.requests_used + result["requests_used"],
            }
    raise ReadError(
        "sample_missing",
        "Select a channel with a thread that has text replies in its recent history.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.channel), indent=2))
    except ReadError as error:
        print(json.dumps({"ok": False, "error": error.data}))
        raise SystemExit(1)
