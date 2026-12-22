#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Self

HERE = Path(__file__).resolve().parent
FAILED: list[str] = []

UNITS = {
    "dev1": "ActiveState=active\nFreezerState=running\nActiveEnterTimestamp=@1797509564\nMemoryCurrent=113999872\n",
    "dev2": "ActiveState=active\nFreezerState=frozen\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=385982464\n",
    "pi1": "ActiveState=inactive\nFreezerState=running\nActiveEnterTimestamp=@1797400000\nMemoryCurrent=[not set]\n",
    "dev4": "ActiveState=deactivating\nFreezerState=running\nActiveEnterTimestamp=@1797450000\nMemoryCurrent=8192\n",
    "dev3": "ActiveState=active\nFreezerState=freezing\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=4096\n",
}
TASK = {"schema": 1, "id": "1688-row", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/1688-row",
        "base": "4326c7c0", "pr": None, "check": "worker-metrics", "harness": "claude", "session": "8a543a8b-f394",
        "host": "acer-swift", "slot": "dev1", "state": "running", "paused_reason": None}
FAKE_SYSTEMCTL = r"""import sys
names = [a.removeprefix("container@") for a in sys.argv[2:] if a.startswith("container@")]
if sys.argv[1] != "show" or "--timestamp=unix" not in sys.argv or "-pLoadState" not in sys.argv or "fail" in names:
    sys.exit(1)
blocks = []
for name in names:
    if name == "broken":
        blocks.append(f"Id=container@{name}.service\nLoadState=error\n")
    elif name == "gone":
        blocks.append(f"Id=container@{name}.service\nLoadState=not-found\nActiveState=inactive\n")
    else:
        blocks.append(f"Id=container@{name}.service\nLoadState=loaded\n" + units.get(name, "ActiveState=inactive\nActiveEnterTimestamp=\nMemoryCurrent=[not set]\n"))
sys.stdout.write("\n".join(blocks))
"""


def check(name: str, got: object, want: object) -> None:
    if got == want:
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


def collect(args: list[str | Path], timeout: int = 20, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """args' run, or one that hung past timeout as rc -9 with why on stderr, so a check names it."""
    try:
        return subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, -9, "", f"timed out after {timeout} s")


