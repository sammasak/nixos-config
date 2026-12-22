#!/usr/bin/env python3
"""Worker task metrics: each slot's live tasks and the readings that join them in Grafana, as one node-exporter
textfile, once a minute as root. For each slot in worker-assign's config it runs `worker-assign SLOT --list` (the slot
read as its own uid, no lock) and writes one info row per task that is not done, an unreadable entry as state
unreadable with empty labels; a list that fails is up 0 and no rows. `systemctl show container@SLOT.service` gives
memory, the freezer state and since when the slot is active; the slot's snapshot file gives its mtime. A reading the
unit does not have is omitted, never written as 0.

Usage: worker-tasks-metrics.py --out FILE [--config FILE] [--assign BIN] [--systemctl BIN]
       worker-tasks-metrics.py --list   (the metric names it can emit, one per line)"""
import argparse
import json
import os
import subprocess
import sys
import time

METRICS = {
    "worker_task_info": "1 per task in a slot's work/ that is not done, by slot, task, repo, issue, branch, harness, the session's first 8 chars and state.",
    "worker_slot_up": "1 when `worker-assign SLOT --list` read the slot, else 0.",
    "worker_slot_memory_bytes": "MemoryCurrent of container@SLOT.service.",
    "worker_slot_frozen": "1 when container@SLOT.service is frozen or freezing, else 0.",
    "worker_slot_active_since_seconds": "Unix time container@SLOT.service last became active, while it is active.",
    "worker_slot_snapshot_timestamp_seconds": "Unix mtime of the slot's snapshot, stateDir/snapshots/SLOT.tar.zst.",
    "worker_tasks_last_run_timestamp_seconds": "Unix time of this collector's last run.",
}
TASK_LABELS = ("repo", "issue", "branch", "harness", "session")
PROPERTIES = "MemoryCurrent,FreezerState,ActiveState,ActiveEnterTimestamp"
NOT_SET = 2**64 - 1


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def run(argv: list[str], timeout: float) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def tasks(assign: str, config: str, slot: str) -> list[dict[str, object]] | None:
    text = run([assign, slot, "--list", "--config", config], 20)
    if text is None:
        return None
    try:
        rows = [json.loads(line) for line in text.splitlines()]
    except ValueError:
        return None
    return rows if all(isinstance(r, dict) and isinstance(r.get("id"), str) for r in rows) else None


def unit(systemctl: str, slot: str) -> dict[str, str]:
    text = run([systemctl, "show", f"container@{slot}.service", f"--property={PROPERTIES}", "--timestamp=unix"], 10)
    return dict(line.split("=", 1) for line in (text or "").splitlines() if "=" in line)


def info(slot: str, task: dict[str, object]) -> str:
    def text(key: str) -> str:
        value = task.get(key)
        return "" if value is None else str(value)

    values = {"slot": slot, "task": text("id"), **{k: text(k) for k in TASK_LABELS}, "state": text("state")}
    values["session"] = values["session"][:8]
    return "worker_task_info{" + ",".join(f'{k}="{label(v)}"' for k, v in values.items()) + "} 1"


def readings(show: dict[str, str], snapshot: float | None) -> dict[str, int]:
    out = {}
    memory = show.get("MemoryCurrent", "")
    if memory.isdigit() and int(memory) < NOT_SET:
        out["worker_slot_memory_bytes"] = int(memory)
    if "FreezerState" in show:
        out["worker_slot_frozen"] = int(show["FreezerState"] in ("frozen", "freezing"))
    since = show.get("ActiveEnterTimestamp", "").removeprefix("@")
    if show.get("ActiveState") == "active" and since.isdigit():
        out["worker_slot_active_since_seconds"] = int(since)
    if snapshot is not None:
        out["worker_slot_snapshot_timestamp_seconds"] = int(snapshot)
    return out


def render(slots: dict[str, tuple[list[dict[str, object]] | None, dict[str, int]]], now: int) -> str:
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge"]
        for slot, (rows, values) in slots.items():
            if metric == "worker_task_info":
                out += [info(slot, r) for r in rows or [] if r.get("state") != "done"]
            elif metric == "worker_slot_up":
                out.append(f'worker_slot_up{{slot="{label(slot)}"}} {int(rows is not None)}')
            elif metric in values:
                out.append(f'{metric}{{slot="{label(slot)}"}} {values[metric]}')
        if metric == "worker_tasks_last_run_timestamp_seconds":
            out.append(f"{metric} {now}")
    return "\n".join(out) + "\n"


def mtime(path: str) -> float | None:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def write(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--config", default="/etc/worker-assign.json")
    parser.add_argument("--assign", default="worker-assign")
    parser.add_argument("--systemctl", default="systemctl")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.out:
        parser.error("--out is required")
    try:
        with open(args.config, encoding="utf-8") as f:
            config = json.load(f)
        names, state_dir = [str(s) for s in config["slots"]], str(config["stateDir"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"worker-tasks-metrics: {args.config} is not a readable worker-assign config: {e}", file=sys.stderr)
        return 1
    slots = {s: (tasks(args.assign, args.config, s),
                 readings(unit(args.systemctl, s), mtime(os.path.join(state_dir, "snapshots", f"{s}.tar.zst"))))
             for s in names}
    write(args.out, render(slots, int(time.time())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
