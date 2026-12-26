#!/usr/bin/env python3
"""Herdr pane metrics: this host's own Herdr server, read once a minute with `herdr agent list` and, for each agent
not working, `herdr pane read` of its pane's last lines, as one node-exporter textfile. A pane is blocked when Herdr
says so, or when its tail shows a usage limit (Claude's limit dialog leaves the agent idle). A blocked pane's reason is
usage_limit, permission_prompt, question or other, from fixed patterns on that tail; no pane text leaves the process.
How long a pane has been blocked, or idle or done, comes from a state file keyed on the agent's state_change_seq, since
Herdr reports no timestamps: under one seq a pane has a blocked clock and an idle clock, each started by the first run
that sees the pane so (an idle pane whose tail turns to a usage limit keeps its seq), and a new seq restarts both. An
idle or done pane whose status bar still counts background shells ("2 shells · ↓ to manage") is waiting on its own work,
not on a brief: its idle series carries shells="1", which HerdrPaneIdle gives two hours instead of 15 minutes. A run
whose `herdr agent list` fails writes up 0 and leaves the state file as it was. Each clocked pane has a role: coordinator
for a pane in the workspace labelled coordinator, viewer for a pi agent pane titled "pi: ..." (pi-offload's pi-view),
worker otherwise, also when `herdr workspace list` fails or lists a workspace malformed (that one only); the pane alerts
page for workers only. The workspace list is read in every run whose `herdr agent list` returned an agent.

A driver pane is an agent whose workspace label is not a slot's (dev1, pi2: `(?:dev|pi)[0-9]+`); a pane whose
workspace the list does not name is not judged, and its record is kept as it was. Its tail is read even while it
works. Its state is the first that fits: gone (a driver pane of the previous run that `agent list` no longer returns,
reported for an hour from the first run that missed it, then dropped), blocked, typed (working while the input box,
the text between the tail's last two rules of ten or more `─`, holds a `❯` or `>` line with text: a `pane run` line
queued behind a running command), working, waiting_shell (idle or done with shells counted), done_outbox (idle or done
with pending files in its outbox), idle (idle or done), else unmatched. Seconds in state run from the first run that
saw the pane in that state, kept in the state file under "driver:<pane>". An outbox is a directory `<name>-outbox`
under --rev (default ~/rev; none when it is missing); its pending files are the regular files in it outside its
`posted` subtree, its age that of the oldest. A driver pane's outbox is the one named after the pane's name, else its
workspace label. With --unmatched, a driver pane in no state counts once per pane and state_change_seq in
factory_unmatched_total{machine="driver_pane",kind="pane_state"} (the store keeps the first example, never pane
text); a run whose `agent list` fails writes no driver series and leaves the counter as it was.

Usage: herdr-metrics.py --out FILE --state FILE [--herdr BIN] [--rev DIR] [--unmatched FILE]
       herdr-metrics.py --list   (the metric names it can emit, one per line)"""
import argparse
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

METRICS = {
    "herdr_server_up": "1 when this host's Herdr server answered `herdr agent list`, else 0.",
    "herdr_panes": "Herdr agent panes on this host by harness, Herdr status and, for a blocked pane, its reason.",
    "herdr_pane_blocked_seconds": "Seconds a pane has been blocked, counted from the first run that saw it blocked under its current state_change_seq, by role (worker, coordinator or viewer).",
    "herdr_pane_idle_seconds": "Seconds an idle or done pane that is not blocked has held its status, counted the same way, by role and by shells (1 while its status bar counts background shells still running).",
    "herdr_driver_pane_state": "1 for each Herdr agent pane outside a slot workspace, by its state: gone, blocked, typed, working, waiting_shell, done_outbox, idle or unmatched.",
    "herdr_driver_pane_state_seconds": "Seconds a driver pane has held its state, counted from the first run that saw it in that state.",
    "herdr_driver_pane_outbox_pending": "Pending files in a driver pane's outbox (~/rev/<name>-outbox outside posted/), 0 when it has none.",
    "herdr_outbox_pending_files": "Regular files in an outbox directory ~/rev/<outbox>-outbox outside its posted/ subtree.",
    "herdr_outbox_oldest_seconds": "Age in seconds of the oldest pending file of an outbox, 0 when none is pending.",
    "factory_unmatched_total": "Observations that fit no state or transition of docs/factory-states.md, by machine and kind; the first example of each is kept in the writer's unmatched file.",
}
COUNTERS = frozenset({"factory_unmatched_total"})
SLOT_WORKSPACE = re.compile(r"(?:dev|pi)[0-9]+")
DRIVER = "driver:"
GONE_FOR = 3600
RULE = re.compile(r"\s*─{10,}\s*")
TYPED = re.compile(r"\s*[❯>]\s*\S")
UNMATCHED_KEY = "driver_pane/pane_state"
SEEN_CAP = 1000
HARNESSES = frozenset({"claude", "codex", "pi"})
COORDINATOR_WORKSPACE = "coordinator"
VIEWER_TITLE = "pi: "
TAIL_LINES = 15
SHELLS = re.compile(r"\b\d+ shells? · ↓ to manage")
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
    role: str = "worker"
    shells: bool = False
    workspace: str | None = None
    typed: bool = False

    @property
    def driver(self) -> bool:
        return self.workspace is not None and not SLOT_WORKSPACE.fullmatch(self.workspace)

    @property
    def blocked(self) -> bool:
        return self.status == "blocked" or self.reason == "usage_limit"

    @property
    def idle(self) -> bool:
        return self.status in ("idle", "done") and not self.blocked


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
        workspace = (workspaces or {}).get(str(agent.get("workspace_id") or ""))
        driver = workspace is not None and not SLOT_WORKSPACE.fullmatch(workspace)
        text = read(pane) if status != "working" or driver else ""
        lines = [line for line in text.splitlines() if line.strip()][-TAIL_LINES:]
        typed = status == "working" and typed_in(lines)
        tail = "\n".join(lines) if status != "working" else ""
        reason = next((name for name, pattern in REASONS if pattern.search(tail)), "")
        if status != "blocked" and reason != "usage_limit":
            reason = ""
        elif not reason:
            reason = "other"
        panes.append(Pane(pane=pane, name=str(agent.get("name") or ""),
                          harness=harness if harness in HARNESSES else "other", status=status,
                          seq=seq if isinstance(seq, int) else -1, reason=reason,
                          role=role_of(agent, workspaces or {}), shells=bool(SHELLS.search(tail)),
                          workspace=workspace, typed=typed))
    return panes


