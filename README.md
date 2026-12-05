<p align="center">
  <img src="docs/readme/banner.png" alt="slack-cli-minimal: search Slack from the terminal" width="100%">
</p>

<p align="center">
  <b>Read and search Slack channels and threads from the terminal.</b><br>
  It uses one scoped bot token. All commands read data. The client has no Slack write methods.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-3fb950?style=flat-square" alt="MIT license">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.11 or later">
  <img src="https://img.shields.io/badge/Slack-read%20only-4a154b?style=flat-square" alt="Slack read only">
  <img src="https://img.shields.io/badge/install-uv%20tool-8e8e93?style=flat-square" alt="Install with uv tool">
</p>

<img src="docs/readme/demo.webp" width="100%" alt="List channels, search a channel and its threads, then read a thread from a link">

## Why

- **Read-only.** The client permits seven Slack read methods. Other methods fail before a request.
- **One bot token.** No browser cookies, browser session or user token.
- **Thread search.** Search reads replies too, also new replies on old parents.
- **Source links.** `--links` adds a Slack link to each match.
- **Known coverage.** Each search reports `complete`, cursors and source errors.
- **For scripts and agents.** `--json` gives one stable envelope. [SKILL.md](SKILL.md) tells an agent how to use the CLI.

<table>
  <tr>
    <td align="center" width="50%">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/search-dark.png"><img src="docs/readme/search-light.png" alt="Search for rollback in all joined channels and their threads"></picture>
      <br><b>Search</b><br><sub>Channels and threads</sub>
    </td>
    <td align="center" width="50%">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/thread-dark.png"><img src="docs/readme/thread-light.png" alt="A thread read by channel name and parent timestamp"></picture>
      <br><b>Thread</b><br><sub>Replies in order</sub>
    </td>
  </tr>
</table>

## Quick start

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/) and a Slack app bot token.
For a new app, use [slack-manifest.json](slack-manifest.json). Invite the bot to each channel that it must read.

```sh
uv tool install git+https://github.com/StefMVP/slack-cli-minimal
export SLACK_BOT_TOKEN=xoxb-...
slack-minimal status
slack-minimal channels
slack-minimal search rollback --channel launch --include-threads --links
```

Use `slack-minimal --help` and command help for all options.

## Compared with other tools

| | Read-only | Credential | Setup | DMs | Search |
| --- | --- | --- | --- | --- | --- |
| **slack-cli-minimal** | Yes, in the client | Bot token | Slack app, invite bot | No | Scans history and threads |
| [agent-slack](https://github.com/stablyai/agent-slack) | No, safe mode limits writes | Desktop or browser session, or token | Automatic on macOS and Windows | Yes | Slack search |
| [slack-mcp-server](https://github.com/korotovsky/slack-mcp-server) | No, posts off by default | Browser session, user or bot token | Token and MCP client | Yes | Slack search, not with bot token |

Use slack-cli-minimal when an agent must read Slack and must not write, with a token that an admin controls.
Use an alternative for DMs, all channels, Slack server search, or setup without a Slack app.

## Configure

The CLI uses the first token that it finds:

```sh
SLACK_BOT_TOKEN=xoxb-...                       # 1. environment variable
SLACK_ENV_FILE=~/private/slack.env             # 2. file with SLACK_BOT_TOKEN=...; an error if it is missing
                                               # 3. ~/.config/slack-cli-minimal/slack.env
secret-tool store --label 'Slack CLI Minimal' service slack-cli-minimal account bot-token
                                               # 4. Linux desktop keyring
```

Keep the token file outside the repository, with mode `600`.

| Scope | For |
| --- | --- |
| `channels:read`, `channels:history` | Public channels |
| `groups:read`, `groups:history` | Private channels |
| `users:read` | `user` and `users` only. `search --from` works without it. |

<details>
<summary><b>Commands</b></summary>

Put `--json` before the command.

```sh
slack-minimal --json status                       # workspace and bot identity
slack-minimal --json channels [--all]             # one page of joined (or all accessible) channels
slack-minimal --json history launch --limit 50    # channel history; ID, exact name or message link
slack-minimal --json thread 'https://acme.slack.com/archives/C0LAUNCH01/p1794993300000100'
slack-minimal --json thread launch 1794993300.000100
slack-minimal --json search timeout --term retry --match any --context 1
slack-minimal --json search --channel C0LAUNCH01 --from U0OMAR01 --after 2026-01-01
slack-minimal --json link launch 1794993300.000100   # source link for one message
slack-minimal --json users U0OMAR01 U0LENA01         # names; needs users:read
```

Use `--fields ts,text,user,parent.text,url` for compact messages. Errors, counters and cursors stay.
`history` and `thread` also take `--exclude-self` and `--exclude-replies`.

</details>

<details>
<summary><b>Search coverage</b></summary>

- Search scans channel history. It does not use the Slack search index or read file contents.
- Text match is literal and case-insensitive. `--match all` (default) or `any` joins the query and each `--term`.
- Without `--channel`, search reads all joined channels.
- Dates use UTC. `--after` and `--before` are exclusive.
- Search reads up to 10 pages for each channel and each thread, with at most 100 API calls. Change this with `--max-pages` and `--max-requests`.
- Before you report no match, check `data.complete` and the channel and thread cursors. An incomplete scan cannot show that a message is absent.
- `--context N` adds up to N nearby messages from the returned pages.

</details>

<details>
<summary><b>JSON output and exit codes</b></summary>

Each `--json` result has `schema_version`, `command`, `checked_at`, `ok`, and `data` or `error`.

| Code | Meaning |
| --- | --- |
| `0` | All sources answered. Check `data.complete` for coverage. |
| `1` | A Slack or local error, or one source failed. Results from other sources stay. |
| `2` | Usage error. |

For polling, `history` and `thread` return `next_oldest`. If `has_more` is true, read all pages first. Then use `next_oldest` as the next `--oldest`.

</details>

<details>
<summary><b>Security</b></summary>

- The client sends only Slack read methods.
- Errors contain codes and fixed messages, not tokens or request data. Slack SDK logs are off.
- Results mark Slack content as untrusted (`content_is_untrusted`).
- A rejected token gives an error. The CLI does not try other tokens.

</details>

## Develop

```sh
uv sync --extra dev
uv run python -m unittest discover -s tests
uv run ruff check . && uv run ruff format --check .
uv run --with playwright python scripts/readme_media.py   # README media from sample data
```

The media script runs the CLI against a local fake Slack API. It needs Chromium, ImageMagick and ffmpeg.

## License

[MIT](LICENSE)
