#!/usr/bin/env python3
import atexit
import fcntl
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Self

HERE = Path(__file__).resolve().parent
FAILED: list[str] = []
CHILDREN: list[int] = []
GONE_PID = 4194400

UNITS = {
    "dev1": "ActiveState=active\nFreezerState=running\nActiveEnterTimestamp=@1797509564\nMemoryCurrent=113999872\nCPUUsageNSec=7250000000\n",
    "dev2": "ActiveState=active\nFreezerState=frozen\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=385982464\n",
    "pi1": "ActiveState=inactive\nFreezerState=running\nActiveEnterTimestamp=@1797400000\nMemoryCurrent=[not set]\n",
    "dev4": "ActiveState=deactivating\nFreezerState=running\nActiveEnterTimestamp=@1797450000\nMemoryCurrent=8192\nCPUUsageNSec=99\n",
    "dev3": "ActiveState=active\nFreezerState=freezing\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=4096\n",
    "thaw": "ActiveState=active\nFreezerState=thawing\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=4096\n",
    "nest": "ActiveState=active\nFreezerState=frozen-by-parent\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=4096\n",
    "nesting": "ActiveState=active\nFreezerState=freezing-by-parent\nActiveEnterTimestamp=@1797500000\nMemoryCurrent=4096\n",
    "odd": "ActiveState=active\nFreezerState=melting\nActiveEnterTimestamp=@17975e5\nMemoryCurrent=\u00b2\nCPUUsageNSec=1e9\n",
    **{s: "ActiveState=active\nActiveEnterTimestamp=\nMemoryCurrent=[not set]\n" for s in ("crowd", "pids", "cgroups", "deep")},
}
FAKE_SYSTEMCTL = r"""import sys
names = [a.removeprefix("container@") for a in sys.argv[2:] if a.startswith("container@")]
if sys.argv[1] != "show" or "--timestamp=unix" not in sys.argv or "-pLoadState" not in sys.argv or "-pCPUUsageNSec" not in sys.argv or "fail" in names:
    sys.exit(1)
blocks = []
for name in names:
    if name == "broken":
        blocks.append(f"Id=container@{name}.service\nLoadState=error\n")
    elif name == "gone":
        blocks.append(f"Id=container@{name}.service\nLoadState=not-found\nActiveState=inactive\n")
    else:
        blocks.append(f"Id=container@{name}.service\nLoadState=loaded\nControlGroup=/{name}.service\n" + units.get(name, "ActiveState=inactive\nActiveEnterTimestamp=\nMemoryCurrent=[not set]\n"))
sys.stdout.write("\n".join(blocks))
"""
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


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


def git(*args: str | Path) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, env=GIT_ENV,
                   capture_output=True)


def checkout(work: Path, name: str, branch: str | None, commit: bool = False) -> Path:
    """A real git checkout at work/name/repo, on branch (None: main)."""
    repo = work / name / "repo"
    git("init", "-q", "-b", "main", repo)
    if commit:
        git("-C", repo, "commit", "-q", "--allow-empty", "-m", "init")
    if branch:
        git("-C", repo, "checkout", "-q", "-b", branch)
    return repo


def head(work: Path | bytes, name: str | bytes, body: bytes) -> Path:
    """A hand-written work/name/repo/.git/HEAD holding body."""
    git_dir = Path(os.fsdecode(os.path.join(os.fsencode(work), os.fsencode(name), b"repo", b".git")))
    git_dir.mkdir(parents=True)
    (git_dir / "HEAD").write_bytes(body)
    return git_dir / "HEAD"


def sleeper(cwd: Path) -> int:
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            os.chdir(cwd)
            os.write(w, b"x")
            time.sleep(600)
        finally:
            os._exit(0)
    os.close(w)
    ready = os.read(r, 1)
    os.close(r)
    CHILDREN.append(pid)
    if not ready:
        raise OSError(f"sleeper could not enter {cwd}")
    return pid


def locker(lock: Path, wait: bool) -> int:
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(r)
            fd = os.open(lock, os.O_RDONLY)
            if not wait:
                if os.fork() == 0:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    os._exit(0)
                os.wait()
            os.write(w, b"x")
            if wait:
                fcntl.flock(fd, fcntl.LOCK_EX)
            time.sleep(600)
        finally:
            os._exit(0)
    os.close(w)
    ready = os.read(r, 1)
    os.close(r)
    CHILDREN.append(pid)
    if not ready:
        raise OSError(f"locker could not open {lock}")
    return pid


def in_cgroup(cgroup: Path, *pids: int) -> None:
    cgroup.mkdir(parents=True, exist_ok=True)
    with (cgroup / "cgroup.procs").open("a") as f:
        f.writelines(f"{pid}\n" for pid in pids)


def task_rows(rows: dict[str, str], slot: str) -> list[str]:
    return sorted(k for k in rows if k.startswith(f'worker_task_info{{slot="{slot}"'))


def info(slot: str, repo: str, issue: str) -> str:
    return f'worker_task_info{{slot="{slot}",repo="{repo}",issue="{issue}"}}'


