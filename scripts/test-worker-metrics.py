#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FAILED: list[str] = []

UNITS = {
    "dev1": "ActiveState=active\nFreezerState=running\nActiveEnterTimestamp=@1797509564\nMemoryCurrent=113999872\n",
    "dev2": "ActiveState=active\nFreezerState=frozen\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=385982464\n",
    "pi1": "ActiveState=inactive\nFreezerState=running\nActiveEnterTimestamp=\nMemoryCurrent=[not set]\n",
}
TASK = {"schema": 1, "id": "1688-row", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/1688-row",
        "base": "4326c7c0", "pr": None, "check": "worker-metrics", "harness": "claude", "session": "8a543a8b-f394",
        "host": "acer-swift", "slot": "dev1", "state": "running", "paused_reason": None}


def check(name: str, got: object, want: object) -> None:
    if got == want:
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    fake = root / "systemctl"
    fake.write_text(f"""#!{sys.executable}
import sys
units = {UNITS!r}
name = sys.argv[2].removeprefix("container@")
if sys.argv[1] != "show" or "--timestamp=unix" not in sys.argv or name == "broken":
    sys.exit(1)
sys.stdout.write(units.get(name, "ActiveState=inactive\\nFreezerState=running\\nActiveEnterTimestamp=\\nMemoryCurrent=[not set]\\n"))
""")
    fake.chmod(0o755)
    state = root / "workers"
    (state / "dev1" / "home" / "work" / "1688-row").mkdir(parents=True)
    (state / "dev1" / "home" / "work" / "1688-row" / "task.json").write_text(json.dumps(TASK))
    (state / "dev1" / "home" / "work" / "torn").mkdir()
    (state / "dev1" / "home" / "work" / "torn" / "task.json").write_text('{"id": ')
    (state / "dev2" / "home" / "work").mkdir(parents=True)
    (state / "snapshots").mkdir()
    snap = state / "snapshots" / "dev2.tar.zst"
    snap.write_bytes(b"")
    os.utime(snap, (1797900000, 1797900000))
    out = root / "worker.prom"
    run = [sys.executable, HERE / "worker-metrics.py", "--out", out, "--state-dir", state, "--systemctl", fake]
    subprocess.run([*run, "dev1", "dev2", "pi1", "broken"], check=True)
    rows = {line.rsplit(" ", 1)[0]: line.rsplit(" ", 1)[1] for line in out.read_text().splitlines()
            if line and not line.startswith("#")}

    check("a running slot: up, not frozen, its memory and start time",
          [rows.get(f'{m}{{slot="dev1"}}') for m in ("worker_up", "worker_frozen", "worker_memory_bytes",
                                                     "worker_started_timestamp_seconds")],
          ["1", "0", "113999872", "1797509564"])
    check("a frozen slot (a paused task) is up and frozen", (rows.get('worker_up{slot="dev2"}'),
          rows.get('worker_frozen{slot="dev2"}')), ("1", "1"))
    check("a stopped slot is down, with no memory or start time",
          (rows.get('worker_up{slot="pi1"}'), 'worker_memory_bytes{slot="pi1"}' in rows,
           'worker_started_timestamp_seconds{slot="pi1"}' in rows), ("0", False, False))
    check("a slot systemctl cannot read gets no series: unknown, never down",
          [k for k in rows if 'slot="broken"' in k], [])
    check("the snapshot's age comes from its mtime; a slot without one has none",
          (rows.get('worker_snapshot_timestamp_seconds{slot="dev2"}'), 'worker_snapshot_timestamp_seconds{slot="dev1"}' in rows),
          ("1797900000", False))
    check("one info series per readable task.json, nulls as empty labels; a torn file is skipped",
          [k for k in rows if k.startswith("worker_task_info")],
          ['worker_task_info{slot="dev1",task="1688-row",repo="sammasak/nixos-config",issue="1688",pr="",'
           'harness="claude",session="8a543a8b-f394",state="running"}'])
    listed = subprocess.run([sys.executable, HERE / "worker-metrics.py", "--list"], check=True,
                            capture_output=True, text=True).stdout.split()
    check("--list names every metric the textfile declares",
          listed, [line.split()[2] for line in out.read_text().splitlines() if line.startswith("# TYPE")])
    check("no temp file left behind", sorted(p.name for p in root.iterdir()), ["systemctl", "worker.prom", "workers"])

sys.exit(1 if FAILED else 0)
