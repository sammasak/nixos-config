#!/usr/bin/env python3
"""Herdr pane metrics: this host's own Herdr server, read once a minute with `herdr agent list` and, for each agent
not working, `herdr pane read` of its pane's last lines, as one node-exporter textfile. A pane is blocked when Herdr
says so, or when its tail shows a usage limit (Claude's limit dialog leaves the agent idle). A blocked pane's reason is
usage_limit, permission_prompt, question or other, from fixed patterns on that tail; no pane text leaves the process.
How long a pane has been blocked, or idle or done, comes from a state file keyed on the agent's state_change_seq, since
Herdr reports no timestamps: under one seq a pane has a blocked clock and an idle clock, each started by the first run
that sees the pane so (an idle pane whose tail turns to a usage limit keeps its seq), and a new seq restarts both. A run
whose `herdr agent list` fails writes up 0 and leaves the state file as it was. Each clocked pane has a role: coordinator
for a pane in the workspace labelled coordinator, viewer for a pi agent pane titled "pi: ..." (pi-offload's pi-view),
worker otherwise, also when `herdr workspace list` fails or lists a workspace malformed (that one only); the pane alerts
page for workers only. The workspace list is read only in a run with a pane not working, the only one it can label. herdr_pane_info names each
pane's agent session id (its `agent_session` of kind id), which joins it to a worker's task.json.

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
    "herdr_panes": "Herdr agent panes on this host by harness, Herdr status and, for a blocked pane, its reason.",
    "herdr_pane_blocked_seconds": "Seconds a pane has been blocked, counted from the first run that saw it blocked under its current state_change_seq, by role (worker, coordinator or viewer).",
    "herdr_pane_idle_seconds": "Seconds an idle or done pane that is not blocked has held its status, counted the same way, by role.",
    "herdr_pane_info": "1 per agent pane, by its harness and agent session id, which a worker's task.json names.",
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
    harness: str
    status: str
    seq: int
    reason: str
    session: str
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


def role_of(agent: dict[str, object], workspaces: dict[str, str]) -> str:
    if workspaces.get(str(agent.get("workspace_id") or "")) == COORDINATOR_WORKSPACE:
        return "coordinator"
    if agent.get("agent") == "pi" and str(agent.get("title") or "").startswith(VIEWER_TITLE):
        return "viewer"
    return "worker"


def panes_of(agents: list[dict[str, object]], read: Callable[[str], str],
             workspaces: dict[str, str] | None = None) -> list[Pane]:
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
        session = agent.get("agent_session")
        panes.append(Pane(pane=pane, name=str(agent.get("name") or ""),
                          harness=harness if harness in HARNESSES else "other", status=status,
                          seq=seq if isinstance(seq, int) else -1, reason=reason,
                          session=str(session.get("value") or "")
                          if isinstance(session, dict) and session.get("kind") == "id" else "",
                          role=role_of(agent, workspaces or {})))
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
    return value.encode("utf-8", "replace").decode("utf-8").replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(up: bool, panes: list[Pane], clocks: dict[str, dict[str, int]], now: int) -> str:
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge"]
        if metric == "herdr_server_up":
            out.append(f"herdr_server_up {int(up)}")
        elif metric == "herdr_panes":
            counts: dict[tuple[str, str, str], int] = {}
            for p in panes:
                key = (p.harness, p.status, p.reason)
                counts[key] = counts.get(key, 0) + 1
            out += [f'herdr_panes{{harness="{label(h)}",status="{label(s)}",reason="{label(r)}"}} {n}'
                    for (h, s, r), n in sorted(counts.items())]
        elif metric == "herdr_pane_blocked_seconds":
            out += [f'herdr_pane_blocked_seconds{{pane="{label(p.pane)}",name="{label(p.name)}",'
                    f'harness="{label(p.harness)}",role="{p.role}"}} {now - clocks[p.pane]["blocked"]}'
                    for p in sorted(panes, key=lambda p: p.pane) if p.blocked and p.pane in clocks]
        elif metric == "herdr_pane_info":
            out += [f'herdr_pane_info{{pane="{label(p.pane)}",name="{label(p.name)}",harness="{label(p.harness)}",'
                    f'session="{label(p.session)}"}} 1' for p in sorted(panes, key=lambda p: p.pane)]
        else:
            out += [f'herdr_pane_idle_seconds{{pane="{label(p.pane)}",name="{label(p.name)}",'
                    f'harness="{label(p.harness)}",status="{label(p.status)}",role="{p.role}"}} '
                    f'{now - clocks[p.pane]["idle"]}'
                    for p in sorted(panes, key=lambda p: p.pane) if p.idle and p.pane in clocks]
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

    def agents(self) -> list[dict[str, object]] | None:
        text = self.run("agent", "list")
        try:
            agents = json.loads(text or "").get("result", {}).get("agents")
        except (ValueError, AttributeError):
            return None
        return [a for a in agents if isinstance(a, dict)] if isinstance(agents, list) else None

    def workspaces(self) -> dict[str, str]:
        try:
            listed = json.loads(self.run("workspace", "list") or "")["result"]["workspaces"]
        except (ValueError, KeyError, TypeError):
            return {}
        return {str(w["workspace_id"]): str(w["label"]) for w in listed if isinstance(w, dict)
                and "workspace_id" in w and "label" in w} if isinstance(listed, list) else {}


def load(path: str) -> dict[str, dict[str, int]]:
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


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
    panes = panes_of(agents or [], reader, reader.workspaces() if waiting else {})
    clocks = since(panes, load(args.state), now)
    if agents is not None:
        write(args.state, json.dumps(clocks))
    write(args.out, render(agents is not None, panes, clocks, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
