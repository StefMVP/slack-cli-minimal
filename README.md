# Slack CLI Minimal

Read and search Slack channels and threads with a scoped bot token.
All commands read data. The client has no Slack write methods.

## Install

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/StefMVP/slack-cli-minimal
```

## Connect

Use your existing Slack app bot token through `SLACK_BOT_TOKEN` or a private
file selected by `SLACK_ENV_FILE`. The file must contain `SLACK_BOT_TOKEN=…`.
Keep the file outside the repository, with mode `600`.

No browser cookies, browser session, or user token are needed.
The token needs `channels:read` and `channels:history` for public channels.
Private channels need `groups:read` and `groups:history`.
For a new app, use [slack-manifest.json](slack-manifest.json).
The bot must have access to each channel. User name lookup needs `users:read`;
search by author ID works without it.

The default file is `~/.config/slack-cli-minimal/slack.env`.
On Linux, the client can also read a desktop keyring entry with
`service=slack-cli-minimal account=bot-token`. An explicit token or file takes
priority. A rejected credential does not trigger an account change.

## Read and search

Put `--json` before the command.

```sh
slack-minimal --json status
slack-minimal --json channels
slack-minimal --json search timeout --channel C123 --include-threads --links
slack-minimal --json search --channel C123 --from U123 --after 2026-01-01
slack-minimal --json search timeout --term retry --match any --context 1
slack-minimal --json thread 'https://example.slack.com/archives/C123/p1700000000123456'
```

Search scans channel history. It does not use Slack's search index or read
file contents. Thread search also scans older parents to find newer replies.
Dates use UTC. Bounds are exclusive.

Search reads up to 10 pages per channel and per thread, with at most 100 API
calls. Use `--max-pages` and `--max-requests` to change these limits.
Check `data.complete` and the channel and thread cursors before reporting no
matches. Source failures keep successful results and return exit code `1`.
Context contains nearby messages from the returned pages.

Use `--fields ts,text,user,parent.text,url` for compact results. Errors,
counters and cursors stay. History and thread reads return `next_oldest` for
the next poll. If `has_more` is true, finish the current pages first.

## Check

```sh
uv sync --extra dev
uv run python -m unittest discover -s tests
uv run ruff check .
uv run ruff format --check .
```

Use `slack-minimal --help` or command help for all options.
