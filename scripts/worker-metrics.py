"""Each nspawn worker slot on this host and the tasks in it, as one node-exporter textfile (nixos-config#1688).

Per slot, from one `systemctl show container@<slot>...`: whether it runs, whether it is frozen (a paused task), its
memory and when it started; the mtime of `<state-dir>/snapshots/<slot>.tar.zst`; and one info series per
`<state-dir>/<slot>/home/work/<id>/task.json`, by its directory. A slot systemctl cannot read or has not loaded gets no
series at all: unknown, never a 0. The guest owns its home, so task files are opened without following a symlink,
only as regular files and at most 64 KiB. A run that fails logs why, exits 1 and leaves no worker.prom behind.

Usage: worker-metrics --out FILE --state-dir DIR --systemctl PATH SLOT... | --list
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import stat
import subprocess
import sys

METRICS = {
    "worker_up": "1 when the slot's container@ unit is active, else 0.",
    "worker_frozen": "1 when systemd froze the slot's container@ unit (systemctl freeze: a paused task), else 0.",
    "worker_memory_bytes": "MemoryCurrent of the slot's container@ unit, while it runs.",
    "worker_started_timestamp_seconds": "When the slot's container@ unit last became active, while it runs.",
    "worker_snapshot_timestamp_seconds": "The mtime of the slot's snapshot, <state-dir>/snapshots/<slot>.tar.zst.",
    "worker_task_info": "1 per task.json in the slot's home/work/<task>/, by its task directory, repo, issue, pr, harness, session and state.",
}
TASK_LABELS = ("repo", "issue", "pr", "harness", "session", "state")
PROPS = ("Id", "LoadState", "ActiveState", "FreezerState", "MemoryCurrent", "ActiveEnterTimestamp")
NOFOLLOW = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
MAX_TASK = 64 * 1024
MAX_LABEL = 200


def escape(value: str) -> str:
    value = value.encode("utf-8", "replace").decode("utf-8")[:MAX_LABEL]
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def series(metric: str, value: object, **kv: str) -> str:
    return f"{metric}{{{','.join(f'{k}={chr(34)}{escape(v)}{chr(34)}' for k, v in kv.items())}}} {value}"


def units(systemctl: str, slots: list[str]) -> dict[str, dict[str, str]]:
    if not slots:
        return {}
    done = subprocess.run([systemctl, "show", *(f"container@{s}" for s in slots), "--timestamp=unix",
                           *(f"-p{p}" for p in PROPS)], capture_output=True, text=True, timeout=5, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"systemctl show: rc {done.returncode}: {done.stderr.strip()[-300:]}")
    found = {}
    for block in done.stdout.split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        slot = props.get("Id", "").removeprefix("container@").removesuffix(".service")
        if props.get("LoadState") == "loaded" and "ActiveState" in props:
            found[slot] = props
    return found


def read_task(work: int, name: str) -> object:
    d = os.open(name, NOFOLLOW | os.O_DIRECTORY, dir_fd=work)
    try:
        f = os.open("task.json", NOFOLLOW, dir_fd=d)
    finally:
        os.close(d)
    try:
        if not stat.S_ISREG(os.fstat(f).st_mode):
            raise ValueError("not a regular file")
        data = os.read(f, MAX_TASK + 1)
    finally:
        os.close(f)
    if len(data) > MAX_TASK:
        raise ValueError(f"over {MAX_TASK} bytes")
    return json.loads(data)


def tasks(home: pathlib.Path) -> list[dict[str, str]]:
    try:
        h = os.open(home, NOFOLLOW | os.O_DIRECTORY)
    except OSError:
        return []
    try:
        work = os.open("work", NOFOLLOW | os.O_DIRECTORY, dir_fd=h)
    except OSError:
        return []
    finally:
        os.close(h)
    found = []
    try:
        for name in sorted(os.listdir(work)):
            try:
                data = read_task(work, name)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                found.append({"task": name, **{k: "" if data.get(k) is None else str(data[k]) for k in TASK_LABELS}})
    finally:
        os.close(work)
    return found


def slot_rows(slot: str, state_dir: pathlib.Path, props: dict[str, str]) -> list[tuple[str, str]]:
    active = props["ActiveState"] == "active"
    rows = [("worker_up", series("worker_up", int(active), slot=slot))]
    if "FreezerState" in props:
        frozen = props["FreezerState"] in ("frozen", "freezing")
        rows.append(("worker_frozen", series("worker_frozen", int(frozen), slot=slot)))
    if active and props.get("MemoryCurrent", "").isdigit():
        rows.append(("worker_memory_bytes", series("worker_memory_bytes", props["MemoryCurrent"], slot=slot)))
    started = props.get("ActiveEnterTimestamp", "").removeprefix("@")
    if active and started.isdigit():
        rows.append(("worker_started_timestamp_seconds", series("worker_started_timestamp_seconds", started, slot=slot)))
    try:
        mtime = (state_dir / "snapshots" / f"{slot}.tar.zst").stat().st_mtime
        rows.append(("worker_snapshot_timestamp_seconds",
                     series("worker_snapshot_timestamp_seconds", int(mtime), slot=slot)))
    except OSError:
        pass
    rows += [("worker_task_info", series("worker_task_info", 1, slot=slot, **t)) for t in tasks(state_dir / slot / "home")]
    return rows


def render(slots: list[str], state_dir: pathlib.Path, read: dict[str, dict[str, str]]) -> str:
    rows: dict[str, list[str]] = {m: [] for m in METRICS}
    for slot in slots:
        if slot in read:
            for metric, line in slot_rows(slot, state_dir, read[slot]):
                rows[metric].append(line)
        else:
            print(f"worker-metrics: container@{slot} not loaded or unreadable: unknown", file=sys.stderr)
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", *rows[metric]]
    return "\n".join(out) + "\n"


def write(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--state-dir")
    parser.add_argument("--systemctl")
    parser.add_argument("slots", nargs="*")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if not args.out or not args.state_dir or not args.systemctl:
        parser.error("--out, --state-dir and --systemctl are required")
    try:
        write(args.out, render(args.slots, pathlib.Path(args.state_dir), units(args.systemctl, args.slots)))
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as e:
        print(f"worker-metrics: {e}; no worker.prom", file=sys.stderr)
        pathlib.Path(args.out).unlink(missing_ok=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
