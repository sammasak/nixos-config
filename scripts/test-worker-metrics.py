#!/usr/bin/env python3
import importlib.util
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


def task_rows(rows: dict[str, str], slot: str) -> list[str]:
    return sorted(k for k in rows if k.startswith(f'worker_task_info{{slot="{slot}"'))


def info(slot: str, repo: str, issue: str) -> str:
    return f'worker_task_info{{slot="{slot}",repo="{repo}",issue="{issue}"}}'


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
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
    work3 = state / "dev3" / "home" / "work"
    head(work3, "longest", b"ref: refs/heads/pool/" + b"r" * 100 + b"-" + b"9" * 10 + b"\n")
    head(work3, "dashes", b"ref: refs/heads/pool/a-b--c-42\n")
    head(work3, "dots", b"ref: refs/heads/pool/a.b_c-9\n")
    head(work3, "d" * 200, b"ref: refs/heads/pool/name200-5\n")
    crowd = state / "crowd" / "home" / "work"
    for i in (j * 77 % 200 for j in range(200)):
        head(crowd, f"t{i:03}", f"ref: refs/heads/pool/r-{i + 100}\n".encode())
    for i in reversed(range(10)):
        head(crowd, f"a{i:02}", b"ref: refs/heads/pool/same-1\n")
    stall = state / "stall" / "home" / "work" / "fifo" / "repo" / ".git"
    stall.mkdir(parents=True)
    os.mkfifo(stall / "HEAD")
    (state / "pi1" / "home").mkdir(parents=True)
    (state / "pi1" / "home" / "work").symlink_to(work1)
    (state / "alias").mkdir()
    (state / "alias" / "home").symlink_to(state / "dev1" / "home")
    head(state / "broken" / "home" / "work", "t", b"ref: refs/heads/pool/broken-1\n")
    head(state / "gone" / "home" / "work", "t", b"ref: refs/heads/pool/gone-1\n")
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
    check("a slot systemctl cannot read or has not loaded gets no series at all, its tasks included",
          [k for k in rows if 'slot="broken"' in k or 'slot="gone"' in k], [])
    check("an unknown slot is named on stderr",
          [u for u in ("container@broken", "container@gone") if u not in done.stderr], [])
    check("a unit with no FreezerState has no frozen series", rows.get('worker_frozen{slot="crowd"}'), None)
    check("one info series per git checkout on a pool/<repo>-<N> branch, by slot, repo and issue, each value 1",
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
              [attempt(lambda n=n: len(wm.read_head(edge_fd, n))) for n in ("exact", "over")],
              [wm.MAX_HEAD, "raised ValueError"])
        check("a HEAD of 256 bytes is read and one of 257 bytes raises, whatever MAX_HEAD says",
              [attempt(lambda n=n: len(wm.read_head(edge_fd, n))) for n in ("256", "257")], [256, "raised ValueError"])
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
    check("no temp file left behind", sorted(p.name for p in root.iterdir()), ["host", "systemctl", "workers"])

sys.exit(1 if FAILED else 0)
