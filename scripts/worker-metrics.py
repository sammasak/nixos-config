"""Each nspawn worker slot on this host and the tasks in it, as one node-exporter textfile (nixos-config#1688).

Per slot, from `systemctl show container@<slot>`: whether it runs, whether it is frozen (a paused task), its
memory and when it started; the mtime of `<state-dir>/snapshots/<slot>.tar.zst`; and one info series per
`<state-dir>/<slot>/home/work/<id>/task.json`. A slot systemctl cannot read gets no series: unknown, never a 0.

Usage: worker-metrics --out FILE --state-dir DIR [--systemctl PATH] SLOT... | --list
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

METRICS = {
    "worker_up": "1 when the slot's container@ unit is active, else 0.",
    "worker_frozen": "1 when systemd froze the slot's container@ unit (systemctl freeze: a paused task), else 0.",
    "worker_memory_bytes": "MemoryCurrent of the slot's container@ unit, while it runs.",
    "worker_started_timestamp_seconds": "When the slot's container@ unit last became active, while it runs.",
    "worker_snapshot_timestamp_seconds": "The mtime of the slot's snapshot, <state-dir>/snapshots/<slot>.tar.zst.",
    "worker_task_info": "1 per task.json in the slot's home/work/<id>/, by its id, repo, issue, pr, harness, session and state.",
}
TASK_LABELS = ("repo", "issue", "pr", "harness", "session", "state")
PROPS = ("ActiveState", "FreezerState", "MemoryCurrent", "ActiveEnterTimestamp")


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def labels(**kv: str) -> str:
    return ",".join(f'{k}="{label(v)}"' for k, v in kv.items())


def unit(systemctl: str, slot: str) -> dict[str, str] | None:
    try:
        done = subprocess.run([systemctl, "show", f"container@{slot}", "--timestamp=unix", *(f"-p{p}" for p in PROPS)],
                              capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    props = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    return props if "ActiveState" in props else None


def tasks(home: pathlib.Path) -> list[dict[str, str]]:
    found = []
    for f in sorted(home.glob("work/*/task.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            found.append({"task": data["id"], **{k: "" if data.get(k) is None else str(data[k]) for k in TASK_LABELS}})
    return found


def render(slots: list[str], state_dir: pathlib.Path, read: dict[str, dict[str, str] | None]) -> str:
    rows: dict[str, list[str]] = {m: [] for m in METRICS}
    for slot in slots:
        props = read.get(slot)
        if props is not None:
            active = props["ActiveState"] == "active"
            rows["worker_up"].append(f"worker_up{{{labels(slot=slot)}}} {int(active)}")
            frozen = props.get("FreezerState", "") in ("frozen", "freezing")
            rows["worker_frozen"].append(f"worker_frozen{{{labels(slot=slot)}}} {int(frozen)}")
            if active and props.get("MemoryCurrent", "").isdigit():
                rows["worker_memory_bytes"].append(f"worker_memory_bytes{{{labels(slot=slot)}}} {props['MemoryCurrent']}")
            started = props.get("ActiveEnterTimestamp", "").removeprefix("@")
            if active and started.isdigit():
                rows["worker_started_timestamp_seconds"].append(
                    f"worker_started_timestamp_seconds{{{labels(slot=slot)}}} {started}")
        try:
            mtime = (state_dir / "snapshots" / f"{slot}.tar.zst").stat().st_mtime
            rows["worker_snapshot_timestamp_seconds"].append(
                f"worker_snapshot_timestamp_seconds{{{labels(slot=slot)}}} {int(mtime)}")
        except OSError:
            pass
        for t in tasks(state_dir / slot / "home"):
            rows["worker_task_info"].append(f"worker_task_info{{{labels(slot=slot, **t)}}} 1")
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", *rows[metric]]
    return "\n".join(out) + "\n"


def write(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--state-dir")
    parser.add_argument("--systemctl", default="systemctl")
    parser.add_argument("slots", nargs="*")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.out or not args.state_dir:
        parser.error("--out and --state-dir are required")
    read = {s: unit(args.systemctl, s) for s in args.slots}
    write(args.out, render(args.slots, pathlib.Path(args.state_dir), read))
    return 0


if __name__ == "__main__":
    sys.exit(main())