@atexit.register
def reap() -> None:
    for pid in CHILDREN:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cg = root / "cgroup"
    fake = root / "systemctl"
    fake.write_text("#!" + sys.executable + "\nunits = " + repr(UNITS) + "\n" + FAKE_SYSTEMCTL)
    fake.chmod(0o755)
    state = root / "workers"
    work1 = state / "dev1" / "home" / "work"
    work1.mkdir(parents=True)
    checkout(work1, "nixos-config-1761", "pool/nixos-config-1761")
    checkout(work1, "herman-12", "pool/herman-12")
    checkout(work1, "copy", "pool/herman-12")
    checkout(work1, "on-main", None)
    checkout(work1, "a3-pi-pickup", "pool/a3-pi-pickup")
    checkout(work1, "feature", "feature/pool/x-3")
    detached = checkout(work1, "detached", None, commit=True)
    git("-C", detached, "checkout", "-q", "--detach")
    git("-C", detached, "worktree", "add", "-q", "-b", "pool/worktree-5", work1 / "worktree" / "repo")
    (work1 / "plain").mkdir()
    (work1 / "notes.log").write_text("ref: refs/heads/pool/notes-1\n")
    checkout(work1, "leftover-9", "pool/leftover-9")
    deep_cwd = work1 / "nixos-config-1761" / "repo" / "a" / "b" / "c"
    deep_cwd.mkdir(parents=True)
    in_cgroup(cg / "dev1.service" / "payload", GONE_PID, sleeper(root))
    in_cgroup(cg / "dev1.service" / "payload" / "user.slice" / "session", sleeper(deep_cwd), sleeper(work1 / "herman-12" / "repo"))
    in_cgroup(cg / "dev1.service" / "payload" / "system.slice", sleeper(work1 / "copy" / "repo" / ".git"),
           *(sleeper(work1 / n / "repo") for n in ("on-main", "a3-pi-pickup", "feature", "detached", "worktree")))
    hostile = state / "dev2" / "home" / "work"
    hostile.mkdir(parents=True)
    host = root / "host"
    for kind in ("dir", "repo", "git", "head"):
        head(host, kind, f"ref: refs/heads/pool/via-{kind}-1\n".encode())
    (hostile / "dir-link").symlink_to(host / "dir")
    (hostile / "repo-link").mkdir()
    (hostile / "repo-link" / "repo").symlink_to(host / "repo" / "repo")
    (hostile / "git-link" / "repo").mkdir(parents=True)
    (hostile / "git-link" / "repo" / ".git").symlink_to(host / "git" / "repo" / ".git")
    (hostile / "head-link" / "repo" / ".git").mkdir(parents=True)
    (hostile / "head-link" / "repo" / ".git" / "HEAD").symlink_to(host / "head" / "repo" / ".git" / "HEAD")
    (hostile / "fifo" / "repo" / ".git").mkdir(parents=True)
    os.mkfifo(hostile / "fifo" / "repo" / ".git" / "HEAD")
    fifo = os.open(hostile / "fifo" / "repo" / ".git" / "HEAD", os.O_RDWR | os.O_NONBLOCK)
    os.write(fifo, b"ref: refs/heads/pool/fifo-1\n")
    head(hostile, "gitfile", b"ref: refs/heads/pool/gitfile-1\n").parent.rename(hostile / "gitfile" / "repo" / "dotgit")
    (hostile / "gitfile" / "repo" / ".git").write_text("ref: refs/heads/pool/gitfile-1\n")
    head(hostile, "dir-head", b"").unlink()
    (hostile / "dir-head" / "repo" / ".git" / "HEAD").mkdir()
    head(hostile, "no-head", b"").unlink()
    head(hostile, "ok", b"ref: refs/heads/pool/ok-7")
    for bad in (b"a\xff", b"x" * 201):
        head(hostile, bad, b"ref: refs/heads/pool/badname-1\n")
    malformed = {
        "trailing": b"ref: refs/heads/pool/x-1\nextra\n",
        "crlf": b"ref: refs/heads/pool/x-2\r\n",
        "space": b"ref: refs/heads/pool/x-3 \n",
        "zero": b"ref: refs/heads/pool/x-0\n",
        "leading-zero": b"ref: refs/heads/pool/x-01\n",
        "no-repo": b"ref: refs/heads/pool/-4\n",
        "no-issue": b"ref: refs/heads/pool/x-\n",
        "no-dash": b"ref: refs/heads/pool/x4\n",
        "letters": b"ref: refs/heads/pool/x-4a\n",
        "slash": b"ref: refs/heads/pool/a/b-5\n",
        "dot-repo": b"ref: refs/heads/pool/.x-6\n",
        "quote": b'ref: refs/heads/pool/x"y-6\n',
        "non-ascii": b"ref: refs/heads/pool/\xc3\xa5-6\n",
        "long-repo": b"ref: refs/heads/pool/" + b"r" * 101 + b"-7\n",
        "long-issue": b"ref: refs/heads/pool/x-" + b"9" * 11 + b"\n",
        "remote": b"ref: refs/remotes/pool/x-8\n",
        "no-prefix": b"refs/heads/pool/x-8\n",
        "sha": b"4326c7c04326c7c04326c7c04326c7c04326c7c0\n",
        "two-newlines": b"ref: refs/heads/pool/x-9\n\n",
    }
    for name, body in malformed.items():
        head(hostile, name, body)
    (hostile / "jump").symlink_to(work1 / "herman-12" / "repo")
    in_cgroup(cg / "dev2.service" / "payload", *(sleeper(d) for d in sorted(hostile.glob("*/repo"))), sleeper(hostile / "jump"))
    work3 = state / "dev3" / "home" / "work"
    head(work3, "longest", b"ref: refs/heads/pool/" + b"r" * 100 + b"-" + b"9" * 10 + b"\n")
    head(work3, "dashes", b"ref: refs/heads/pool/a-b--c-42\n")
    head(work3, "dots", b"ref: refs/heads/pool/a.b_c-9\n")
    head(work3, "d" * 200, b"ref: refs/heads/pool/name200-5\n")
    in_cgroup(cg / "dev3.service" / "payload", *(sleeper(d) for d in sorted(work3.glob("*/repo"))),
           sleeper(work1 / "nixos-config-1761" / "repo"))
    crowd = state / "crowd" / "home" / "work"
    for i in (j * 77 % 200 for j in range(200)):
        head(crowd, f"t{i:03}", f"ref: refs/heads/pool/r-{i + 100}\n".encode())
    for i in reversed(range(10)):
        head(crowd, f"a{i:02}", b"ref: refs/heads/pool/same-1\n")
    in_cgroup(cg / "crowd.service" / "payload", *(sleeper(d) for d in sorted(crowd.glob("*/repo"))))
    in_cgroup(cg / "dev4.service" / "payload", sleeper(checkout(state / "dev4" / "home" / "work", "stopped-3", "pool/stopped-3")))
    in_cgroup(cg / "pi1.service" / "payload", sleeper(work1 / "herman-12" / "repo"))
    work_p = state / "pids" / "home" / "work"
    in_cgroup(cg / "pids.service", sleeper(checkout(work_p, "early-3", "pool/early-3")))
    in_cgroup(cg / "pids.service" / "a", *[GONE_PID] * 1022)
    in_cgroup(cg / "pids.service" / "b", sleeper(checkout(work_p, "late-4", "pool/late-4")),
           sleeper(checkout(work_p, "later-5", "pool/later-5")))
    work_c = state / "cgroups" / "home" / "work"
    for i in range(300):
        (cg / "cgroups.service" / f"g{i:03}").mkdir(parents=True)
    in_cgroup(cg / "cgroups.service" / "g254", sleeper(checkout(work_c, "first-1", "pool/first-1")))
    in_cgroup(cg / "cgroups.service" / "g255", sleeper(checkout(work_c, "last-2", "pool/last-2")))
    work_d = state / "deep" / "home" / "work"
    for name, depth in (("near-6", 60), ("far-7", 61)):
        below = checkout(work_d, name, f"pool/{name}").joinpath(*["x"] * depth)
        below.mkdir(parents=True)
        in_cgroup(cg / "deep.service" / "payload", sleeper(below))
    stall = state / "stall" / "home" / "work" / "fifo" / "repo" / ".git"
    stall.mkdir(parents=True)
    os.mkfifo(stall / "HEAD")
    (state / "pi1" / "home").mkdir(parents=True)
    (state / "pi1" / "home" / "work").symlink_to(work1)
    (state / "alias").mkdir()
    (state / "alias" / "home").symlink_to(state / "dev1" / "home")
    head(state / "broken" / "home" / "work", "t", b"ref: refs/heads/pool/broken-1\n")
    (state / "empty" / "home" / "work").mkdir(parents=True)
    (state / "nowork" / "home").mkdir(parents=True)
    head(state / "gone" / "home" / "work", "t", b"ref: refs/heads/pool/gone-1\n")
    kept = state / "snapshots" / "kept"
    kept.mkdir(parents=True)
    (kept / "dev1-a.tar.zst").write_bytes(b"x" * 1000)
    (kept / "dev2-b.tar.zst").write_bytes(b"y" * 234)
    (host / "outside.tar.zst").write_bytes(b"z" * 5000)
    (kept / "link.tar.zst").symlink_to(host / "outside.tar.zst")
    (kept / "sub").mkdir()
    (kept / "sub" / "inner.tar.zst").write_bytes(b"w" * 7000)
    out = root / "worker.prom"
    run = [sys.executable, HERE / "worker-metrics.py", "--out", out, "--state-dir", state, "--systemctl", fake,
           "--cgroup-root", cg, "--proc", "/proc"]
    done = collect([*run, "dev1", "dev2", "dev3", "dev4", "pi1", "broken", "gone", "crowd", "alias", "pids", "cgroups", "deep", "thaw", "nest",
                    "nesting", "odd", "empty", "nowork"])
    os.close(fifo)
    check("a run over hostile slots exits 0 and writes worker.prom", (done.returncode, done.stderr[-400:], "written" if out.exists() else "missing"),
          (0, done.stderr[-400:], "written"))
    if FAILED:
        sys.exit(1)
    rows = dict(line.rpartition(" ")[::2] for line in out.read_text().splitlines() if line and not line.startswith("#"))

    check("worker_work_entries counts the entries directly in home/work, busy or not, running or stopped; no home/work"
          " is 0; a home or home/work that is a symlink, or a slot systemctl cannot read, gives no series (unknown)",
          {s: rows.get(f'worker_work_entries{{slot="{s}"}}') for s in ("dev1", "dev4", "empty", "nowork", "pi1", "alias", "broken")},
          {"dev1": str(len(os.listdir(work1))), "dev4": "1", "empty": "0", "nowork": "0", "pi1": None, "alias": None,
           "broken": None})
    named = {s: sorted(k.split('entry="')[1][:-2] for k in rows if k.startswith(f'worker_work_entry_info{{slot="{s}",'))
             for s in ("dev1", "dev4", "empty", "pi1", "alias", "crowd")}
    check("worker_work_entry_info names each plain-named entry in home/work, a stopped slot's too, at most 32 in name"
          " order; an empty work dir or a symlinked home or home/work names none (nixos-config acer dev1 and dev2, 28 Dec)",
          named, {"dev1": sorted(os.listdir(work1)), "dev4": ["stopped-3"], "empty": [], "pi1": [], "alias": [],
                  "crowd": sorted(os.listdir(crowd))[:32]})
    check("worker_kept_bytes and worker_kept_archives sum and count the regular files directly in snapshots/kept, one"
          " host series each with no slot label; a symlink to a file and a subdirectory's files are not counted",
          [rows.get(m) for m in ("worker_kept_bytes", "worker_kept_archives")], ["1234", "2"])
    check("a run with a kept directory names no kept line on stderr", "kept" in done.stderr, False)
    check("a running slot: up, not frozen, its memory, CPU used and start time",
          [rows.get(f'{m}{{slot="dev1"}}') for m in ("worker_up", "worker_frozen", "worker_memory_bytes",
                                                     "worker_cpu_usage_nanoseconds", "worker_started_timestamp_seconds")],
          ["1", "0", "113999872", "7250000000", "1797509564"])
    check("a frozen slot (a paused task) is up and frozen",
          {k: rows.get(k) for k in ('worker_up{slot="dev2"}', 'worker_frozen{slot="dev2"}')},
          {'worker_up{slot="dev2"}': "1", 'worker_frozen{slot="dev2"}': "1"})
    check("a slot systemd is still freezing counts as frozen", rows.get('worker_frozen{slot="dev3"}'), "1")
    check("a stopped slot is down and not frozen", [rows.get(f'{m}{{slot="pi1"}}') for m in ("worker_up", "worker_frozen")],
          ["0", "0"])
    check("a stopped slot, its MemoryCurrent [not set], has no memory series", rows.get('worker_memory_bytes{slot="pi1"}'), None)
    check("a stopping (deactivating) slot is down, with no memory, CPU or start time though systemd still reports them",
          [rows.get(f'{m}{{slot="dev4"}}') for m in ("worker_up", "worker_memory_bytes", "worker_cpu_usage_nanoseconds",
                                                     "worker_started_timestamp_seconds")],
          ["0", None, None, None])
    check("a stopped slot has no start time, though systemd keeps its last ActiveEnterTimestamp",
          rows.get('worker_started_timestamp_seconds{slot="pi1"}'), None)
    check("a slot systemctl cannot read or has not loaded gets no series at all, its tasks included",
          [k for k in rows if 'slot="broken"' in k or 'slot="gone"' in k], [])
    check("an unknown slot is named on stderr",
          [u for u in ("container@broken", "container@gone") if u not in done.stderr], [])
    check("a unit with no FreezerState has no frozen series", rows.get('worker_frozen{slot="crowd"}'), None)
    check("a slot systemd is thawing is not frozen", rows.get('worker_frozen{slot="thaw"}'), "0")
    check("a slot frozen or freezing by its parent slice counts as frozen",
          [rows.get(f'worker_frozen{{slot="{s}"}}') for s in ("nest", "nesting")], ["1", "1"])
    check("a FreezerState outside systemd's six, a MemoryCurrent, CPUUsageNSec or start time that is no plain integer, give no series",
          [k for k in rows if 'slot="odd"' in k], ['worker_up{slot="odd"}'])
    odd = [line for line in done.stderr.splitlines() if "container@odd" in line]
    check("each odd value is one stderr line naming the slot, the property and the value",
          [sum(f"{p}={v!r}" in line for line in odd) for p, v in
           (("FreezerState", "melting"), ("MemoryCurrent", "\u00b2"), ("CPUUsageNSec", "1e9"),
            ("ActiveEnterTimestamp", "@17975e5"))] + [len(odd)],
          [1, 1, 1, 1, 4])
    check("a finished task's leftover checkout, a pool branch no process in the slot works in, gives no series",
          [k for k in rows if 'repo="leftover"' in k], [])
    check("a checkout is busy while a process in the slot's cgroup tree has its cwd in it or below it (repo/a/b/c,"
          " repo/.git), a vanished pid skipped",
          [k for k in task_rows(rows, "dev1") if 'repo="nixos-config"' in k or 'repo="herman"' in k],
          [info("dev1", "herman", "12"), info("dev1", "nixos-config", "1761")])
    check("a stopped or stopping slot reports no task, even with a process in its checkout",
          task_rows(rows, "dev4") + task_rows(rows, "pi1"), [])
    check("a process whose cwd is outside the slot, in another slot's checkout or reached through a symlink in this"
          " slot, makes no task here",
          [k for k in task_rows(rows, "dev2") + task_rows(rows, "dev3") if 'repo="herman"' in k or 'repo="nixos-config"' in k], [])
    check("a slot's cgroup tree is read for at most 1024 pids, the 1024th counted and the 1025th not",
          task_rows(rows, "pids"), [info("pids", "early", "3"), info("pids", "late", "4")])
    check("a slot's cgroup tree is read for at most 256 cgroups, its own included, in name order",
          task_rows(rows, "cgroups"), [info("cgroups", "first", "1")])
    check("a cwd 63 directories below the slot's home counts and one 64 below does not",
          task_rows(rows, "deep"), [info("deep", "near", "6")])
    check("one info series per busy git checkout on a pool/<repo>-<N> branch, by slot, repo and issue, each value 1",
          {k: rows[k] for k in task_rows(rows, "dev1")},
          {info("dev1", "herman", "12"): "1", info("dev1", "nixos-config", "1761"): "1"})
    check("two checkouts on the same pool branch are one series, one line in the textfile",
          out.read_text().splitlines().count(info("dev1", "herman", "12") + " 1"), 1)
    check("a checkout on main, on a non-pool branch, on pool/<name> without a number, detached, or a linked worktree"
          " (.git a file), and a directory without a repo, give no series",
          [k for k in rows if any(f'repo="{r}"' in k for r in ("a3-pi-pickup", "a3-pi", "worktree", "x", "notes", "main"))], [])
    check("a slot whose home or home/work is a symlink (to dev1's) reports no tasks: the collector follows no guest symlink",
          [k for k in rows if k.startswith(('worker_task_info{slot="pi1"', 'worker_task_info{slot="alias"'))], [])
    for kind, part in (("dir", "home/work/<dir>"), ("repo", "<dir>/repo"), ("git", "repo/.git"), ("head", ".git/HEAD")):
        check(f"a guest's {part} that is a symlink to a host checkout gives no series: no-follow on {part.rpartition('/')[2]}",
              [k for k in rows if f'repo="via-{kind}"' in k], [])
    check("a FIFO HEAD is skipped even when it holds a pool ref: only a regular file is read",
          [k for k in rows if 'repo="fifo"' in k], [])
    check("a .git that is a file (a worktree gitfile), a HEAD that is a directory and a missing HEAD give no series",
          [k for k in rows if 'repo="gitfile"' in k], [])
    check("a checkout directory with a non-plain name is skipped", [k for k in rows if 'repo="badname"' in k], [])
    check("a hostile slot's only series is its one well-formed HEAD, written without a newline: every malformed ref is"
          " dropped, none of them a partial match", task_rows(rows, "dev2"), [info("dev2", "ok", "7")])
    check("repo is the part before the last '-', may hold dots, underscores and dashes, and is capped at 100 characters,"
          " the issue at 10 digits, from a checkout directory name of up to 200 characters",
          task_rows(rows, "dev3"),
          sorted([info("dev3", "a-b--c", "42"), info("dev3", "a.b_c", "9"), info("dev3", "r" * 100, "9" * 10),
                  info("dev3", "name200", "5")]))
    check("a slot reports at most 32 distinct tasks, the first by directory name whatever order the directory lists"
          " them in, duplicates not counted",
          task_rows(rows, "crowd"),
          sorted([info("crowd", "same", "1"), *(info("crowd", "r", str(i + 100)) for i in range(31))]))
    check("without --heavy-lock no slot has a worker_heavy_lock_open series",
          [k for k in rows if k.startswith("worker_heavy_lock_open")], [])
    lock = host / "heavy-work.lock"
    lock.touch()
    in_cgroup(cg / "thaw.service" / "payload", sleeper(root), locker(lock, wait=False))
    in_cgroup(cg / "nest.service" / "payload" / "user.slice", GONE_PID, locker(lock, wait=True))
    slots = ["dev1", "thaw", "nest", "nesting", "dev4", "pi1"]
    locked = collect([*run[:2], "--out", host / "lock.prom", *run[4:], "--heavy-lock", lock, *slots])
    got = dict(line.rpartition(" ")[::2] for line in (host / "lock.prom").read_text().splitlines()
               if line.startswith("worker_heavy_lock_open"))
    check("with --heavy-lock a running slot is 1 while a process in its cgroup tree holds the flock on the lock file, taken as the"
          " guests' wrapper takes it, by a child that locked the shared fd and exited (thaw), or waits for it (nest), 0 with processes that have other files open (dev1); a slot whose cgroup"
          " cannot be read (nesting) and a stopping or stopped one (dev4, pi1) have no series",
          (locked.returncode, {s: got.get(f'worker_heavy_lock_open{{slot="{s}"}}') for s in slots}),
          (0, {"dev1": "0", "thaw": "1", "nest": "1", "nesting": None, "dev4": None, "pi1": None}))
    spare = host / "spare.lock"
    spare.touch()
    second = collect([*run[:2], "--out", host / "lock.prom", *run[4:], "--heavy-lock", spare, "--heavy-lock", lock, *slots])
    got = dict(line.rpartition(" ")[::2] for line in (host / "lock.prom").read_text().splitlines()
               if line.startswith("worker_heavy_lock_open"))
    check("a slot holding or waiting on only the second lane has the lock open (#2226)",
          (second.returncode, {s: got.get(f'worker_heavy_lock_open{{slot="{s}"}}') for s in slots}),
          (0, {"dev1": "0", "thaw": "1", "nest": "1", "nesting": None, "dev4": None, "pi1": None}))
    missing = collect([*run[:2], "--out", host / "lock.prom", *run[4:], "--heavy-lock", host / "no.lock", "dev1"])
    check("a --heavy-lock file that cannot be read gives no worker_heavy_lock_open series, one stderr line, and the"
          " other series as before",
          (missing.returncode, "worker_heavy_lock_open{" in (host / "lock.prom").read_text(),
           'worker_up{slot="dev1"} 1' in (host / "lock.prom").read_text(), missing.stderr.count("heavy lock")),
          (0, False, True, 1))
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
    check("a FIFO HEAD with no writer is skipped without blocking the run, inside the unit's 10 s start timeout",
          (stalled.returncode, stalled.stderr, "written" if out.exists() else "missing"), (0, "", "written"))
    bare = root / "bare"
    bare.mkdir()
    missing = collect([sys.executable, HERE / "worker-metrics.py", "--out", out, "--state-dir", bare, "--systemctl", fake])
    check("a state dir with no snapshots/kept gives no kept series (unknown, never 0) and one stderr line",
          (missing.returncode, [line.split()[0] for line in out.read_text().splitlines() if line.startswith("worker_kept")],
           sum("kept archives unreadable" in line for line in missing.stderr.splitlines())), (0, [], 1))
    full = bare / "snapshots" / "kept"
    full.mkdir(parents=True)
    for i in range(1025):
        (full / f"dev1-{i}.tar.zst").write_bytes(b"z")
    over = collect([sys.executable, HERE / "worker-metrics.py", "--out", out, "--state-dir", bare, "--systemctl", fake])
    check("a kept directory over 1024 entries gives no kept series (unknown, never an undercount) and one stderr line",
          (over.returncode, [line.split()[0] for line in out.read_text().splitlines() if line.startswith("worker_kept")],
           sum("kept archives over 1024 entries" in line for line in over.stderr.splitlines())), (0, [], 1))
    shutil.rmtree(bare)
    check("a run without --heavy-lock writes no heavy lock series", [k for k in rows if k.startswith("worker_heavy_lock")], [])
    proc = root / "proc"
    proc.mkdir()
    lock = root / "heavy-work.lock"
    lock.touch()
    lst = lock.stat()
    key = f"{os.major(lst.st_dev):02x}:{os.minor(lst.st_dev):02x}:{lst.st_ino}"
    other = f"{os.major(lst.st_dev):02x}:{os.minor(lst.st_dev):02x}:{lst.st_ino + 1}"
    btime = int(time.time()) - 1000
    (proc / "stat").write_text(f"cpu  1 2 3\nbtime {btime}\nprocesses 9\n")
    tick = os.sysconf("SC_CLK_TCK")
    for pid, cgroup, since in ((5555, "/dev1.service/payload/user.slice", 400), (5556, "/dev1.servicex", 100),
                               (5557, "/dev1.service", 700), (6000, "/system.slice/nix-daemon.service", 900),
                               (8000, "/dev1.service/payload", None)):
        (proc / str(pid)).mkdir()
        (proc / str(pid) / "cgroup").write_text(f"0::{cgroup}\n")
        if since is not None:
            (proc / str(pid) / "stat").write_text(f"{pid} (flock) S " + " ".join(["0"] * 18 + [str(since * tick)]) + " 0 0\n")
    (proc / "9000").mkdir()
    (proc / "9000" / "cgroup").write_text("0::/system.slice/flake-check.service\n")
    (proc / "9000" / "stat").write_text("9000 (python3) S " + " ".join(["0"] * 18 + [str(1 * tick)]) + " 0 0\n")
    (proc / "7000").mkdir()
    (proc / "7000" / "stat").write_text("7000 (flock) S " + " ".join(["0"] * 18 + [str(10 * tick)]) + " 0\n")
    locked = [*run, "--proc", proc, "--heavy-lock", lock, "dev1", "pi1"]

    def lock_rows(lines: list[str]) -> tuple[int, str, dict[str, str]]:
        (proc / "locks").write_text("".join(f"{line}\n" for line in lines))
        done = collect(locked)
        got = {k: v for k, v in (line.rpartition(" ")[::2] for line in out.read_text().splitlines()
                                 if line.startswith("worker_heavy_lock"))}
        return done.returncode, done.stderr, got

    idle = lock_rows([f"1: FLOCK  ADVISORY  WRITE 4321 {key} 0 EOF", f"2: FLOCK  ADVISORY  WRITE 99 {other} 0 EOF",
                      f"2: -> FLOCK  ADVISORY  WRITE 5555 {other} 0 EOF"])
    check("a held heavy lock with no waiters: held 1, and 0 waiters and 0 wait for host and each active slot with a"
          " ControlGroup; a lock line on another inode is ignored",
          idle, (0, "", {'worker_heavy_lock_held{lane="heavy-work"}': "1",
                         'worker_heavy_lock_waiters{lane="heavy-work",waiter="host"}': "0",
                         'worker_heavy_lock_waiters{lane="heavy-work",waiter="dev1"}': "0",
                         'worker_heavy_lock_wait_seconds{lane="heavy-work",waiter="host"}': "0",
                         'worker_heavy_lock_wait_seconds{lane="heavy-work",waiter="dev1"}': "0",
                         'worker_heavy_lock_open{slot="dev1"}': "0"}))
    free = lock_rows([f"2: FLOCK  ADVISORY  WRITE 99 {other} 0 EOF"])
    check("a heavy lock nobody holds is held 0", free[2].get('worker_heavy_lock_held{lane="heavy-work"}'), "0")
    rc, err, busy = lock_rows([f"1: FLOCK  ADVISORY  WRITE 4321 {key} 0 EOF",
                               *(f"1: {' ' * n}-> FLOCK  ADVISORY  WRITE {pid} {key} 0 EOF"
                                 for n, pid in enumerate((5555, 5556, 5557, 6000, 7000, 8000, 9000))),
                               f"3: POSIX  ADVISORY  READ 77 {other} 0 EOF"])
    check("waiters are counted by the slot whose ControlGroup holds the blocked process's cgroup (itself or below it),"
          " else host: a sibling name, a host unit and a process whose cgroup is unreadable are host; the kernel's nested"
          " waiters, each indented one space more, all count",
          (rc, err, busy.get('worker_heavy_lock_held{lane="heavy-work"}'),
           {w: busy.get(f'worker_heavy_lock_waiters{{lane="heavy-work",waiter="{w}"}}') for w in ("host", "dev1", "pi1")}),
          (0, "", "1", {"host": "4", "dev1": "3", "pi1": None}))
    check("a slot with a process blocked on the lock has it open, the host has no such series",
          [(k, v) for k, v in busy.items() if k.startswith("worker_heavy_lock_open")], [('worker_heavy_lock_open{slot="dev1"}', "1")])
    ages = {w: int(busy.get(f'worker_heavy_lock_wait_seconds{{lane="heavy-work",waiter="{w}"}}', "-1")) for w in ("host", "dev1")}
    check("the wait is the age of the oldest waiter of the group from btime and its start ticks, one with no cgroup file"
          " in host; a waiter whose stat is unreadable, or that is no flock process (a long-lived python), counts but has"
          " no age",
          {w: a - want in (0, 1, 2, 3) for (w, a), want in zip(ages.items(), (990, 600), strict=True)}, {"host": True, "dev1": True})
    lane2 = root / "heavy-work-2.lock"
    lane2.touch()
    l2 = lane2.stat()
    key2 = f"{os.major(l2.st_dev):02x}:{os.minor(l2.st_dev):02x}:{l2.st_ino}"
    (proc / "locks").write_text("".join(f"{line}\n" for line in [
        f"1: FLOCK  ADVISORY  WRITE 4321 {key} 0 EOF", f"1: -> FLOCK  ADVISORY  WRITE 5555 {key} 0 EOF",
        f"2: -> FLOCK  ADVISORY  WRITE 5557 {key2} 0 EOF", f"2: -> FLOCK  ADVISORY  WRITE 6000 {key2} 0 EOF"]))
    two = collect([*run, "--proc", proc, "--heavy-lock", lock, "--heavy-lock", lane2, "dev1", "pi1"])
    got = {k: v for k, v in (line.rpartition(" ")[::2] for line in out.read_text().splitlines()
                             if line.startswith("worker_heavy_lock") and "waiter=\"pi1\"" not in line)}
    check("two --heavy-lock lanes: each has its own held, waiters and wait by its file's name (#2226), and a slot"
          " waiting on either lane has it open",
          (two.returncode, {k: v for k, v in got.items() if "wait_seconds" not in k}),
          (0, {'worker_heavy_lock_held{lane="heavy-work"}': "1", 'worker_heavy_lock_held{lane="heavy-work-2"}': "0",
               'worker_heavy_lock_waiters{lane="heavy-work",waiter="host"}': "0",
               'worker_heavy_lock_waiters{lane="heavy-work",waiter="dev1"}': "1",
               'worker_heavy_lock_waiters{lane="heavy-work-2",waiter="host"}': "1",
               'worker_heavy_lock_waiters{lane="heavy-work-2",waiter="dev1"}': "1",
               'worker_heavy_lock_open{slot="dev1"}': "1"}))
    lane2.unlink()
    half = collect([*run, "--proc", proc, "--heavy-lock", lock, "--heavy-lock", lane2, "dev1", "pi1"])
    check("a second lane whose file is missing gives no heavy lock series for any lane, one stderr line",
          (half.returncode, [line for line in out.read_text().splitlines() if line.startswith("worker_heavy_lock")],
           half.stderr.count("heavy lock")), (0, [], 1))
    (proc / "stat").write_text("cpu  1 2 3\nprocesses 9\n")
    noboot = collect(locked)
    check("a /proc/stat without btime gives no heavy lock series and one stderr line",
          ([line for line in out.read_text().splitlines() if line.startswith("worker_heavy_lock")],
           noboot.stderr.count("heavy lock")), ([], 1))
    lock.unlink()
    gone = collect(locked)
    check("a lock file that cannot be read gives no heavy lock series, one stderr line, and the rest of worker.prom",
          (gone.returncode, [line for line in out.read_text().splitlines() if line.startswith("worker_heavy_lock")],
           sum(line.startswith("worker-metrics: heavy lock ") and line.endswith(": unknown") for line in gone.stderr.splitlines()),
           'worker_up{slot="dev1"} 1' in out.read_text()), (0, [], 1, True))
    lock.touch()
    (proc / "locks").unlink()
    nolocks = collect(locked)
    check("an unreadable /proc/locks gives no heavy lock series and one stderr line",
          (nolocks.returncode, [line for line in out.read_text().splitlines() if line.startswith("worker_heavy_lock")],
           nolocks.stderr.count("heavy lock")), (0, [], 1))
    shutil.rmtree(proc)
    lock.unlink()
    out.unlink(missing_ok=True)
    listed = collect([sys.executable, HERE / "worker-metrics.py", "--list"])
    check("--list exits 0 and names every metric the textfile declares", (listed.returncode, listed.stdout.split()),
          (0, [line.split()[2] for line in text.splitlines() if line.startswith("# TYPE")]))
    spec = importlib.util.spec_from_file_location("worker_metrics", HERE / "worker-metrics.py")
    assert spec and spec.loader
    wm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wm)
    edge = state / "edge" / "home" / "work"
    head(edge, "exact", b"x" * wm.MAX_HEAD)
    head(edge, "over", b"x" * (wm.MAX_HEAD + 1))
    pool_ref = b"ref: refs/heads/pool/x-5\n"
    head(edge, "256", pool_ref + b"x" * (256 - len(pool_ref)))
    head(edge, "257", pool_ref + b"x" * (257 - len(pool_ref)))
    edge_fd = os.open(edge, os.O_RDONLY | os.O_DIRECTORY)
    try:
        check("a HEAD of exactly MAX_HEAD bytes is read and one byte more raises, so no guest file is read whole",
              [attempt(lambda n=n: len(wm.read_head(edge_fd, n)[1])) for n in ("exact", "over")],
              [wm.MAX_HEAD, "raised ValueError"])
        check("a HEAD of 256 bytes is read and one of 257 bytes raises, whatever MAX_HEAD says",
              [attempt(lambda n=n: len(wm.read_head(edge_fd, n)[1])) for n in ("256", "257")], [256, "raised ValueError"])
    finally:
        os.close(edge_fd)
    check("MAX_HEAD holds the longest pool ref the pattern accepts", wm.MAX_HEAD >= len("ref: refs/heads/pool/") + 100 + 1 + 10 + 1,
          True)
    check("a label value is escaped, so a slot name cannot write its own series",
          wm.series("worker_up", 1, slot='x"\\y\nworker_frozen{slot="dev9"} 1\n#'),
          r'worker_up{slot="x\"\\y\nworker_frozen{slot=\"dev9\"} 1\n#"} 1')
    check("a label is cut to 200 characters before it is escaped, so a cut leaves no dangling backslash",
          (wm.escape("r" * 300), wm.escape("r" * 199 + '"' + "tail")), ("r" * 200, "r" * 199 + '\\"'))
    check("a label with a lone surrogate renders as valid UTF-8, the surrogate as ?", attempt(lambda: wm.escape("w\ud800x")), "w?x")
    blocked = state / "blocked.prom"
    blocked.mkdir()
    check("a write that fails raises and leaves no temp file",
          (attempt(lambda: wm.write(str(blocked), "x")), sorted(p.name for p in state.iterdir() if "blocked" in p.name)),
          ("raised IsADirectoryError", ["blocked.prom"]))
    scan = state / "scan" / "home" / "work"
    scan.mkdir(parents=True)
    in_cgroup(cg / "scan.service", sleeper(scan))
    for i in range(wm.MAX_SCAN + 100):
        (scan / f"n{i:04}").touch()
        (scan / f"x?{i:04}").touch()
    scanned = [0]
    real_scandir = os.scandir

    class CountingScandir:
        def __init__(self, fd: int) -> None:
            self.entries = real_scandir(fd)
            self.counted = os.fstat(fd).st_ino == scan.stat().st_ino

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *exc: object) -> None:
            self.entries.close()

        def __iter__(self) -> Self:
            return self

        def __next__(self) -> os.DirEntry[str]:
            entry = next(self.entries)
            scanned[0] += self.counted
            return entry

    os.scandir = CountingScandir
    try:
        wm.tasks(state / "scan" / "home", str(cg / "scan.service"), "/proc")
    finally:
        os.scandir = real_scandir
    check("a busy slot's home/work is read for at most 1024 entries, plain names or not", scanned[0], 1024)
    check("no temp file left behind", sorted(p.name for p in root.iterdir()), ["cgroup", "host", "systemctl", "workers"])

sys.exit(1 if FAILED else 0)
