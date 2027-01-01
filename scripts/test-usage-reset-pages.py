#!/usr/bin/env python3
"""usage-reset-pages.py against a stub ntfy: only a weekly Claude window at 95 to 99 % pages, once per reset; a 5-hour
window and a Codex-shaped file page nothing; a missing, unreadable or malformed file; the journal line of each run; a
refused, truncated or malformed ntfy reply or a bad --url keeps the state and is retried. The --prom textfile: no
window series when the reading fails, each window's ratio and reset when it holds. With lenovo's facts: its statusline
at the stable path that writes the file, and a unit that reads no Codex input and writes the textfile."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

SCRIPT = Path(__file__).with_name("usage-reset-pages.py")
Page = tuple[str, dict[str, str], str]
pages: list[Page] = []
failures = 0
REPLIES = {"ok": (200, b'{"id":"x"}', None), "refused": (500, b'{"id":"x"}', None),
           "truncated": (200, b'{"id"', 100), "not-object": (200, b"123", None)}


def check(name: str, got: object, want: object) -> None:
    global failures
    ok = got == want
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got!r}, want {want!r}"))


class Ntfy(BaseHTTPRequestHandler):
    reply = "ok"

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        pages.append((self.path, {k: self.headers[k] for k in ("Title", "Priority", "Tags")}, body))
        status, payload, length = REPLIES[self.reply]
        self.send_response(status)
        self.send_header("Content-Length", str(length or len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_: object) -> None:
        pass


class Run(NamedTuple):
    pages: list[Page]
    rc: int
    out: str
    err: str


def titles(found: list[Page]) -> list[str]:
    return [p[1]["Title"] for p in found]


server = ThreadingHTTPServer(("127.0.0.1", 0), Ntfy)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/homelab-owner"
now = int(time.time())
WEEKLY = "Reset needed: Claude weekly limit at {}%"

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    claude = root / "rate-limits.json"
    state = root / "state" / "sent.json"
    prom = root / "claude-plan.prom"

    def run(to: str = url) -> Run:
        pages.clear()
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--claude", str(claude), "--state", str(state),
                               "--url", to, "--prom", str(prom)], capture_output=True, text=True, check=False)
        return Run(list(pages), done.returncode, done.stdout, done.stderr)

    def limits(**windows: object) -> None:
        claude.write_text(json.dumps(windows))

    def series() -> list[str]:
        return [line for line in prom.read_text().splitlines() if not line.startswith("#")]

    listed = subprocess.run([sys.executable, "-I", str(SCRIPT), "--list"], capture_output=True, text=True, check=True)
    check("--list names the four claude_plan metrics", listed.stdout.split(),
          ["claude_plan_reading_up", "claude_plan_reading_timestamp_seconds", "claude_plan_used_ratio",
           "claude_plan_resets_at_timestamp_seconds"])

    r = run()
    check("no Claude file: no page, exit 0, logged as no reading", (r.pages, r.rc, r.out),
          ([], 0, f"usage-reset-pages: no Claude reading: {claude} is missing (no session's statusline has written it "
                  "yet)\n"))
    check("no Claude file: the textfile says the reading is down and has no window or timestamp", series(),
          ["claude_plan_reading_up 0"])
    for text in ("", "not json", "[1, 2]"):
        claude.write_text(text)
        r = run()
        check(f"a Claude file holding {text!r}: no page, exit 0, logged as not a JSON object",
              (r.pages, r.rc, "is not a JSON object" in r.out), ([], 0, True))
        check(f"a Claude file holding {text!r}: reading down, its mtime kept, no window series",
              series(), ["claude_plan_reading_up 0", f"claude_plan_reading_timestamp_seconds {int(claude.stat().st_mtime)}"])
    claude.unlink()
    claude.mkdir()
    r = run()
    check("a Claude path that cannot be read: no page, exit 0, logged with why",
          (r.pages, r.rc, f"{claude} cannot be read (" in r.out), ([], 0, True))
    claude.rmdir()
    claude.write_text("{}")
    r = run()
    check("a Claude file without windows: no page, logged as no window",
          (r.pages, r.out.endswith("Claude no window (rate-limits.json 0m old)\n")), ([], True))
    limits(seven_day={"used_percentage": 97, "resets_at": now - 60})
    check("a weekly window at 97 % whose reset has passed does not page", run().pages, [])
    for bad in ('{"seven_day": {"used_percentage": 97, "resets_at": Infinity}}',
                '{"seven_day": {"used_percentage": NaN, "resets_at": 1900000000}}',
                '{"seven_day": {"used_percentage": 97, "resets_at": 1e20}}',
                '{"seven_day": {"used_percentage": true, "resets_at": 1900000000}}'):
        claude.write_text(bad)
        r = run()
        check(f"{bad} is no window: no page, no crash", (r.pages, r.rc, "no window" in r.out), ([], 0, True))
        check(f"{bad}: the reading is up with no window series", [x.split(" ")[0] for x in series()],
              ["claude_plan_reading_up", "claude_plan_reading_timestamp_seconds"])

    limits(seven_day={"used_percentage": 21, "resets_at": 1798430400})
    aged = int(time.time()) - 7 * 60
    os.utime(claude, (aged, aged))
    at = time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(1798430400))
    r = run()
    check("a reading below the threshold pages nothing and is logged with its ratio, reset and age",
          (r.pages, r.out), ([], f"usage-reset-pages: Claude weekly 21% resets {at} (rate-limits.json 7m old)\n"))
    check("a weekly 21 % reading is a 0.21 ratio with its reset and the file's mtime", series(),
          ["claude_plan_reading_up 1", f"claude_plan_reading_timestamp_seconds {aged}",
           'claude_plan_used_ratio{window="seven_day"} 0.21',
           'claude_plan_resets_at_timestamp_seconds{window="seven_day"} 1798430400'])

    limits(five_hour={"used_percentage": 94.9, "resets_at": now + 3600},
           seven_day={"used_percentage": 97.2, "resets_at": now + 2 * 86400 + 3 * 3600 + 5 * 60})
    sent = run().pages
    check("both windows are written, the 5-hour one first", [x.split(" ")[0] for x in series()[2:]],
          ['claude_plan_used_ratio{window="five_hour"}', 'claude_plan_used_ratio{window="seven_day"}',
           'claude_plan_resets_at_timestamp_seconds{window="five_hour"}',
           'claude_plan_resets_at_timestamp_seconds{window="seven_day"}'])
    check("a weekly 97.2 % pages once", titles(sent), [WEEKLY.format(97)])
    check("the page goes to homelab-owner at high priority", (sent[0][0], sent[0][1]["Priority"]),
          ("/homelab-owner", "high"))
    check("the body names the reset time and asks for the reset",
          ("resets at" in sent[0][2], "(in 51h " in sent[0][2], sent[0][2].endswith("Use your reset now.")),
          (True, True, True))
    check("the same window and reset does not page again", run().pages, [])
    limits(seven_day={"used_percentage": 99.4, "resets_at": now + 2 * 86400 + 11100})
    check("a higher reading of a paged weekly window does not page again", run().pages, [])
    limits(seven_day={"used_percentage": 95, "resets_at": now + 7 * 86400})
    check("a new weekly reset at exactly 95 % pages again", titles(run().pages), [WEEKLY.format(95)])
    limits(seven_day={"used_percentage": 97, "resets_at": now + 7 * 86400 + 60})
    check("the same weekly window reported a minute later does not page again", run().pages, [])
    limits(seven_day={"used_percentage": 99.9, "resets_at": now + 8 * 86400 + 0.5})
    check("99.9 % and a float resets_at page", titles(run().pages), [WEEKLY.format(99)])
    limits(seven_day={"used_percentage": 100, "resets_at": now + 9 * 86400})
    check("a weekly window at 100 % is outside 95 to 99 % and pages nothing", run().pages, [])

    for used in (95, 99, 100):
        limits(five_hour={"used_percentage": used, "resets_at": now + 10 * 86400 + used})
        check(f"a Claude 5-hour window at {used} % pages nothing", run().pages, [])
    limits(five_hour={"used_percentage": 95, "resets_at": now + 3600})
    check("and is still logged", "Claude 5-hour 95% resets" in run().out, True)

    limits(limit_id="codex", primary={"used_percent": 95.0, "window_minutes": 300, "resets_at": now + 900},
           secondary={"used_percent": 95.0, "window_minutes": 10080, "resets_at": now + 86400})
    check("a Codex-shaped 95 % weekly and 5-hour snapshot pages nothing", run().pages, [])

    for n, reply in enumerate(("refused", "truncated", "not-object")):
        used = 96 + n
        limits(seven_day={"used_percentage": used, "resets_at": now + (11 + n) * 86400})
        Ntfy.reply = reply
        r = run()
        check(f"a {reply} ntfy reply exits 1, logs why and keeps the state file readable",
              (titles(r.pages), r.rc, "failed (" in r.err, "Traceback" in r.err, json.loads(state.read_text()) != {}),
              ([WEEKLY.format(used)], 1, True, False, True))
        check(f"a {reply} ntfy reply still writes the textfile", f'claude_plan_used_ratio{{window="seven_day"}} {used / 100:g}'
              in series(), True)
        Ntfy.reply = "ok"
        check(f"after a {reply} reply the window pages on the next run", titles(run().pages), [WEEKLY.format(used)])
    limits(seven_day={"used_percentage": 98, "resets_at": now + 19 * 86400})
    r = run("homelab-owner")
    check("a --url with no scheme is a logged failure, not a traceback",
          (r.rc, "failed (ValueError" in r.err, "Traceback" in r.err), (1, True, False))
    limits(seven_day={"used_percentage": 96, "resets_at": now + 21 * 86400})
    prom.unlink()
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--claude", str(claude), "--state", str(state),
                           "--url", url], capture_output=True, text=True, check=False)
    check("without --prom the run pages and writes no textfile", (done.returncode, prom.exists()), (0, False))
    limits(seven_day={"used_percentage": 97, "resets_at": now + 22 * 86400})
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--claude", str(claude), "--state", str(state),
                           "--url", url, "--prom", str(root / "missing" / "claude-plan.prom")],
                          capture_output=True, text=True, check=False)
    check("a textfile that cannot be written fails the run after the page is sent and its state saved",
          (done.returncode != 0, json.loads(state.read_text()).get("seven_day")), (True, now + 22 * 86400))
    check("so the next run does not page it again", run().pages, [])
    limits(seven_day={"used_percentage": 98, "resets_at": now + 19 * 86400})
    state.write_text("not json")
    r = run()
    check("an unreadable state file is a fresh start, not a crash", (titles(r.pages), r.rc), ([WEEKLY.format(98)], 0))
    state.write_text(json.dumps({"Claude/weekly": now - 60, "seven_day": now + 86400}))
    limits()
    run()
    check("an expired state entry under any key, here Claude/weekly, is dropped on the next run",
          json.loads(state.read_text()), {"seven_day": now + 86400})
    limits(seven_day={"used_percentage": 98, "resets_at": now + 20 * 86400})
    state.write_text(json.dumps({"seven_day": True}))
    r = run()
    check("a boolean in the state file does not crash the run or block a page", (titles(r.pages), r.rc),
          ([WEEKLY.format(98)], 0))

server.shutdown()
if len(sys.argv) > 1:
    facts = json.loads(Path(sys.argv[1]).read_text())
    check("lenovo's statusline is the stable ~/.claude/statusline link, so a running session reads each new generation",
          facts["statusLine"], {"type": "command", "command": f"{facts['homeDirectory']}/.claude/statusline"})
    check("lenovo's unit writes the textfile node-exporter serves", "--prom" in facts["execStart"], True)
    check("lenovo's unit reads only the Claude file: no Codex sessions argument",
          ("codex" in facts["execStart"].lower(), "--claude" in facts["execStart"]), (False, True))
    check("the linked statusline writes rate-limits.json from the rate_limits input",
          all(t in Path(facts["statuslineScript"]).read_text() for t in (".rate_limits", "rate-limits.json")), True)
sys.exit(1 if failures else 0)
