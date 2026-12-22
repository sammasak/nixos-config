#!/usr/bin/env python3
"""usage-reset-pages.py against a stub ntfy: the 95 % threshold, one page per window and reset, and a missing or empty
Claude file or Codex sessions directory."""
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

    def run_rc() -> tuple[list[tuple[str, dict[str, str], str]], int]:
        pages.clear()
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--claude", str(claude), "--codex", str(sessions),
                               "--state", str(state), "--url", url], capture_output=True, text=True, check=False)
        return list(pages), done.returncode

    def run() -> list[tuple[str, dict[str, str], str]]:
        return run_rc()[0]

    def rollout(name: str, limits: object, mtime: int) -> None:
        day = sessions / "2026" / "12" / "22"
        day.mkdir(parents=True, exist_ok=True)
        path = day / name
        path.write_text("\n".join([
            json.dumps({"type": "session_meta", "payload": {"id": "s"}}),
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
                "primary": {"used_percent": 10.0, "window_minutes": 300, "resets_at": now + 600}}}}),
            "not json",
            json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": None, "rate_limits": limits}}),
        ]) + "\n")
        os.utime(path, (mtime, mtime))

    check("no Claude file and no sessions directory: no page, exit 0", run_rc(), ([], 0))
    claude.write_text("")
    sessions.mkdir()
    check("an empty Claude file and an empty sessions directory: no page, exit 0",
          run_rc(), ([], 0))
    claude.write_text("{}")
    check("a Claude file without windows: no page", run(), [])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 100, "resets_at": now - 60}}))
    check("a window whose reset has passed does not page", run(), [])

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

    claude.write_text(json.dumps({"five_hour": {"used_percentage": 95, "resets_at": now + 3600},
                                  "seven_day": {"used_percentage": 99.4, "resets_at": now + 2 * 86400 + 11100}}))
    check("exactly 95 % pages; a higher reading of a paged window does not",
          [p[1]["Title"] for p in run()], ["Reset needed: Claude 5-hour limit at 95%"])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 96, "resets_at": now + 5 * 3600}}))
    check("a new reset of the same window pages again", [p[1]["Title"] for p in run()],
          ["Reset needed: Claude 5-hour limit at 96%"])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 97, "resets_at": now + 5 * 3600 + 60}}))
    check("the same window reported a minute later does not page again", run(), [])
    claude.write_text(json.dumps({"five_hour": {"used_percentage": 99, "resets_at": now + 9 * 3600 + 0.5}}))
    check("a float resets_at is a reading", [p[1]["Title"] for p in run()], ["Reset needed: Claude 5-hour limit at 99%"])

    rollout("old.jsonl", {"primary": {"used_percent": 99.0, "window_minutes": 300, "resets_at": now + 900}}, now - 600)
    rollout("new.jsonl", {"primary": {"used_percent": 40.0, "window_minutes": 300, "resets_at": now + 900},
                          "secondary": {"used_percent": 98.6, "window_minutes": 10080, "resets_at": now + 86400}},
            now)
    check("Codex: the newest rollout's last rate_limits, weekly at 98.6 %",
          [p[1]["Title"] for p in run()], ["Reset needed: Codex weekly limit at 98%"])
    check("Codex: no second page for the same window", run(), [])
    rollout("active.jsonl", {"primary": {"used_percent": 97.0, "resets_at": now + 4000}}, now + 10)
    idle = sessions / "2026" / "12" / "22" / "idle.jsonl"
    idle.write_text(json.dumps({"type": "session_meta", "payload": {"id": "i"}}) + "\n")
    os.utime(idle, (now + 20, now + 20))
    check("Codex: a newest rollout without rate_limits falls back to the next; primary with no window_minutes is 5-hour",
          [p[1]["Title"] for p in run()], ["Reset needed: Codex 5-hour limit at 97%"])
    rollout("both.jsonl", {"primary": {"used_percent": 96.0, "window_minutes": 10080, "resets_at": now + 3 * 86400},
                           "secondary": {"used_percent": 99.0, "window_minutes": 10080, "resets_at": now + 3 * 86400}},
            now + 30)
    check("Codex: two windows that name the same week page once", [p[1]["Title"] for p in run()],
          ["Reset needed: Codex weekly limit at 96%"])

    day = sessions / "2026" / "12" / "22"
    two = day / "two-limits.jsonl"
    two.write_text("\n".join(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
        "limit_id": limit, "primary": {"used_percent": used, "window_minutes": 300, "resets_at": now + 7000}}}})
        for limit, used in (("codex", 96.5), ("codex_other", 99.0))) + "\n")
    os.utime(two, (now + 40, now + 40))
    check("Codex: two limit_ids in one rollout, the codex reading pages, not the later other limit's",
          [p[1]["Title"] for p in run()], ["Reset needed: Codex 5-hour limit at 96%"])
    other = day / "other-only.jsonl"
    other.write_text(json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
        "limit_id": "codex_other", "secondary": {"used_percent": 99.0, "window_minutes": 10080,
                                                 "resets_at": now + 5 * 86400}}}}) + "\n")
    os.utime(other, (now + 50, now + 50))
    check("Codex: a newest rollout with only another limit_id falls back to the codex reading, no new page", run(), [])

    claude.write_text(json.dumps({"five_hour": {"used_percentage": 98, "resets_at": now + 12 * 3600}}))
    answer["status"] = 500
    sent, rc = run_rc()
    check("a refused publish exits 1", (len(sent), rc), (1, 1))
    answer["status"] = 200
    check("and the window pages on the next run", [p[1]["Title"] for p in run()],
          ["Reset needed: Claude 5-hour limit at 98%"])
    state.write_text("not json")
    sent, rc = run_rc()
    check("an unreadable state file is a fresh start, not a crash", (len(sent), rc), (2, 0))

server.shutdown()
sys.exit(1 if failures else 0)
