<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/banner-dark.webp">
  <img src="docs/readme/banner-light.webp" width="100%" alt="A Slack channel with search hits for rollback marked and a read-only message box">
</picture>

# slack-read

Read and search Slack channels and threads from the terminal with one scoped bot token. The client has no Slack write methods.

## Why

- **Read-only.** The client permits seven Slack read methods. Other methods fail before a request.
- **One bot token.** No browser cookies, browser session or user token.
- **Thread search.** Search reads thread replies too, including new replies on old messages.
- **Source links.** `--links` adds a Slack link to each match.
- **Known coverage.** Each search reports `complete`, cursors and source errors.
- **For scripts and agents.** `--json` gives one stable envelope. [SKILL.md](SKILL.md) tells an agent how to use the CLI.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/thread-search-dark.webp">
  <img src="docs/readme/thread-search-light.webp" width="100%" alt="search rollback with --include-threads finds the word in a #launch message and in two replies of its thread. Each reply match has a source link.">
</picture>

## Quick start

You need Python 3.11 or later, [uv](https://docs.astral.sh/uv/) and a Slack app bot token.
For a new app, use [slack-manifest.json](slack-manifest.json). Invite the bot to each channel that it must read.

```sh
uv tool install git+https://github.com/StefMVP/slack-read
export SLACK_BOT_TOKEN=xoxb-...
slack-read status
slack-read channels
slack-read search rollback --channel launch --include-threads --links
```

Use `slack-read --help` and command help for all options.

## Compared with other tools

| | Read-only | Credential | Setup | DMs | Search |
| --- | --- | --- | --- | --- | --- |
| **slack-read** | Yes, in the client | Bot token | Slack app, invite bot | No | Scans history and threads |
| [agent-slack](https://github.com/stablyai/agent-slack) | No, safe mode limits writes | Desktop or browser session, or token | Automatic on macOS and Windows | Yes | Slack search |
| [slack-mcp-server](https://github.com/korotovsky/slack-mcp-server) | No, posts off by default | Browser session, user or bot token | Token and MCP client | Yes | Slack search, not with bot token |

Use slack-read when an agent must read Slack and must not write, with a token that an admin controls.
Use an alternative for DMs, all channels, Slack server search, or setup without a Slack app.

## Configure

The CLI uses the first token that it finds:

```sh
SLACK_BOT_TOKEN=xoxb-...                       # 1. environment variable
SLACK_ENV_FILE=~/private/slack.env             # 2. file with SLACK_BOT_TOKEN=...; an error if it is missing
                                               # 3. ~/.config/slack-read/slack.env
secret-tool store --label 'Slack Read' service slack-read account bot-token
                                               # 4. Linux desktop keyring
```

Keep the token file outside the repository, with mode `600`.

This project was `slack-cli-minimal`. Old installs continue to work: the CLI also reads `~/.config/slack-cli-minimal/slack.env` and the `slack-cli-minimal` keyring service, `slack-minimal` runs the same CLI, and `import slack_minimal` loads `slack_read`.

| Scope | For |
| --- | --- |
| `channels:read`, `channels:history` | Public channels |
| `groups:read`, `groups:history` | Private channels |
| `users:read` | `user` and `users` only. `search --from` works without it. |

<details>
<summary><b>Commands</b></summary>

Put `--json` before the command.

```sh
slack-read --json status                       # workspace and bot identity
slack-read --json channels [--all]             # one page of joined (or all accessible) channels
slack-read --json history launch --limit 50    # channel history; ID, exact name or message link
slack-read --json thread 'https://acme.slack.com/archives/C0LAUNCH01/p1794993300000100'
slack-read --json thread launch 1794993300.000100
slack-read --json search timeout --term retry --match any --context 1
slack-read --json search --channel C0LAUNCH01 --from U0OMAR01 --after 2026-01-01
slack-read --json link launch 1794993300.000100   # source link for one message
slack-read --json users U0OMAR01 U0LENA01         # names; needs users:read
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
```

## License

[MIT](LICENSE)