def typed_in(lines: list[str]) -> bool:
    rules = [i for i, line in enumerate(lines) if RULE.fullmatch(line)]
    return len(rules) >= 2 and any(TYPED.match(line) for line in lines[rules[-2] + 1:rules[-1]])


def driver_state(p: Pane, pending: int) -> str:
    if p.blocked:
        return "blocked"
    if p.typed:
        return "typed"
    if p.status == "working":
        return "working"
    if p.status in ("idle", "done"):
        return "waiting_shell" if p.shells else "done_outbox" if pending else "idle"
    return "unmatched"


def outboxes(rev: str, now: float) -> dict[str, tuple[int, int]]:
    try:
        entries = sorted(os.scandir(rev), key=lambda e: e.name)
    except OSError:
        return {}
    out = {}
    for entry in entries:
        if not entry.name.endswith("-outbox") or not entry.is_dir():
            continue
        mtimes = []
        for root, dirs, files in os.walk(entry.path):
            if root == entry.path:
                dirs[:] = [d for d in dirs if d != "posted"]
            for f in files:
                try:
                    st = os.lstat(os.path.join(root, f))
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    mtimes.append(st.st_mtime)
        out[entry.name.removesuffix("-outbox")] = (len(mtimes), max(0, int(now - min(mtimes))) if mtimes else 0)
    return out


@dataclass(frozen=True)
class Driver:
    pane: str
    name: str
    harness: str
    role: str
    state: str
    seconds: int
    pending: int


def outbox_of(name: str, workspace: str, boxes: dict[str, tuple[int, int]]) -> int:
    return boxes.get(name, boxes.get(workspace, (0, 0)))[0] if name or workspace else 0


def drivers(panes: list[Pane], old: dict[str, dict[str, Any]], boxes: dict[str, tuple[int, int]],
            now: int) -> tuple[dict[str, dict[str, Any]], list[Driver]]:
    records: dict[str, dict[str, Any]] = {}
    listed = {p.pane: p for p in panes}
    for pane, record in old.items():
        p = listed.get(pane)
        if p is None:
            gone = record if record.get("state") == "gone" else {**record, "state": "gone", "since": now}
            if isinstance(gone.get("since"), int) and now - gone["since"] < GONE_FOR:
                records[pane] = gone
        elif p.workspace is None:
            records[pane] = record
    for p in panes:
        if p.driver:
            state = driver_state(p, outbox_of(p.name, p.workspace or "", boxes))
            record = old.get(p.pane, {})
            since = record.get("since") if record.get("state") == state else None
            records[p.pane] = {"state": state, "since": since if isinstance(since, int) else now, "name": p.name,
                               "harness": p.harness, "role": p.role, "workspace": p.workspace or ""}
    rows = [Driver(pane=pane, name=str(r.get("name", "")), harness=str(r.get("harness", "")),
                   role=str(r.get("role", "")), state=str(r["state"]), seconds=now - int(r["since"]),
                   pending=outbox_of(str(r.get("name", "")), str(r.get("workspace", "")), boxes))
            for pane, r in sorted(records.items())
            if (pane in listed and listed[pane].driver) or (pane not in listed and r.get("state") == "gone")]
    return records, rows


