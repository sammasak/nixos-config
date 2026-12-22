#!/usr/bin/env python3
"""usage-reset-pages.py against a stub ntfy: only a weekly Claude window at 95 to 99 % pages, once per reset; a 5-hour
window and Codex limits page nothing; a missing or empty Claude file; the journal line of each run; with lenovo's facts, its statusline
at the stable path that writes the file."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).with_name("usage-reset-pages.py")
pages: list[tuple[str, dict[str, str], str]] = []
answer = {"status": 200}
failures = 0


def check(name: str, got: object, want: object) -> None:
    global failures
    ok = got == want
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got!r}, want {want!r}"))


class Ntfy(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        pages.append((self.path, {k: self.headers[k] for k in ("Title", "Priority", "Tags")}, body))
        self.send_response(answer["status"])
        self.end_headers()
        self.wfile.write(b'{"id":"x"}')

    def log_message(self, *_: object) -> None:
        pass


server = ThreadingHTTPServer(("127.0.0.1", 0), Ntfy)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/homelab-owner"
now = int(time.time())

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    claude = root / "rate-limits.json"
    sessions = root / "sessions"
    state = root / "state" / "sent.json"

    said = {"out": ""}
    titles: list[str] = []

    def run_rc() -> tuple[list[tuple[str, dict[str, str], str]], int]:
        pages.clear()
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--claude", str(claude), "--state", str(state),
                               "--url", url], capture_output=True, text=True, check=False)
        said["out"] = done.stdout
        titles.extend(p[1]["Title"] for p in pages)
        return list(pages), done.returncode

    def run() -> list[tuple[str, dict[str, str], str]]:
        return run_rc()[0]

    def rollout(name: str, limits: dict[str, object], mtime: int, last: object = None) -> None:
        day = sessions / "2026" / "12" / "22"
        day.mkdir(parents=True, exist_ok=True)
        path = day / name
        path.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {"id": "s"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
                "limit_id": "codex", "primary": {"used_percent": 10.0, "window_minutes": 300, "resets_at": now + 600}}}}),
            "not json",
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": None,
                                                         "rate_limits": {"limit_id": "codex", **limits}}}),
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": last}}),
        ]) + "\n")
        os.utime(path, (mtime, mtime))

    check("no Claude file and no sessions directory: no page, exit 0", run_rc(), ([], 0))
    check("a missing file is logged as no reading", said["out"],
          f"usage-reset-pages: no Claude reading: {claude} is missing (no session's statusline has written it yet)\n")
    claude.write_text("")
    sessions.mkdir()
    check("an empty Claude file and an empty sessions directory: no page, exit 0",
          run_rc(), ([], 0))
    claude.write_text("{}")
    check("a Claude file without windows: no page", run(), [])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 100, "resets_at": now - 60}}))
    check("a window whose reset has passed does not page", run(), [])

    claude.write_text(json.dumps({"seven_day": {"used_percentage": 21, "resets_at": 1798430400}}))
    os.utime(claude, (now - 7 * 60, now - 7 * 60))
    at = time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(1798430400))
    check("a reading below the threshold pages nothing and is logged with its ratio, reset and age",
          (run(), said["out"]), ([], f"usage-reset-pages: Claude weekly 21% resets {at} (rate-limits.json 7m old)\n"))
    claude.write_text("{}")
    run()
    check("a file with no window is logged as such", said["out"].endswith("Claude no window (rate-limits.json 0m old)\n"), True)
    claude.write_text(json.dumps({
        "five_hour": {"used_percentage": 94.9, "resets_at": now + 3600},
        "seven_day": {"used_percentage": 97.2, "resets_at": now + 2 * 86400 + 3 * 3600 + 5 * 60},
    }))
    sent = run()
    check("94.9 % is under the threshold, 97.2 % pages once",
          [p[1]["Title"] for p in sent], ["Reset needed: Claude weekly limit at 97%"])
    check("the page goes to homelab-owner at high priority", (sent[0][0], sent[0][1]["Priority"]),
          ("/homelab-owner", "high"))
    check("the body names the reset time and asks for the reset",
          ("resets at" in sent[0][2], "(in 51h " in sent[0][2], sent[0][2].endswith("Use your reset now.")),
          (True, True, True))
    check("the same window and reset does not page again", run(), [])

    claude.write_text(json.dumps({"seven_day": {"used_percentage": 99.4, "resets_at": now + 2 * 86400 + 11100}}))
    check("a higher reading of a paged weekly window does not page again", run(), [])
    claude.write_text(json.dumps({"seven_day": {"used_percentage": 95, "resets_at": now + 7 * 86400}}))
    check("a new weekly reset at exactly 95 % pages again", [p[1]["Title"] for p in run()],
          ["Reset needed: Claude weekly limit at 95%"])
    claude.write_text(json.dumps({"seven_day": {"used_percentage": 97, "resets_at": now + 7 * 86400 + 60}}))
    check("the same weekly window reported a minute later does not page again", run(), [])
    claude.write_text(json.dumps({"seven_day": {"used_percentage": 99.9, "resets_at": now + 8 * 86400 + 0.5}}))
    check("99.9 % and a float resets_at page", [p[1]["Title"] for p in run()], ["Reset needed: Claude weekly limit at 99%"])
    claude.write_text(json.dumps({"seven_day": {"used_percentage": 100, "resets_at": now + 9 * 86400}}))
    check("a weekly window at 100 % is outside 95 to 99 % and pages nothing", run(), [])

    for used in (95, 99, 100):
        claude.write_text(json.dumps({"five_hour": {"used_percentage": used, "resets_at": now + 10 * 86400 + used}}))
        check(f"a Claude 5-hour window at {used} % pages nothing", run(), [])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 95, "resets_at": now + 3600}}))
    run()
    check("and is still logged", "Claude 5-hour 95% resets" in said["out"], True)

    rollout("full.jsonl", {"primary": {"used_percent": 95.0, "window_minutes": 300, "resets_at": now + 900},
                           "secondary": {"used_percent": 95.0, "window_minutes": 10080, "resets_at": now + 86400}}, now)
    claude.write_text(json.dumps({"primary": {"used_percent": 95.0, "window_minutes": 300, "resets_at": now + 900},
                                  "secondary": {"used_percent": 95.0, "window_minutes": 10080, "resets_at": now + 86400},
                                  "limit_id": "codex"}))
    check("a Codex 95 % weekly and 5-hour snapshot pages nothing, in a rollout or in the Claude file", run(), [])
    claude.write_text(json.dumps({"seven_day": {"used_percentage": 96, "resets_at": now + 11 * 86400}}))
    check("with that Codex rollout present, a Claude weekly 96 % still pages", [p[1]["Title"] for p in run()],
          ["Reset needed: Claude weekly limit at 96%"])
    check("every page so far was a Claude weekly one", all("Claude weekly" in t for t in titles), True)

    claude.write_text(json.dumps({"seven_day": {"used_percentage": 98, "resets_at": now + 12 * 86400}}))
    answer["status"] = 500
    sent, rc = run_rc()
    check("a refused publish exits 1", (len(sent), rc), (1, 1))
    answer["status"] = 200
    check("and the window pages on the next run", [p[1]["Title"] for p in run()],
          ["Reset needed: Claude weekly limit at 98%"])
    state.write_text("not json")
    sent, rc = run_rc()
    check("an unreadable state file is a fresh start, not a crash", (len(sent), rc), (1, 0))

server.shutdown()
if len(sys.argv) > 1:
    facts = json.loads(Path(sys.argv[1]).read_text())
    check("lenovo's statusline is the stable ~/.claude/statusline link, so a running session reads each new generation",
          facts["statusLine"], {"type": "command", "command": f"{facts['homeDirectory']}/.claude/statusline"})
    check("lenovo's unit reads only the Claude file: no Codex sessions argument",
          ("codex" in facts["execStart"].lower(), "--claude" in facts["execStart"]), (False, True))
    check("the linked statusline writes rate-limits.json from the rate_limits input",
          all(t in Path(facts["statusline"]).read_text() for t in (".rate_limits", "rate-limits.json")), True)
sys.exit(1 if failures else 0)
