#!/usr/bin/env python3
"""Herdr pane metrics: this host's own Herdr server, read once a minute with `herdr agent list` and, for each agent
not working, `herdr pane read` of its pane's last lines, as one node-exporter textfile. A pane is blocked when Herdr
says so, or when its tail shows a usage limit (Claude's limit dialog leaves the agent idle). A blocked pane's reason is
usage_limit, permission_prompt, question or other, from fixed patterns on that tail; no pane text leaves the process.
How long a pane has been blocked, or idle or done, comes from a state file keyed on the agent's state_change_seq, since
Herdr reports no timestamps: under one seq a pane has a blocked clock and an idle clock, each started by the first run
that sees the pane so (an idle pane whose tail turns to a usage limit keeps its seq), and a new seq restarts both. A run
whose `herdr agent list` fails writes up 0 and leaves the state file as it was. Each pane's series carry its workspace,
the label `herdr workspace list` gives its workspace_id, or "" when it does not name it. The state file caches the
last good workspace list; a run whose list fails writes workspaces up 0 and labels its panes from that cache, and a pane
whose workspace the cache does not name writes no series that run (an alert that excludes a workspace by its label
would page on it), its clocks kept. Each clocked pane also has a role: coordinator for a pane in the workspace labelled
coordinator, viewer for a pi agent pane titled "pi: ..." (pi-offload's pi-view), worker otherwise; the pane alerts
page for workers only. The workspace list is read only in a run with a pane not working, the only one it can label; a
run with every pane working writes no workspaces up sample and keeps the cache.

Usage: herdr-metrics.py --out FILE --state FILE [--herdr BIN]
       herdr-metrics.py --list   (the metric names it can emit, one per line)"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

METRICS = {
    "herdr_server_up": "1 when this host's Herdr server answered `herdr agent list`, else 0.",
    "herdr_workspaces_up": "1 when this run's `herdr workspace list` answered with a workspace list, else 0; absent when every pane works.",
    "herdr_panes": "Herdr agent panes on this host by harness, Herdr status and, for a blocked pane, its reason.",
    "herdr_pane_blocked_seconds": "Seconds a pane has been blocked, counted from the first run that saw it blocked under its current state_change_seq, by role (worker, coordinator or viewer).",
    "herdr_pane_idle_seconds": "Seconds an idle or done pane that is not blocked has held its status, counted the same way, by role.",
}
HARNESSES = frozenset({"claude", "codex", "pi"})
COORDINATOR_WORKSPACE = "coordinator"
VIEWER_TITLE = "pi: "
TAIL_LINES = 15
REASONS = (
    ("usage_limit", re.compile(
        r"(?:hit|reached) your (?:\w+ )?(?:usage )?limit|usage limit reached|limit will reset|out of extra usage",
        re.IGNORECASE)),
    ("permission_prompt", re.compile(
        r"do you want to (?:proceed|make th|create|allow|run)|would you like to (?:run|make|apply)"
        r"|allow command\?|requires approval",
        re.IGNORECASE)),
    ("question", re.compile(r"enter to select|to navigate|submit answers|type something", re.IGNORECASE)),
)


@dataclass(frozen=True)
class Pane:
    pane: str
    name: str
    workspace: str | None
    harness: str
    status: str
    seq: int
    reason: str
    role: str = "worker"

    @property
    def blocked(self) -> bool:
        return self.status == "blocked" or self.reason == "usage_limit"

    @property
    def idle(self) -> bool:
        return self.status in ("idle", "done") and not self.blocked


def reason_of(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()][-TAIL_LINES:]
    tail = "\n".join(lines)
    return next((name for name, pattern in REASONS if pattern.search(tail)), "")


def role_of(agent: dict[str, object], workspace: str | None) -> str:
    if workspace == COORDINATOR_WORKSPACE:
        return "coordinator"
    if agent.get("agent") == "pi" and str(agent.get("title") or "").startswith(VIEWER_TITLE):
        return "viewer"
    return "worker"


def panes_of(agents: list[dict[str, object]], read: Callable[[str], str], workspaces: dict[str, str] | None = None,
             unlisted: str | None = "") -> list[Pane]:
    panes = []
    for agent in agents:
        pane = str(agent.get("pane_id") or "")
        status = str(agent.get("agent_status") or "unknown")
        harness = str(agent.get("agent") or "")
        seq = agent.get("state_change_seq")
        reason = reason_of(read(pane)) if status != "working" else ""
        if status != "blocked" and reason != "usage_limit":
            reason = ""
        elif not reason:
            reason = "other"
        workspace = (workspaces or {}).get(str(agent["workspace_id"]), unlisted) if agent.get("workspace_id") else ""
        panes.append(Pane(pane=pane, name=str(agent.get("name") or ""), workspace=workspace,
                          harness=harness if harness in HARNESSES else "other", status=status,
                          seq=seq if isinstance(seq, int) else -1, reason=reason, role=role_of(agent, workspace)))
    return panes


def since(panes: list[Pane], state: dict[str, dict[str, int]], now: int) -> dict[str, dict[str, int]]:
    kept = {}
    for p in panes:
        if p.blocked or p.idle:
            old = state.get(p.pane, {})
            clock = dict(old) if old.get("seq") == p.seq else {"seq": p.seq}
            clock.setdefault("blocked" if p.blocked else "idle", now)
            kept[p.pane] = clock
    return kept


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(up: bool, listed: bool | None, panes: list[Pane], clocks: dict[str, dict[str, int]], now: int) -> str:
    out = []
    shown = [p for p in sorted(panes, key=lambda p: p.pane) if p.workspace is not None and p.pane in clocks]
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge"]
        if metric == "herdr_server_up":
            out.append(f"herdr_server_up {int(up)}")
        elif metric == "herdr_workspaces_up":
            out += [] if listed is None else [f"herdr_workspaces_up {int(listed)}"]
        elif metric == "herdr_panes":
            counts: dict[tuple[str, str, str], int] = {}
            for p in panes:
                key = (p.harness, p.status, p.reason)
                counts[key] = counts.get(key, 0) + 1
            out += [f'herdr_panes{{harness="{label(h)}",status="{label(s)}",reason="{label(r)}"}} {n}'
                    for (h, s, r), n in sorted(counts.items())]
        elif metric == "herdr_pane_blocked_seconds":
            out += [f'herdr_pane_blocked_seconds{{pane="{label(p.pane)}",name="{label(p.name)}",'
                    f'harness="{label(p.harness)}",workspace="{label(p.workspace or "")}",role="{p.role}"}} '
                    f'{now - clocks[p.pane]["blocked"]}'
                    for p in shown if p.blocked]
        else:
            out += [f'herdr_pane_idle_seconds{{pane="{label(p.pane)}",name="{label(p.name)}",'
                    f'harness="{label(p.harness)}",status="{label(p.status)}",workspace="{label(p.workspace or "")}",'
                    f'role="{p.role}"}} {now - clocks[p.pane]["idle"]}'
                    for p in shown if p.idle]
    return "\n".join(out) + "\n"


class Reader:
    def __init__(self, herdr: str) -> None:
        self.herdr = herdr

    def run(self, *args: str) -> str | None:
        try:
            done = subprocess.run([self.herdr, *args], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout if done.returncode == 0 else None

    def __call__(self, pane: str) -> str:
        return self.run("pane", "read", pane, "--source", "recent-unwrapped", "--lines", "40") or ""

    def listing(self, key: str, *args: str) -> list[dict[str, object]] | None:
        try:
            listed = json.loads(self.run(*args) or "").get("result", {}).get(key)
        except (ValueError, AttributeError):
            return None
        return [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else None

    def agents(self) -> list[dict[str, object]] | None:
        return self.listing("agents", "agent", "list")

    def workspaces(self) -> dict[str, str] | None:
        listed = self.listing("workspaces", "workspace", "list")
        if listed is None:
            return None
        return {str(w["workspace_id"]): str(w.get("label") or "") for w in listed if w.get("workspace_id")}


def load(path: str) -> tuple[dict[str, dict[str, int]], dict[str, str]]:
    """The state file's clocks and cached workspace labels; an old flat file is all clocks."""
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(state, dict):
        return {}, {}
    clocks, workspaces = (state, {}) if "clocks" not in state else (state["clocks"], state.get("workspaces", {}))
    if not isinstance(clocks, dict) or not isinstance(workspaces, dict):
        return {}, {}
    return ({pane: clock for pane, clock in clocks.items()
             if isinstance(clock, dict) and all(isinstance(v, int) for v in clock.values())},
            {ws: label for ws, label in workspaces.items() if isinstance(label, str)})


def write(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--state")
    parser.add_argument("--herdr", default="herdr")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.out or not args.state:
        parser.error("--out and --state are required")
    now = int(time.time())
    reader = Reader(args.herdr)
    agents = reader.agents()
    waiting = any(a.get("agent_status") != "working" for a in agents or [])
    listed = reader.workspaces() if waiting else None
    old, cached = load(args.state)
    seen = {str(a["workspace_id"]): "" for a in agents or [] if a.get("workspace_id")}
    named = cached if listed is None else {**seen, **listed}
    panes = panes_of(agents or [], reader, named, None if listed is None else "")
    clocks = since(panes, old, now)
    if agents is not None:
        write(args.state, json.dumps({"clocks": clocks, "workspaces": named}))
    answered = None if agents is not None and not waiting else listed is not None
    write(args.out, render(agents is not None, answered, panes, clocks, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
