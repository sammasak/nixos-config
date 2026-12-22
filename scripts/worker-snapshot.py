"""Run a slot's sandboxed snapshot unit and record the snapshot for node-exporter (nixos-config#1688).

worker-snapshot-<slot>@<task> freezes the slot and runs this as its ExecStart: it starts
worker-snapshot-tar-<slot>@<task> and, after a good snapshot only, writes worker-snapshot-<slot>.prom in the textfile
directory with its size, the seconds the tar unit took and the time it finished. A failed snapshot keeps the last
good one's file. Exits with the tar unit's start status.

Usage: worker-snapshot.py SYSTEMCTL SLOT TASK HOST SNAPSHOT TEXTFILE_DIR
"""

from __future__ import annotations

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
        ("worker_snapshot_seconds", "Seconds the slot's last good snapshot took, its guest frozen.", f"{seconds:.3f}"),
        ("worker_snapshot_last_timestamp_seconds", "When the slot's last good snapshot finished.", f"{finished:.3f}"),
    )
    return "".join(f"# HELP {name} {doc}\n# TYPE {name} gauge\n{name}{labels} {value}\n" for name, doc, value in rows)


def main(argv: list[str]) -> int:
    if len(argv) != 7:
        print(__doc__, file=sys.stderr)
        return 2
    systemctl, slot, task, host, snapshot, directory = argv[1:]
    begun = time.monotonic()
    done = subprocess.run([systemctl, "start", f"worker-snapshot-tar-{slot}@{task}.service"], check=False)
    if done.returncode != 0:
        return done.returncode
    seconds = time.monotonic() - begun
    text = textfile(slot, host, os.stat(snapshot).st_size, seconds, time.time())
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=f".worker-snapshot-{slot}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, pathlib.Path(directory) / f"worker-snapshot-{slot}.prom")
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