def load_unmatched(path: str) -> dict[str, dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            store = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"herdr-metrics: {path}: unreadable unmatched store, restarting it ({e})", file=sys.stderr)
        return {}
    if not isinstance(store, dict):
        print(f"herdr-metrics: {path}: unmatched store is not an object, restarting it", file=sys.stderr)
        return {}
    return {k: v for k, v in store.items() if isinstance(v, dict)}


def count_unmatched(store: dict[str, dict[str, Any]], panes: list[Pane], rows: list[Driver],
                    now: float) -> dict[str, dict[str, Any]]:
    entry = dict(store.get(UNMATCHED_KEY) or {})
    stored, listed = entry.get("count"), entry.get("seen")
    count = stored if isinstance(stored, int) else 0
    seen = [k for k in listed if isinstance(k, str)] if isinstance(listed, list) else []
    unmatched = {r.pane for r in rows if r.state == "unmatched"}
    for p in panes:
        key = f"{p.pane}#{p.seq}"
        if p.pane in unmatched and key not in seen:
            count += 1
            seen.append(key)
            if not isinstance(entry.get("first"), str):
                entry["first"] = f"{p.pane} status={p.status} harness={p.harness}"[:200]
                entry["at"] = now
    entry.update(count=count, seen=seen[-SEEN_CAP:])
    return {**store, UNMATCHED_KEY: entry}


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


def render(up: bool, panes: list[Pane], clocks: dict[str, dict[str, int]], now: int,
           rows: list[Driver] | None = None, boxes: dict[str, tuple[int, int]] | None = None,
           unmatched: dict[str, dict[str, Any]] | None = None) -> str:
    out = []
    for metric, help_text in METRICS.items():
        if metric in COUNTERS and unmatched is None:
            continue
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} {'counter' if metric in COUNTERS else 'gauge'}"]
        if metric.startswith("herdr_driver_pane_"):
            for d in rows or []:
                ids = f'pane="{label(d.pane)}",name="{label(d.name)}",harness="{label(d.harness)}",role="{label(d.role)}"'
                value = {"herdr_driver_pane_state": 1, "herdr_driver_pane_state_seconds": d.seconds}.get(metric)
                out.append(f'{metric}{{{ids},state="{d.state}"}} {value}' if value is not None
                           else f"{metric}{{{ids}}} {d.pending}")
        elif metric.startswith("herdr_outbox_"):
            out += [f'{metric}{{outbox="{label(name)}"}} {box[0] if metric == "herdr_outbox_pending_files" else box[1]}'
                    for name, box in sorted((boxes or {}).items())]
        elif metric == "factory_unmatched_total":
            count = (unmatched or {}).get(UNMATCHED_KEY, {}).get("count", 0)
            out.append(f'factory_unmatched_total{{machine="driver_pane",kind="pane_state"}} '
                       f'{count if isinstance(count, int) else 0}')
        elif metric == "herdr_server_up":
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
        else:
            out += [f'herdr_pane_idle_seconds{{pane="{label(p.pane)}",name="{label(p.name)}",'
                    f'harness="{label(p.harness)}",status="{label(p.status)}",role="{p.role}",shells="{int(p.shells)}"}} '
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


def load(path: str) -> dict[str, dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in state.items() if isinstance(v, dict)} if isinstance(state, dict) else {}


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
    parser.add_argument("--rev", default=os.path.expanduser("~/rev"))
    parser.add_argument("--unmatched")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.out or not args.state:
        parser.error("--out and --state are required")
    now = int(time.time())
    reader = Reader(args.herdr)
    agents = reader.agents()
    panes = panes_of(agents or [], reader, reader.workspaces() if agents else {})
    state = load(args.state)
    clocks = since(panes, {k: v for k, v in state.items() if not k.startswith(DRIVER)}, now)
    boxes = outboxes(args.rev, time.time())
    unmatched = load_unmatched(args.unmatched) if args.unmatched else None
    rows = None
    if agents is not None:
        old = {k.removeprefix(DRIVER): v for k, v in state.items() if k.startswith(DRIVER)}
        records, rows = drivers(panes, old, boxes, now)
        write(args.state, json.dumps({**clocks, **{DRIVER + k: v for k, v in records.items()}}))
        if unmatched is not None:
            unmatched = count_unmatched(unmatched, panes, rows, time.time())
            write(args.unmatched, json.dumps(unmatched))
    write(args.out, render(agents is not None, panes, clocks, now, rows, boxes, unmatched))
    return 0


if __name__ == "__main__":
    sys.exit(main())
