"""Make the README media in docs/readme/ from sample data.

The real CLI reads a local fake Slack API. No request goes to Slack.
Usage: uv run --with playwright python scripts/readme_media.py
Needs Chromium (CHROMIUM, default /usr/bin/chromium), ImageMagick and ffmpeg
with libwebp.
"""

import base64
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs/readme"
TOKEN = "xoxb-sample-token"
CHANNELS = [
    {"id": "C0LAUNCH01", "name": "launch", "is_private": False, "is_member": True},
    {"id": "C0ENGOPS01", "name": "eng-ops", "is_private": False, "is_member": True},
    {"id": "C0SUPPORT1", "name": "support", "is_private": False, "is_member": True},
    {"id": "G0RELEASE1", "name": "release-team", "is_private": True, "is_member": True},
]


def ts(hour, minute):
    moment = datetime(2026, 11, 18, hour, minute, tzinfo=UTC)
    return f"{int(moment.timestamp())}.000100"


PARENT = ts(9, 15)
ROOTS = [
    {"ts": ts(11, 30), "user": "U0RAVI01", "text": "Load test passed at 3x peak."},
    {"ts": ts(10, 5), "user": "U0MAYA01", "text": "Status page copy is ready."},
    {
        "ts": PARENT,
        "user": "U0OMAR01",
        "text": "Who owns the rollback plan?",
        "thread_ts": PARENT,
        "reply_count": 3,
        "latest_reply": ts(9, 40),
    },
    {"ts": ts(9, 2), "user": "U0MAYA01", "text": "Launch is Thursday 16:00 UTC."},
]
REPLIES = [
    {"ts": ts(9, 21), "user": "U0LENA01", "text": "I do. It is one flag flip."},
    {"ts": ts(9, 24), "user": "U0OMAR01", "text": "Can we test the rollback today?"},
    {"ts": ts(9, 40), "user": "U0LENA01", "text": "Done. Rollback took 40 seconds."},
]


def permalink(channel, message_ts):
    return f"https://acme.slack.com/archives/{channel}/p{message_ts.replace('.', '')}"


def in_range(row, params):
    value = float(row["ts"])
    oldest, latest = params.get("oldest"), params.get("latest")
    return (not oldest or value > float(oldest)) and (
        not latest or value < float(latest)
    )


def answer(method, params):
    if method == "auth.test":
        return {
            "team": "Acme",
            "team_id": "T0ACME0001",
            "user": "launch-reader",
            "user_id": "U0BOT00001",
            "bot_id": "B0BOT00001",
        }
    if method == "users.conversations":
        return {"channels": CHANNELS, "response_metadata": {"next_cursor": ""}}
    if method == "conversations.history":
        rows = ROOTS if params.get("channel") == "C0LAUNCH01" else []
        return {"messages": [r for r in rows if in_range(r, params)], "has_more": False}
    if method == "conversations.replies":
        if params.get("ts") != PARENT:
            return {"ok": False, "error": "thread_not_found"}
        rows = [ROOTS[2]] + [{**r, "thread_ts": PARENT} for r in REPLIES]
        return {"messages": [r for r in rows if in_range(r, params)], "has_more": False}
    if method == "chat.getPermalink":
        return {"permalink": permalink(params["channel"], params["message_ts"])}
    return {"ok": False, "error": "unknown_method"}


class FakeSlack(BaseHTTPRequestHandler):
    def do_POST(self):
        url = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        params = {k: v[0] for k, v in {**parse_qs(url.query), **parse_qs(body)}.items()}
        if self.headers.get("authorization") != f"Bearer {TOKEN}":
            data = {"ok": False, "error": "invalid_auth"}
        else:
            data = {"ok": True, **answer(url.path.removeprefix("/api/"), params)}
        payload = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


# Runs the installed CLI entry point with the Slack client pointed at the fake API.
SHIM = """
import functools, sys
import slack_minimal, slack_reader
slack_reader.WebClient = functools.partial(slack_reader.WebClient, base_url=sys.argv[1])
sys.argv = ["slack-minimal", *sys.argv[2:]]
raise SystemExit(slack_minimal.main())
"""


