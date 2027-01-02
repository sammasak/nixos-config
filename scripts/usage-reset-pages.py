#!/usr/bin/env python3
"""Pages the owner on homelab-owner once per weekly Claude limit window that is 95 to 99 % used, with its reset time,
so a weekly reset is spent in time. The windows come from the file the Claude Code statusline writes (its rate_limits
object). The owner resets only weekly limits and has no Codex reset left: a 5-hour window is logged, never paged, and
Codex is not read. A window is paged once per reset: the state file keeps the resets_at last paged for each window
until it passes, and a reading pages again only when its resets_at is over DRIFT seconds later, a new window rather
than the same one reported a little differently. Each run logs what it read, or why it read nothing. With --prom it
also writes the windows as a node-exporter textfile for the factory-limits dashboard: a window whose reading failed has
no series, never a zero. --list prints the metric names it can write."""
import argparse
import json
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from prom_textfile import label, write

THRESHOLD = 95.0
CEILING = 100.0
DRIFT = 600
LAST_RESET = 2**32
CLAUDE_WINDOWS = {"five_hour": "5-hour", "seven_day": "weekly"}
PAGED = "seven_day"
METRICS = {
    "claude_plan_reading_up": "1 when the statusline's rate-limits.json was read as a JSON object, else 0.",
    "claude_plan_reading_timestamp_seconds": "When the statusline last wrote rate-limits.json; absent when it is missing.",
    "claude_plan_used_ratio": "How much of the Claude plan's window is used, 0 to 1, as the statusline last read it.",
    "claude_plan_resets_at_timestamp_seconds": "When the Claude plan's window resets, as the statusline last read it.",
}


@dataclass(frozen=True)
class Window:
    key: str
    used: float
    resets_at: int

    @property
    def name(self) -> str:
        return CLAUDE_WINDOWS[self.key]


def number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def window(key: str, raw: object) -> Window | None:
    if not isinstance(raw, dict):
        return None
    used, resets = number(raw.get("used_percentage")), number(raw.get("resets_at"))
    if used is None or resets is None or not 0 < resets < LAST_RESET:
        return None
    return Window(key, used, int(resets))


def claude(path: Path) -> list[Window] | str:
    """The windows the statusline wrote, or why the file gave none."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return f"cannot be read ({e.strerror or e})"
    try:
        limits = json.loads(text)
    except ValueError:
        limits = None
    if not isinstance(limits, dict):
        return "is not a JSON object"
    found = (window(key, limits.get(key)) for key in CLAUDE_WINDOWS)
    return [w for w in found if w]


def local(ts: int, fmt: str = "%Y-%m-%d %H:%M %Z") -> str:
    return time.strftime(fmt, time.localtime(ts))


def reading(path: Path, windows: list[Window] | str, now: int) -> str:
    try:
        age = f"{max(now - int(path.stat().st_mtime), 0) // 60}m old"
    except OSError:
        return f"usage-reset-pages: no Claude reading: {path} is missing (no session's statusline has written it yet)"
    if isinstance(windows, str):
        return f"usage-reset-pages: no Claude reading: {path} {windows} ({age})"
    found = ", ".join(f"{w.name} {w.used:g}% resets {local(w.resets_at)}" for w in windows)
    return f"usage-reset-pages: Claude {found or 'no window'} ({path.name} {age})"


def render(path: Path, windows: list[Window] | str) -> str:
    try:
        mtime: int | None = int(path.stat().st_mtime)
    except OSError:
        mtime = None
    found = windows if isinstance(windows, list) else []
    values = {
        "claude_plan_reading_up": [f"claude_plan_reading_up {int(isinstance(windows, list))}"],
        "claude_plan_reading_timestamp_seconds": [] if mtime is None else [
            f"claude_plan_reading_timestamp_seconds {mtime}"],
        "claude_plan_used_ratio": [f'claude_plan_used_ratio{{window="{label(w.key)}"}} {w.used / 100:g}'
                                   for w in found],
        "claude_plan_resets_at_timestamp_seconds": [
            f'claude_plan_resets_at_timestamp_seconds{{window="{label(w.key)}"}} {w.resets_at}'
            for w in found],
    }
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", *values[metric]]
    return "\n".join(out) + "\n"


def due(windows: list[Window], sent: dict[str, int], now: int) -> list[Window]:
    return [w for w in windows if w.key == PAGED and THRESHOLD <= w.used < CEILING
            and w.resets_at > max(now, sent.get(w.key, 0) + DRIFT)]


def page(w: Window, now: int) -> tuple[dict[str, str], str]:
    left = max(w.resets_at - now, 0)
    at = local(w.resets_at, "%a %Y-%m-%d %H:%M %Z")
    headers = {
        "Title": f"Reset needed: Claude {w.name} limit at {int(w.used)}%",
        "Priority": "high",
        "Tags": "warning",
    }
    body = (f"Claude's {w.name} limit is {int(w.used)}% used and resets at {at} "
            f"(in {left // 3600}h {left % 3600 // 60}m). Use your reset now.")
    return headers, body


def publish(url: str, headers: dict[str, str], body: str) -> str | None:
    """None once ntfy accepted the page, else why it did not. The HTTP modules load here: most runs page nothing."""
    import http.client
    import urllib.request
    try:
        request = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=10) as response:
            reply = json.loads(response.read() or b"{}")
    except (OSError, ValueError, http.client.HTTPException) as e:
        return f"{type(e).__name__}: {e}"
    return None if isinstance(reply, dict) and "id" in reply else "no message id in ntfy's reply"


def load(path: Path) -> dict[str, int]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in state.items() if isinstance(v, int)} if isinstance(state, dict) else {}


def save(path: Path, state: dict[str, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--claude", type=Path)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--prom")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.claude or not args.state or not args.url:
        parser.error("--claude, --state and --url are required")
    now = int(time.time())
    sent = {k: v for k, v in load(args.state).items() if v > now}
    windows = claude(args.claude)
    print(reading(args.claude, windows, now))
    failed = 0
    try:
        for w in due(windows if isinstance(windows, list) else [], sent, now):
            why = publish(args.url, *page(w, now))
            if why is None:
                sent[w.key] = w.resets_at
            else:
                failed += 1
                print(f"usage-reset-pages: publishing {w.name} at {w.resets_at} failed ({why}); retried next run",
                      file=sys.stderr)
    finally:
        save(args.state, sent)
        if args.prom:
            write(args.prom, render(args.claude, windows))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
