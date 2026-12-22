#!/usr/bin/env python3
"""Pages the owner on homelab-owner once per weekly Claude limit window that is 95 to 99 % used, with its reset time,
so a weekly reset is spent in time. The windows come from the file the Claude Code statusline writes (its rate_limits
object). The owner resets only weekly limits and has no Codex reset left: a 5-hour window is logged, never paged, and
Codex is not read. A window is paged once per reset: the state file keeps the resets_at last paged for each window
until it passes, and a reading pages again only when its resets_at is over DRIFT seconds later, a new window rather
than the same one reported a little differently.

Usage: usage-reset-pages.py --claude FILE --state FILE --url URL"""
import argparse
import json
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

THRESHOLD = 95.0
CEILING = 100.0
PAGED = "weekly"
DRIFT = 600
CLAUDE_WINDOWS = {"five_hour": "5-hour", "seven_day": "weekly"}


@dataclass(frozen=True)
class Window:
    product: str
    window: str
    used: float
    resets_at: int

    @property
    def slot(self) -> str:
        return f"{self.product}/{self.window}"


def window(product: str, name: str, raw: object, used_field: str) -> Window | None:
    if not isinstance(raw, dict):
        return None
    used, resets = raw.get(used_field), raw.get("resets_at")
    if not isinstance(used, (int, float)) or not isinstance(resets, (int, float)):
        return None
    return Window(product, name, float(used), int(resets))


def claude(path: Path) -> list[Window]:
    try:
        limits = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(limits, dict):
        return []
    found = (window("Claude", name, limits.get(key), "used_percentage") for key, name in CLAUDE_WINDOWS.items())
    return [w for w in found if w]


def reading(path: Path, windows: list[Window], now: int) -> str:
    """The journal line for one run: each window read with its ratio, reset time and the file's age, or why none was."""
    try:
        age = f"{max(now - int(path.stat().st_mtime), 0) // 60}m old"
    except OSError:
        return f"usage-reset-pages: no Claude reading: {path} is missing (no session's statusline has written it yet)"
    found = ", ".join(f"{w.window} {w.used:g}% resets {time.strftime('%Y-%m-%d %H:%M %Z', time.localtime(w.resets_at))}"
                      for w in windows)
    return f"usage-reset-pages: Claude {found or 'no window'} ({path.name} {age})"


def due(windows: list[Window], sent: dict[str, int], now: int) -> list[Window]:
    picked: dict[str, Window] = {}
    for w in windows:
        weekly = w.window == PAGED and THRESHOLD <= w.used < CEILING
        if weekly and w.resets_at > now and w.resets_at > sent.get(w.slot, 0) + DRIFT:
            picked.setdefault(w.slot, w)
    return list(picked.values())


def page(w: Window, now: int) -> tuple[dict[str, str], str]:
    left = max(w.resets_at - now, 0)
    at = time.strftime("%a %Y-%m-%d %H:%M %Z", time.localtime(w.resets_at))
    headers = {
        "Title": f"Reset needed: {w.product} {w.window} limit at {int(w.used)}%",
        "Priority": "high",
        "Tags": "warning",
    }
    body = (f"{w.product}'s {w.window} limit is {int(w.used)}% used and resets at {at} "
            f"(in {left // 3600}h {left % 3600 // 60}m). Use your reset now.")
    return headers, body


def publish(url: str, headers: dict[str, str], body: str) -> bool:
    request = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return 200 <= response.status < 300 and "id" in json.loads(response.read() or b"{}")
    except (OSError, ValueError):
        return False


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
    parser = argparse.ArgumentParser()
    parser.add_argument("--claude", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    now = int(time.time())
    sent = {k: v for k, v in load(args.state).items() if v > now}
    windows = claude(args.claude)
    print(reading(args.claude, windows, now))
    failed = 0
    for w in due(windows, sent, now):
        if publish(args.url, *page(w, now)):
            sent[w.slot] = w.resets_at
        else:
            failed += 1
            print(f"usage-reset-pages: publishing {w.slot} at {w.resets_at} failed; retried next run", file=sys.stderr)
    save(args.state, sent)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