def attempt(fn: Callable[[], object]) -> object:
    """fn's result, or the name of what it raised, so a check names it."""
    try:
        return fn()
    except (ArithmeticError, AttributeError, LookupError, OSError, TypeError, ValueError) as e:
        return f"raised {type(e).__name__}"


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    fake = root / "systemctl"
    fake.write_text("#!" + sys.executable + "\nunits = " + repr(UNITS) + "\n" + FAKE_SYSTEMCTL)
    fake.chmod(0o755)
    state = root / "workers"
    (state / "dev1" / "home" / "work" / "1688-row").mkdir(parents=True)
    (state / "dev1" / "home" / "work" / "1688-row" / "task.json").write_text(json.dumps(TASK))
    (state / "dev1" / "home" / "work" / "torn").mkdir()
    (state / "dev1" / "home" / "work" / "torn" / "task.json").write_text('{"id": ')
    (state / "dev2" / "home" / "work").mkdir(parents=True)
    secret = root / "host-secret.json"
    secret.write_text(json.dumps({"id": "leak", "repo": "host-only"}))
    hostile = state / "dev2" / "home" / "work"
    (hostile / "link").symlink_to(state / "dev1" / "home" / "work" / "1688-row")
    (hostile / "nested").mkdir()
    (hostile / "nested" / "task.json").write_text("[" * 60000)
    for bad in (b"a\xff", b"a\xfe", b"x" * 201):
        os.mkdir(bytes(hostile) + b"/" + bad)
        (Path(os.fsdecode(bytes(hostile) + b"/" + bad)) / "task.json").write_text(json.dumps(TASK))
    for i in range(40):
        (state / "crowd" / "home" / "work" / f"t{i:02}").mkdir(parents=True)
        (state / "crowd" / "home" / "work" / f"t{i:02}" / "task.json").write_text("{}")
    (hostile / "linked-file").mkdir()
    (hostile / "linked-file" / "task.json").symlink_to(secret)
    (hostile / "fifo").mkdir()
    os.mkfifo(hostile / "fifo" / "task.json")
    fifo = os.open(hostile / "fifo" / "task.json", os.O_RDWR | os.O_NONBLOCK)
    os.write(fifo, json.dumps(TASK).encode())
    (hostile / "huge").mkdir()
    (hostile / "huge" / "task.json").write_text(json.dumps(TASK) + " " * 70000)
    (hostile / "surrogate").mkdir()
    (hostile / "surrogate" / "task.json").write_text('{"id": "\\ud800", "repo": "\\ud800"}')
    (hostile / "copy").mkdir()
    (hostile / "copy" / "task.json").write_text(json.dumps({**TASK, "id": "surrogate"}))
    (state / "dev3" / "home" / "work" / "long").mkdir(parents=True)
    (state / "dev3" / "home" / "work" / "long" / "task.json").write_text(json.dumps({**TASK, "repo": "r" * 300}))
    (state / "dev3" / "home" / "work" / "quote").mkdir()
    (state / "dev3" / "home" / "work" / "quote" / "task.json").write_text(json.dumps({**TASK, "repo": "r" * 199 + '"'}))
    (state / "dev3" / "home" / "work" / "escape").mkdir()
    (state / "dev3" / "home" / "work" / "escape" / "task.json").write_text(
        json.dumps({**TASK, "repo": 'x"\\y\nworker_frozen{slot="dev9"} 1\n#'}))
    (state / "stall" / "home" / "work" / "fifo").mkdir(parents=True)
    os.mkfifo(state / "stall" / "home" / "work" / "fifo" / "task.json")
    for name, body in (("list", "[]"), ("number", "1")):
        (state / "shapes" / "home" / "work" / name).mkdir(parents=True)
        (state / "shapes" / "home" / "work" / name / "task.json").write_text(body)
    for name, size in (("exact", 64 * 1024), ("over", 64 * 1024 + 1)):
        (state / "edge" / "home" / "work" / name).mkdir(parents=True)
        (state / "edge" / "home" / "work" / name / "task.json").write_text(json.dumps(TASK).ljust(size))
    (state / "pi1" / "home").mkdir(parents=True)
    (state / "pi1" / "home" / "work").symlink_to(state / "dev1" / "home" / "work")
    (state / "alias").mkdir()
    (state / "alias" / "home").symlink_to(state / "dev1" / "home")
    (state / "broken" / "home" / "work" / "t").mkdir(parents=True)
    (state / "broken" / "home" / "work" / "t" / "task.json").write_text(json.dumps(TASK))
    (state / "snapshots").mkdir()
    for slot in ("dev2", "broken", "gone"):
        snap = state / "snapshots" / f"{slot}.tar.zst"
        snap.write_bytes(b"")
        os.utime(snap, (1797900000, 1797900000))
    out = root / "worker.prom"
    run = [sys.executable, HERE / "worker-metrics.py", "--out", out, "--state-dir", state, "--systemctl", fake]
    done = collect([*run, "dev1", "dev2", "dev3", "dev4", "pi1", "broken", "gone", "crowd", "alias"])
    os.close(fifo)
    check("a run over hostile slots exits 0 and writes worker.prom", (done.returncode, done.stderr[-400:], "written" if out.exists() else "missing"),
          (0, done.stderr[-400:], "written"))
    if FAILED:
        sys.exit(1)
    rows = dict(line.rpartition(" ")[::2] for line in out.read_text().splitlines() if line and not line.startswith("#"))

    check("a running slot: up, not frozen, its memory and start time",
          [rows.get(f'{m}{{slot="dev1"}}') for m in ("worker_up", "worker_frozen", "worker_memory_bytes",
                                                     "worker_started_timestamp_seconds")],
          ["1", "0", "113999872", "1797509564"])
    check("a frozen slot (a paused task) is up and frozen",
          {k: rows.get(k) for k in ('worker_up{slot="dev2"}', 'worker_frozen{slot="dev2"}')},
          {'worker_up{slot="dev2"}': "1", 'worker_frozen{slot="dev2"}': "1"})
    check("a slot systemd is still freezing counts as frozen", rows.get('worker_frozen{slot="dev3"}'), "1")
    check("a stopped slot is down and not frozen", [rows.get(f'{m}{{slot="pi1"}}') for m in ("worker_up", "worker_frozen")],
          ["0", "0"])
    check("a stopped slot, its MemoryCurrent [not set], has no memory series", rows.get('worker_memory_bytes{slot="pi1"}'), None)
    check("a stopping (deactivating) slot is down, with no memory or start time though systemd still reports both",
          [rows.get(f'{m}{{slot="dev4"}}') for m in ("worker_up", "worker_memory_bytes", "worker_started_timestamp_seconds")],
          ["0", None, None])
    check("a stopped slot has no start time, though systemd keeps its last ActiveEnterTimestamp",
          rows.get('worker_started_timestamp_seconds{slot="pi1"}'), None)
    check("a slot systemctl cannot read or has not loaded gets no series at all, its snapshot and tasks included",
          [k for k in rows if 'slot="broken"' in k or 'slot="gone"' in k], [])
    check("an unknown slot is named on stderr",
          [u for u in ("container@broken", "container@gone") if u not in done.stderr], [])
    check("a unit with no FreezerState has no frozen series", rows.get('worker_frozen{slot="crowd"}'), None)
    check("the snapshot's age comes from its mtime; a slot without one has none",
          {s: rows.get(f'worker_snapshot_timestamp_seconds{{slot="{s}"}}') for s in ("dev2", "dev1")},
          {"dev2": "1797900000", "dev1": None})
    check("one info series per readable task.json, nulls as empty labels; a torn file is skipped",
          [k for k in rows if k.startswith('worker_task_info{slot="dev1"')],
          [('worker_task_info{slot="dev1",task="1688-row",repo="sammasak/nixos-config",issue="1688",pr="",'
            'harness="claude",session="8a543a8b-f394",state="running"}')])
    check("a slot whose home or home/work is a symlink (to dev1's) reports no tasks: the collector follows no guest symlink",
          [k for k in rows if k.startswith(('worker_task_info{slot="pi1"', 'worker_task_info{slot="alias"'))], [])
    check("a slot counts at most 32 task directories, the first by name",
          max(k for k in rows if k.startswith('worker_task_info{slot="crowd"')).split('task="')[1][:3], "t31")
    check("a guest's symlinks, FIFO, oversized or deeply nested file and non-plain names are skipped; labels are valid"
          " UTF-8, keyed by directory",
          sorted(k for k in rows if k.startswith('worker_task_info{slot="dev2"')),
          [('worker_task_info{slot="dev2",task="copy",repo="sammasak/nixos-config",issue="1688",pr="",'
            'harness="claude",session="8a543a8b-f394",state="running"}'),
           'worker_task_info{slot="dev2",task="surrogate",repo="?",issue="",pr="",harness="",session="",state=""}'])
    check("a FIFO task.json is skipped even when it holds valid JSON: only a regular file is read",
          [k for k in rows if 'task="fifo"' in k], [])
    check("a task.json over 64 KiB is skipped even when its first 64 KiB decode", [k for k in rows if 'task="huge"' in k], [])
    check("a label is cut to 200 characters",
          [k.split('repo="')[1].split('"')[0] for k in rows if k.startswith('worker_task_info{slot="dev3",task="long"')],
          ["r" * 200])
    tail = ',issue="1688",pr="",harness="claude",session="8a543a8b-f394",state="running"}'
    check("a label is cut before it is escaped, so a cut leaves no dangling backslash",
          [k for k in rows if 'task="quote"' in k],
          ['worker_task_info{slot="dev3",task="quote",repo="' + "r" * 199 + '\\""' + tail])
    check("a task label's backslash, quote and newline are escaped, so a guest cannot write its own series",
          [k for k in rows if 'task="escape"' in k],
          [r'worker_task_info{slot="dev3",task="escape",repo="x\"\\y\nworker_frozen{slot=\"dev9\"} 1\n#"' + tail])
    text = out.read_text(encoding="utf-8")
    drop = [sys.executable, HERE / "worker-metrics.py", "--drop-stale", out]
    after = {}
    for result in ("success", "timeout"):
        dropped = collect(drop, env={**os.environ, "SERVICE_RESULT": result})
        after[result] = (dropped.returncode, "kept" if out.exists() else "removed")
    check("--drop-stale exits 0, keeps worker.prom after a successful run and removes it after a killed one",
          after, {"success": (0, "kept"), "timeout": (0, "removed")})
    out.write_text(text)
    failed = collect([*run, "dev1", "fail"])
    check("a failing systemctl exits 1, says why and leaves no worker.prom",
          (failed.returncode, failed.stderr.split(": ")[1:3], "kept" if out.exists() else "removed"),
          (1, ["systemctl show", "rc 1"], "removed"))
    stalled = collect([*run, "stall"], timeout=10)
    check("a FIFO task.json with no writer is skipped without blocking the run, inside the unit's 10 s start timeout",
          (stalled.returncode, stalled.stderr, "written" if out.exists() else "missing"), (0, "", "written"))
    out.unlink(missing_ok=True)
    listed = collect([sys.executable, HERE / "worker-metrics.py", "--list"])
    check("--list exits 0 and names every metric the textfile declares", (listed.returncode, listed.stdout.split()),
          (0, [line.split()[2] for line in text.splitlines() if line.startswith("# TYPE")]))
    spec = importlib.util.spec_from_file_location("worker_metrics", HERE / "worker-metrics.py")
    assert spec and spec.loader
    wm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wm)
    check("a task.json that decodes to JSON but not an object (a list, a number) is skipped",
          attempt(lambda: wm.tasks(state / "shapes" / "home")), [])
    check("a task.json of exactly 64 KiB is read and one byte more is skipped",
          attempt(lambda: [t["task"] for t in wm.tasks(state / "edge" / "home")]), ["exact"])
    blocked = state / "blocked.prom"
    blocked.mkdir()
    check("a write that fails raises and leaves no temp file",
          (attempt(lambda: wm.write(str(blocked), "x")), Path(f"{blocked}.tmp").exists()), ("raised IsADirectoryError", False))
    scan = state / "scan" / "home" / "work"
    scan.mkdir(parents=True)
    for i in range(wm.MAX_SCAN + 100):
        (scan / f"n{i:04}").touch()
        (scan / f"x?{i:04}").touch()
    scanned = [0]
    real_scandir = os.scandir

    class CountingScandir:
        def __init__(self, fd: int) -> None:
            self.entries = real_scandir(fd)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *exc: object) -> None:
            self.entries.close()

        def __iter__(self) -> Self:
            return self

        def __next__(self) -> os.DirEntry[str]:
            entry = next(self.entries)
            scanned[0] += 1
            return entry

    os.scandir = CountingScandir
    try:
        wm.tasks(state / "scan" / "home")
    finally:
        os.scandir = real_scandir
    check("a slot's home/work is read for at most 1024 entries, plain names or not", scanned[0], 1024)
    check("no temp file left behind", sorted(p.name for p in root.iterdir()), ["host-secret.json", "systemctl", "workers"])

sys.exit(1 if FAILED else 0)
