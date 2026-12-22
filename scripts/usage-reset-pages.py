#!/usr/bin/env python3
"""Pages the owner on homelab-owner once per usage-limit window that is at 95 % or more, so a limit reset is spent in
time. Claude's windows come from the file the Claude Code statusline writes (its rate_limits object), Codex's from the
last token_count event with limit_id "codex" of the newest ~/.codex/sessions rollout that has one (a model's own
bucket, such as "premium", is not the account's 5-hour or weekly window). A window is paged once per reset: the
state file keeps the resets_at last paged for each product and window until it passes, and a reading pages again only
when its resets_at is over DRIFT seconds later, a new window rather than the same one reported a little differently.

Usage: usage-reset-pages.py --claude FILE --codex DIR --state FILE --url URL"""
import argparse
import json
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

THRESHOLD = 95.0
DRIFT = 600
NEWEST_ROLLOUTS = 20
CLAUDE_WINDOWS = {"five_hour": "5-hour", "seven_day": "weekly"}
CODEX_WINDOWS = {"primary": "5-hour", "secondary": "weekly"}
CODEX_MINUTES = {300: "5-hour", 10080: "weekly"}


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


def mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def last_limits(path: Path) -> dict[str, object] | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    limits = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        payload = event.get("payload") if isinstance(event, dict) else None
        found = payload.get("rate_limits") if isinstance(payload, dict) else None
        if isinstance(found, dict) and found.get("limit_id") == "codex":
            limits = found
    return limits


def codex(sessions: Path) -> list[Window]:
    rollouts = sorted(sessions.glob("*/*/*/*.jsonl"), key=mtime, reverse=True)[:NEWEST_ROLLOUTS]
    limits = next((found for found in map(last_limits, rollouts) if found is not None), None)
    if limits is None:
        return []
    found = []
    for key, name in CODEX_WINDOWS.items():
        raw = limits.get(key)
        minutes = raw.get("window_minutes") if isinstance(raw, dict) else None
        found.append(window("Codex", CODEX_MINUTES.get(minutes, name) if isinstance(minutes, int) else name, raw,
                            "used_percent"))
    return [w for w in found if w]


def due(windows: list[Window], sent: dict[str, int], now: int) -> list[Window]:
    picked: dict[str, Window] = {}
    for w in windows:
        if w.used >= THRESHOLD and w.resets_at > now and w.resets_at > sent.get(w.slot, 0) + DRIFT:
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
    parser.add_argument("--codex", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    now = int(time.time())
    sent = {k: v for k, v in load(args.state).items() if v > now}
    failed = 0
    for w in due(claude(args.claude) + codex(args.codex), sent, now):
        if publish(args.url, *page(w, now)):
            sent[w.slot] = w.resets_at
        else:
            failed += 1
            print(f"usage-reset-pages: publishing {w.slot} at {w.resets_at} failed; retried next run", file=sys.stderr)
    save(args.state, sent)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
