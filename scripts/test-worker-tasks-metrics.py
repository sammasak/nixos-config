"""worker-tasks-metrics turns each slot's `worker-assign SLOT --list` and `systemctl show` into one textfile.

test-worker-tasks-metrics.py COLLECTOR: runs COLLECTOR against a fake worker-assign and a fake systemctl (executables
in a tmpdir that print fixture files) and a fixture state dir, and checks the rows it writes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

COLLECTOR = sys.argv[1]
failures = 0
SESSION = "0b6e0a52-1f0e-4a8e-9a43-3f2a0d0c5c11"


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def fake(path: Path, body: str) -> str:
    path.write_text(f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n{body}")
    path.chmod(0o755)
    return str(path)


def row(tid: str, state: str, **over: object) -> dict[str, object]:
    r: dict[str, object] = {"id": tid, "state": state, "repo": "sammasak/nixos-config", "issue": 1688,
                            "branch": f"pool/{tid}", "harness": "claude", "session": SESSION}
    r.update(over)
    return r


with tempfile.TemporaryDirectory() as t:
    root = Path(t)
    fixtures = root / "fixtures"
    fixtures.mkdir()
    state = root / "state"
    (state / "snapshots").mkdir(parents=True)
    snap = state / "snapshots" / "dev1.tar.zst"
    snap.write_bytes(b"")
    os.utime(snap, (1797000000, 1797000000))
    config = root / "worker-assign.json"
    config.write_text(json.dumps({"stateDir": str(state), "slots": ["dev1", "dev2", "dev3"],
                                  "lockDir": str(root / "locks")}))
    assign = fake(root / "worker-assign", f"""
args = sys.argv[1:]
assert args[1:] == ["--list", "--config", {str(config)!r}], args
f = Path({str(fixtures)!r}, args[0] + ".jsonl")
if not f.exists():
    print("worker-assign: no such home", file=sys.stderr)
    sys.exit(1)
sys.stdout.write(f.read_text())
""")
    systemctl = fake(root / "systemctl", f"""
args = sys.argv[1:]
assert args[0] == "show" and args[-1] == "--timestamp=unix", args
sys.stdout.write(Path({str(fixtures)!r}, args[1] + ".show").read_text())
""")
    (fixtures / "dev1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
        row("t1", "working"),
        row("t2", "done", session=None),
        {"id": "junk", "state": "unreadable"},
        row("t4", "paused", harness="pi", session=None, repo='odd"repo\\x'),
    ]))
    (fixtures / "dev2.jsonl").write_text(json.dumps(row("t5", "moving")) + "\n")
    (fixtures / "container@dev1.service.show").write_text(
        "FreezerState=frozen\nActiveState=active\nActiveEnterTimestamp=@1797875432\nMemoryCurrent=109035520\n")
    (fixtures / "container@dev2.service.show").write_text(
        "FreezerState=freezing\nActiveState=active\nActiveEnterTimestamp=@1797800000\nMemoryCurrent=[not set]\n")
    (fixtures / "container@dev3.service.show").write_text(
        "FreezerState=running\nActiveState=inactive\nActiveEnterTimestamp=@1797000000\n"
        "MemoryCurrent=18446744073709551615\n")
    out = root / "textfile" / "workers.prom"
    out.parent.mkdir()
    p = subprocess.run([sys.executable, "-I", COLLECTOR, "--out", str(out), "--config", str(config), "--assign",
                        assign, "--systemctl", systemctl], capture_output=True, text=True, timeout=60)
    text = out.read_text() if out.exists() else ""
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    print(p.stdout + p.stderr, end="")

    def has(line: str) -> bool:
        return line in lines

    check(p.returncode == 0, f"the collector exits 0 ({p.returncode})")
    check(has('worker_task_info{slot="dev1",task="t1",repo="sammasak/nixos-config",issue="1688",branch="pool/t1",'
              'harness="claude",session="0b6e0a52",state="working"} 1'),
          "a working task is one info row, its session cut to 8 chars")
    check(has('worker_task_info{slot="dev1",task="t4",repo="odd\\"repo\\\\x",issue="1688",branch="pool/t4",'
              'harness="pi",session="",state="paused"} 1'),
          "a pi task with no session has an empty session label, and label values are escaped")
    check(has('worker_task_info{slot="dev2",task="t5",repo="sammasak/nixos-config",issue="1688",branch="pool/t5",'
              'harness="claude",session="0b6e0a52",state="moving"} 1'), "a second slot's task is listed")
    check(not any('task="t2"' in line for line in lines), "a done task has no row")
    check(has('worker_task_info{slot="dev1",task="junk",repo="",issue="",branch="",harness="",session="",'
              'state="unreadable"} 1'), "an unreadable entry is a row with state unreadable and empty labels")
    check(has('worker_slot_up{slot="dev1"} 1') and has('worker_slot_up{slot="dev2"} 1')
          and has('worker_slot_up{slot="dev3"} 0'), "a slot whose list fails is up 0, the others 1")
    check(not any('slot="dev3"' in line and line.startswith("worker_task_info") for line in lines),
          "a slot whose list fails has no task rows")
    check(has('worker_slot_frozen{slot="dev1"} 1') and has('worker_slot_frozen{slot="dev2"} 1')
          and has('worker_slot_frozen{slot="dev3"} 0'), "frozen and freezing are frozen, running is not")
    check(has('worker_slot_memory_bytes{slot="dev1"} 109035520')
          and not any(line.startswith('worker_slot_memory_bytes{slot="dev2"}') for line in lines)
          and not any(line.startswith('worker_slot_memory_bytes{slot="dev3"}') for line in lines),
          "memory is read, and omitted when [not set] or infinity")
    check(has('worker_slot_active_since_seconds{slot="dev1"} 1797875432')
          and has('worker_slot_active_since_seconds{slot="dev2"} 1797800000')
          and not any(line.startswith('worker_slot_active_since_seconds{slot="dev3"}') for line in lines),
          "active since is the unix ActiveEnterTimestamp, omitted for a slot not active")
    check(has('worker_slot_snapshot_timestamp_seconds{slot="dev1"} 1797000000')
          and not any(line.startswith("worker_slot_snapshot_timestamp_seconds{slot=\"dev2\"") for line in lines),
          "the snapshot's mtime is read, and omitted when the slot has none")
    check(any(line.startswith("worker_tasks_last_run_timestamp_seconds ") for line in lines),
          "the run's own timestamp is written")
    check(sorted(os.listdir(out.parent)) == ["workers.prom"], "the write is atomic: no temp file is left")

    listed = subprocess.run([sys.executable, "-I", COLLECTOR, "--list"], capture_output=True, text=True, timeout=30)
    emitted = {line.split("{")[0].split(" ")[0] for line in lines}
    names = listed.stdout.split()
    check(listed.returncode == 0 and len(names) == 7 and emitted == set(names)
          and all(f"# TYPE {n} gauge" in text for n in names),
          f"--list prints the 7 metric names, each emitted and typed ({names})")

sys.exit(1 if failures else 0)