def run_cli(base_url, home, args):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": home,
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONUNBUFFERED": "1",
        "SLACK_BOT_TOKEN": TOKEN,
    }
    done = subprocess.run(
        [sys.executable, "-c", SHIM, base_url, *args],
        env=env,
        cwd=home,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    if done.returncode:
        raise SystemExit(f"slack-minimal {shlex.join(args)} failed:\n{done.stdout}")
    return done.stdout.rstrip("\n")


THEMES = {
    "dark": dict(
        window="#161b22",
        bar="#1f2630",
        border="#30363d",
        text="#e6edf3",
        dim="#8b949e",
        prompt="#3fb950",
        key="#79c0ff",
        string="#a5d6ff",
        command="#ffffff",
    ),
    "light": dict(
        window="#ffffff",
        bar="#f0f2f5",
        border="#d0d7de",
        text="#1f2328",
        dim="#59636e",
        prompt="#1a7f37",
        key="#0550ae",
        string="#0a3069",
        command="#000000",
    ),
}
FONT = '"JetBrains Mono","JetBrainsMono Nerd Font","DejaVu Sans Mono",monospace'


def colour(line):
    escaped = html.escape(line, quote=False)
    if not escaped.lstrip().startswith(("{", '"', "}")):
        return escaped
    escaped = re.sub(r'"([^"]*)"(?=:)', r'<span class="k">"\1"</span>', escaped)
    return re.sub(r'(?<=: )"([^"]*)"', r'<span class="s">"\1"</span>', escaped)


def terminal(theme, blocks, *, width=1280, height=None):
    t = THEMES[theme]
    lines = []
    for command, output in blocks:
        lines.append(
            f'<span class="p">$</span> <span class="c">{html.escape(command)}</span>'
        )
        lines += [colour(line) for line in output.splitlines()] if output else []
    body = "\n".join(lines)
    fixed = f"height:{height}px;" if height else ""
    return f"""<!doctype html><meta charset="utf-8"><style>
html,body{{margin:0;background:transparent}}
.w{{width:{width}px;margin:28px;background:{t["window"]};border:1px solid {t["border"]};
border-radius:12px;overflow:hidden;box-shadow:0 12px 32px rgba(0,0,0,.18)}}
.b{{height:38px;background:{t["bar"]};border-bottom:1px solid {t["border"]};display:flex;
align-items:center;padding:0 14px;gap:8px;font:13px system-ui,sans-serif;color:{t["dim"]}}}
.d{{width:12px;height:12px;border-radius:50%}}
.t{{flex:1;text-align:center;margin-right:52px}}
.o{{{fixed}display:flex;flex-direction:column;overflow:hidden}}
pre{{margin:0;padding:18px 22px;font:14px/1.6 {FONT};color:{t["text"]};
white-space:pre-wrap;word-break:break-all}}
.p{{color:{t["prompt"]};font-weight:700}} .c{{color:{t["command"]};font-weight:600}}
.k{{color:{t["key"]}}} .s{{color:{t["string"]}}}
</style><div class="w"><div class="b"><span class="d" style="background:#ff5f57"></span>
<span class="d" style="background:#febc2e"></span><span class="d" style="background:#28c840"></span>
<span class="t">slack-minimal</span></div><div class="o"><pre>{body}</pre></div></div>"""


def banner(capture):
    image = base64.b64encode(capture.read_bytes()).decode()
    return f"""<!doctype html><meta charset="utf-8"><style>
html,body{{margin:0;width:1280px;height:560px;overflow:hidden}}
body{{background:radial-gradient(circle at 85% 10%,#1d3b2a 0,transparent 45%),
radial-gradient(circle at 0 100%,#1b2238 0,transparent 50%),#0b0d12;
font-family:Inter,system-ui,sans-serif;color:#f5f5f7;position:relative}}
.l{{position:absolute;left:80px;top:112px;width:560px}}
.n{{display:flex;align-items:center;gap:16px;font-size:26px;font-weight:600;color:#c9d1d9}}
.i{{width:44px;height:44px;border-radius:11px;background:#1f2630;display:grid;
place-items:center;font:700 24px {FONT};color:#3fb950}}
h1{{font-size:58px;line-height:1.02;letter-spacing:-2px;margin:34px 0 22px;font-weight:800}}
h1 span{{color:#3fb950}}
p{{font-size:22px;line-height:1.45;color:#9aa4b2;margin:0}}
img{{position:absolute;left:640px;top:88px;width:620px;border-radius:12px;box-shadow:0 20px 60px rgba(0,0,0,.5)}}
</style><div class="l"><div class="n"><div class="i">#</div>slack-cli-minimal</div>
<h1>Search Slack<br><span>from the terminal.</span></h1>
<p>Channels, threads and links with a scoped bot token. Read-only.</p></div>
<img src="data:image/png;base64,{image}">"""


def main():
    for tool in ("magick", "ffmpeg"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} is not installed.")
    OUT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSlack)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_port}/api/"
    link = permalink("C0LAUNCH01", PARENT)
    commands = {
        "status": ["status"],
        "channels": ["channels"],
        "search": [
            "search",
            "rollback",
            "--channel",
            "launch",
            "--include-threads",
            "--links",
            "--fields",
            "user,text,url",
        ],
        "thread": ["thread", link, "--fields", "user,text,posted_at"],
        "short": ["thread", "launch", PARENT, "--fields", "user,text"],
        "find": ["search", "rollback", "--include-threads", "--fields", "user,text"],
    }
    with tempfile.TemporaryDirectory(prefix="slack-media-") as tmp:
        tmp = Path(tmp)
        blocks = {
            name: (
                "slack-minimal " + shlex.join(args),
                run_cli(base_url, str(tmp), args),
            )
            for name, args in commands.items()
        }
        server.shutdown()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("CHROMIUM", "/usr/bin/chromium")
            )
            page = browser.new_page(
                viewport={"width": 1340, "height": 800}, device_scale_factor=2
            )

            def shot(markup, path, selector=".w"):
                page.set_content(markup)
                page.locator(selector).screenshot(path=str(path), omit_background=True)

            for theme in THEMES:
                for name, block in (("search", "find"), ("thread", "short")):
                    shot(
                        terminal(theme, [blocks[block]], width=680),
                        OUT / f"{name}-{theme}.png",
                    )
            shot(
                terminal("dark", [blocks["channels"], blocks["short"]], width=600),
                tmp / "banner-terminal.png",
            )
            page.set_viewport_size({"width": 1280, "height": 560})
            page.set_content(banner(tmp / "banner-terminal.png"))
            page.screenshot(path=str(OUT / "banner.png"))

            # Demo: type each command, then show its real output.
            demo = browser.new_page(
                viewport={"width": 1340, "height": 640}, device_scale_factor=1.5
            )
            frames, done = [], []
            index = 0

            def frame(blocks_now, repeat):
                nonlocal index
                demo.set_content(terminal("dark", blocks_now, height=380))
                path = tmp / f"f{index:04d}.png"
                demo.locator(".w").screenshot(path=str(path), omit_background=True)
                index += 1
                frames.extend([path] * repeat)

            frame([("", "")], 10)
            for name in ("channels", "search", "thread"):
                command, output = blocks[name]
                for end in range(3, len(command) + 3, 3):
                    frame(done + [(command[:end], "")], 1)
                frame(done + [(command, "")], 6)
                done.append((command, output))
                frame(done, 45 if name != "thread" else 70)
            browser.close()
        for number, path in enumerate(frames):
            os.link(path, tmp / f"d{number:05d}.png")
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-framerate",
                "20",
                "-i",
                str(tmp / "d%05d.png"),
                "-c:v",
                "libwebp_anim",
                "-quality",
                "82",
                "-loop",
                "0",
                str(OUT / "demo.webp"),
            ],
            check=True,
        )
    for path in sorted(OUT.glob("*.png")):
        subprocess.run(["magick", str(path), "-strip", str(path)], check=True)
    for path in sorted(OUT.iterdir()):
        print(f"{path.relative_to(ROOT)}  {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
