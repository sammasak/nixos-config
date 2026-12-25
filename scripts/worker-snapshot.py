"""Run a slot's sandboxed snapshot unit and record the snapshot for node-exporter (nixos-config#1688).

worker-snapshot-<slot>@<task> freezes the slot and runs this as its ExecStart: it starts
worker-snapshot-tar-<slot>@<task> and, after a good snapshot only, writes worker-snapshot-<slot>.prom in the textfile
directory with its size, the seconds the tar unit took and the time it finished. A failed snapshot keeps the last
good one's file and exits 1 when systemctl could not start the tar unit, whatever its status (its 3 would read
as a refusal), or 3 when the tar unit's gate refused and left the archive in place; a good snapshot whose metrics
cannot be written says so on stderr and still exits 0.

Usage: worker-snapshot.py SYSTEMCTL SLOT TASK HOST SNAPSHOT TEXTFILE_DIR
"""

import os
import pathlib
import subprocess
import sys
import tempfile
import time


def textfile(slot: str, host: str, size: int, seconds: float, finished: float) -> str:
    labels = f'{{slot="{slot}",host="{host}"}}'
    rows = (
        ("worker_snapshot_bytes", "Size in bytes of the slot's last good snapshot.", str(size)),
        ("worker_snapshot_seconds", "Seconds the tar unit of the slot's last good snapshot took.", f"{seconds:.3f}"),
        ("worker_snapshot_last_timestamp_seconds", "When the slot's last good snapshot finished.", f"{finished:.3f}"),
    )
    return "".join(f"# HELP {name} {doc}\n# TYPE {name} gauge\n{name}{labels} {value}\n" for name, doc, value in rows)


def write(directory: str, slot: str, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".worker-snapshot-{slot}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, pathlib.Path(directory) / f"worker-snapshot-{slot}.prom")
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def inode(path: str) -> int | None:
    try:
        return os.stat(path).st_ino
    except FileNotFoundError:
        return None


def main(argv: list[str]) -> int:
    if len(argv) != 7:
        print(__doc__, file=sys.stderr)
        return 2
    systemctl, slot, task, host, snapshot, directory = argv[1:]
    prior = inode(snapshot)
    begun = time.monotonic()
    code = subprocess.run([systemctl, "start", f"worker-snapshot-tar-{slot}@{task}.service"], check=False).returncode
    if code != 0:
        return 1
    if inode(snapshot) == prior:
        print(f"worker-snapshot: the tar unit's gate refused, {snapshot} is kept", file=sys.stderr)
        return 3
    seconds = time.monotonic() - begun
    try:
        write(directory, slot, textfile(slot, host, os.stat(snapshot).st_size, seconds, time.time()))
    except OSError as e:
        print(f"worker-snapshot: {snapshot} written, but its metrics in {directory} were not: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
