"""worker-reset discards a slot's task dirs only when the slot's snapshot holds every byte of each.

test-worker-reset.py PROGRAM TAR: each case plants a slot's work/ (git repos, a snapshot made by TAR, the tar line
of the slot's worker-snapshot unit with its exclusions, the container's cgroup.events, the slot's lock) and runs
PROGRAM WORK SNAPSHOT EVENTS LOCK; a refusal must exit 1 and leave every file in place, byte for byte.
"""

from __future__ import annotations

import fcntl
import json
import mmap
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROGRAM, TAR = sys.argv[1], shlex.split(sys.argv[2])
FROZEN, THAWED = "populated 1\nfrozen 1\n", "populated 1\nfrozen 0\n"
BUILD = {"target", "node_modules", ".direnv", ".devenv"}
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def commit(repo: Path, *paths: str) -> None:
    git(repo, "add", "-f", *paths)
    git(repo, "commit", "-q", "-m", "c")


def task(work: Path, tid: str = "t1") -> Path:
    repo = work / tid / "repo"
    git(work, "init", "-q", "-b", "main", str(repo))
    (repo / "a.txt").write_text("one\n")
    commit(repo, "a.txt")
    (work / tid / "task.json").write_text(json.dumps({"id": tid}) + "\n")
    (work / tid / "HANDOFF.md").write_text("# Handoff\n")
    return repo


def ignore(repo: Path, patterns: str) -> None:
    (repo / ".gitignore").write_text(patterns)
    commit(repo, ".gitignore")


def nested(repo: Path, where: str) -> Path:
    dep = repo / where
    git(repo, "init", "-q", "-b", "main", str(dep))
    (dep / "d.txt").write_text("local only\n")
    commit(dep, "d.txt")
    return dep


def bare(repo: Path, at: Path, *keep: str) -> Path:
    git(repo, "init", "-q", "--bare", str(at))
    git(repo, "push", "-q", str(at), "HEAD:refs/heads/only")
    for p in at.iterdir():
        if p.name not in keep:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    return at


def snapshot(home: Path, *tids: str, later: float = 0) -> None:
    sessions = home / "sessions"
    sessions.write_bytes(b"")
    argv = [a.replace("%i", tids[0]) for a in TAR]
    for flag, value in (("-cf", home / "slot.tar.zst"), ("-C", home), ("-T", sessions)):
        argv[argv.index(flag) + 1] = str(value)
    subprocess.run([*argv, *(f"work/{t}" for t in tids[1:])], check=True)
    if later:
        os.utime(home / "slot.tar.zst", (time.time() + later,) * 2)


def held(home: Path) -> str:
    return subprocess.run(["tar", "--zstd", "-tf", str(home / "slot.tar.zst")], capture_output=True, text=True).stdout


def content(p: Path) -> str:
    try:
        return os.readlink(p) if p.is_symlink() else p.read_text(errors="replace") if p.is_file() else "dir"
    except OSError:
        return "unreadable"


def files(work: Path) -> list[tuple[str, str]]:
    return sorted((str(p.relative_to(work)), content(p)) for p in work.rglob("*"))


def run(home: Path, events: str | None = FROZEN) -> tuple[int, str, list[tuple[str, str]], list[tuple[str, str]]]:
    ev = home / "cgroup.events"
    if events is not None:
        ev.write_text(events)
    work = home / "work"
    before = files(work)
    p = subprocess.run([PROGRAM, str(work), str(home / "slot.tar.zst"), str(ev), str(home / "slot.lock")],
                       capture_output=True, text=True, errors="replace", timeout=120)
    return p.returncode, (p.stdout + p.stderr).replace(str(home), "HOME"), before, files(work)


def kept(name: str, home: Path, *needles: str, events: str | None = FROZEN) -> None:
    rc, out, before, after = run(home, events)
    check(rc == 1 and before == after and all(n in out for n in needles), f"{name} ({rc}, {out!r})")


def gone(name: str, home: Path, events: str | None = FROZEN) -> None:
    rc, out, before, after = run(home, events)
    check(rc == 0 and after == [] and (home / "work").is_dir(), f"{name} ({rc}, {out!r}, {after})")


def case(name: str):
    def wrap(fn):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "work").mkdir()
            (home / "slot.lock").touch()
            fn(name, home)
        return fn
    return wrap


os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_COUNT="1",
                  GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false")


@case("a complete snapshot of staged, edited and untracked work, results.md and a result link, build output left "
      "out, is discarded and extracts to the same HEAD, index and bytes")
def _(name, home):
    work = home / "work"
    repo = task(work)
    ignore(repo, "result*\ntarget/\nnode_modules/\n.direnv/\n.devenv/\n")
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    (repo / "a.txt").write_text("edited\n")
    (repo / "notes.txt").write_text("untracked\n")
    os.link(repo / "notes.txt", repo / "same.txt")
    (repo / "results.md").write_text("bench\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "results-2026-12.md").write_text("bench\n")
    (repo / "result").symlink_to("/nix/store")
    for out in ("target/out", "node_modules/m/x", ".direnv/e", ".devenv/state/db"):
        (repo / out).parent.mkdir(parents=True, exist_ok=True)
        (repo / out).write_text("build\n")
    want = (git(repo, "rev-parse", "HEAD"), git(repo, "ls-files", "-s"), git(repo, "--no-optional-locks", "status", "--porcelain"),
            [f for f in files(work) if not BUILD & set(f[0].split("/"))])
    snapshot(home, "t1")
    rc, out, before, after = run(home)
    dst = home / "dst"
    dst.mkdir()
    subprocess.run(["tar", "--zstd", "-xf", str(home / "slot.tar.zst"), "-C", str(dst)], check=True)
    back = dst / "work" / "t1" / "repo"
    got = (git(back, "rev-parse", "HEAD"), git(back, "ls-files", "-s"), git(back, "--no-optional-locks", "status", "--porcelain"),
           files(dst / "work"))
    check(rc == 0 and after == [] and got == want, f"{name} ({rc}, {out!r}, {set(got[3]) ^ set(want[3])})")


@case("an ignored nested repo the snapshot holds in full lets the task go")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "vendor/\n")
    (nested(repo, "vendor/dep") / "d.txt").write_text("edited, held by the snapshot\n")
    snapshot(home, "t1")
    gone(name, home)


@case("a read-only dir and file in a snapshotted task are discarded")
def _(name, home):
    repo = task(home / "work")
    (repo / "ro").mkdir()
    (repo / "ro" / "f").write_text("x\n")
    (repo / "ro" / "f").chmod(0o444)
    (repo / "ro").chmod(0o555)
    snapshot(home, "t1")
    gone(name, home)


@case("a stopped guest needs no freeze")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    gone(name, home, None)


@case("an empty work dir is already reset, with no snapshot")
def _(name, home):
    gone(name, home, "populated 0\nfrozen 0\n")


@case("a non-UTF-8 name in build output the snapshot left out does not stop the discard")
def _(name, home):
    repo = task(home / "work")
    (repo / "target").mkdir()
    os.close(os.open(os.fsencode(repo / "target") + b"/\xff", os.O_CREAT | os.O_WRONLY))
    snapshot(home, "t1")
    gone(name, home)


@case("a task with no snapshot is kept")
def _(name, home):
    task(home / "work")
    kept(name, home, "work/t1: no snapshot: refused")


@case("a snapshot of one task does not cover another, and the one keeps both")
def _(name, home):
    task(home / "work", "t1")
    task(home / "work", "t2")
    snapshot(home, "t2")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out and "work/t2" not in out, f"{name} ({rc}, {out!r})")


def replace_file_with_link(repo: Path) -> None:
    (repo / "n").unlink()
    (repo / "n").symlink_to("wxyz")


def replace_dir_with_file(repo: Path) -> None:
    shutil.rmtree(repo / "d")
    (repo / "d").write_text("x\n")


def retarget(repo: Path) -> None:
    (repo / "l").unlink()
    (repo / "l").symlink_to("n")


for what, change, later in (
        ("a same-size edit", lambda repo: (repo / "a.txt").write_text("two\n"), 0),
        ("a same-size edit, though the snapshot's mtime is a day later", lambda repo: (repo / "a.txt").write_text(
            "two\n"), 86400),
        ("an edit to results.md", lambda repo: (repo / "results.md").write_text("bench 2\n"), 0),
        ("a resized file", lambda repo: (repo / "a.txt").write_text("three\n"), 0),
        ("a file replaced by a symlink of the same size", replace_file_with_link, 0),
        ("a dir replaced by a file", replace_dir_with_file, 0),
        ("a retargeted symlink", retarget, 0),
        ("a new notes.md", lambda repo: (repo / "notes.md").write_text("only copy\n"), 0),
        ("a new file under an ignored dir", lambda repo: (repo / "cache" / "notes.md").write_text("only copy\n"), 0)):
    @case(f"{what} after the snapshot keeps the task")
    def _(name, home, change=change, later=later):
        repo = task(home / "work")
        ignore(repo, "result*\ncache/\n")
        (repo / "results.md").write_text("bench\n")
        (repo / "n").write_text("abcd")
        (repo / "d").mkdir()
        (repo / "d" / "x").write_text("x\n")
        (repo / "l").symlink_to("a.txt")
        (repo / "cache").mkdir()
        snapshot(home, "t1", later=later)
        change(repo)
        kept(name, home, "the snapshot")


@case("a write through a shared mmap after the snapshot, which need not move ctime or mtime, keeps the task")
def _(name, home):
    db = task(home / "work") / "data.db"
    db.write_bytes(bytes(4096))
    with open(db, "r+b") as f, mmap.mmap(f.fileno(), 4096) as m:
        m[:6] = b"first "
        snapshot(home, "t1")
        st = os.stat(db)
        m[:6] = b"SECOND"
        moved = os.stat(db).st_ctime_ns != st.st_ctime_ns
        rc, out, before, after = run(home)
    check(rc == 1 and before == after and "repo/data.db differs" in out and db.read_bytes()[:6] == b"SECOND",
          f"{name} (ctime moved: {moved}; {rc}, {out!r})")


@case("a tracked file under target/, edited after the snapshot left it out, keeps the task")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "target/\n")
    (repo / "target").mkdir()
    (repo / "target" / "keep.txt").write_text("tracked\n")
    commit(repo, "target/keep.txt")
    snapshot(home, "t1")
    (repo / "target" / "keep.txt").write_text("edited\n")
    kept(name, home, "repo/target/keep.txt is tracked")


@case("build output beside repo, which the snapshot left out, keeps the task")
def _(name, home):
    task(home / "work")
    (home / "work" / "t1" / "target").mkdir()
    (home / "work" / "t1" / "target" / "x").write_text("only copy\n")
    snapshot(home, "t1")
    kept(name, home, "work/t1: target is not in the snapshot")


def commondir(repo: Path, target: Path) -> None:
    store = bare(repo, target / "gd" / "store", "HEAD", "objects", "refs", "config")
    (store / "HEAD").rename(target / "gd" / "HEAD")
    (target / "gd" / "commondir").write_text("store\n")


for what, plant in (
        ("a nested repo", lambda repo, target: nested(repo, "target/dep")),
        ("a .GIT dir", lambda repo, target: (target / "x" / ".GIT" / "objects").mkdir(parents=True)),
        ("a .git file", lambda repo, target: (target / "x").mkdir() or (target / "x" / ".git").write_text(
            "gitdir: ../../g\n")),
        ("a bare repo of HEAD, objects and refs only", lambda repo, target: bare(repo, target / "m.git", "HEAD",
                                                                                 "objects", "refs")),
        ("a git dir of HEAD and refs only", lambda repo, target: bare(repo, target / "m.git", "HEAD", "refs")),
        ("a git dir of HEAD and a commondir file", commondir),
        ("a dir with a gitdir file", lambda repo, target: (target / "wt").mkdir() or (target / "wt" / "gitdir").write_text(
            "/x/.git\n"))):
    @case(f"{what} under target/, which the snapshot left out, keeps the task")
    def _(name, home, plant=plant):
        repo = task(home / "work")
        ignore(repo, "target/\n")
        (repo / "target").mkdir()
        plant(repo, repo / "target")
        snapshot(home, "t1")
        kept(name, home, "lies in a git dir")


@case("build output inside a nested repo outside the build dirs keeps the task")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "vendor/\n")
    (nested(repo, "vendor/dep") / "target").mkdir()
    (repo / "vendor" / "dep" / "target" / "out").write_text("build\n")
    snapshot(home, "t1")
    kept(name, home, "repo/vendor/dep/target is not in the snapshot and lies in a git dir")


@case("an unpushed commit on branch target, its ref left out by the target exclusion, keeps the task")
def _(name, home):
    repo = task(home / "work")
    git(repo, "switch", "-q", "-c", "target")
    (repo / "a.txt").write_text("on target\n")
    commit(repo, "a.txt")
    git(repo, "switch", "-q", "main")
    snapshot(home, "t1")
    check("work/t1/repo/.git/refs/heads/target" not in held(home), f"{name}: the ref is left out")
    kept(name, home, "lies in a git dir")


@case("a repo with no .git, inside a repo at the task dir, its target/ left out, keeps the task")
def _(name, home):
    d = home / "work" / "t1"
    git(home, "init", "-q", str(d))
    (d / "repo" / "target").mkdir(parents=True)
    (d / "repo" / "target" / "notes.md").write_text("only copy\n")
    snapshot(home, "t1")
    kept(name, home, "no readable git repo (git ls-files")


@case("a tracked file under a target/ whose path reads as pathspec magic keeps the task")
def _(name, home):
    repo = task(home / "work")
    keep = repo / ":(attr:x)foo" / "target" / "keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("tracked\n")
    commit(repo, ":(literal):(attr:x)foo/target/keep.txt")
    snapshot(home, "t1")
    kept(name, home, "keep.txt is tracked")


@case("the guest repo's core.fsmonitor command never runs in the checker")
def _(name, home):
    repo = task(home / "work")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("build\n")
    ran, hook = home / "fsmonitor-ran", home / "fsmonitor"
    hook.write_text(f"#!/bin/sh\ntouch {ran}\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    snapshot(home, "t1")
    rc, out, before, after = run(home)
    check(rc == 0 and not ran.exists(), f"{name} ({rc}, {out!r}, ran={ran.exists()})")


for what, damage in (("truncated", lambda b: b[:len(b) // 2]),
                     ("corrupted", lambda b: b[:len(b) // 2] + bytes(x ^ 0xFF for x in b[len(b) // 2:]))):
    @case(f"a {what} snapshot covers nothing")
    def _(name, home, damage=damage):
        repo = task(home / "work")
        (repo / "blob.bin").write_bytes(os.urandom(1 << 18))
        snapshot(home, "t1")
        snap = home / "slot.tar.zst"
        snap.write_bytes(damage(snap.read_bytes()))
        kept(name, home, "the snapshot is unreadable")


for what, path in (("file", "repo/secret"), ("dir", "repo/notes"), ("task dir", ".")):
    @case(f"an unreadable {what} in a snapshotted task is refused by path and errno")
    def _(name, home, path=path):
        repo = task(home / "work")
        (repo / "secret").write_text("x\n")
        (repo / "notes").mkdir()
        snapshot(home, "t1")
        (home / "work" / "t1" / path).chmod(0)
        kept(name, home, f"work/t1: {path} is unreadable (Permission denied)")
        (home / "work" / "t1" / path).chmod(0o755)


@case("an unreadable work dir is refused")
def _(name, home):
    task(home / "work")
    (home / "work").chmod(0)
    kept(name, home, "HOME/work is unreadable (Permission denied)")
    (home / "work").chmod(0o755)


@case("a stray file and a symlinked task dir under work/ are refused as not task dirs")
def _(name, home):
    task(home / "work")
    task(home, "t2")
    (home / "work" / "notes.md").write_text("x\n")
    (home / "work" / "t3").symlink_to(home / "t2")
    snapshot(home, "t1")
    kept(name, home, "work/notes.md: not a task dir", "work/t3: not a task dir")


@case("a running guest that is not frozen is refused")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    kept(name, home, "the guest runs unfrozen: refused, nothing discarded", events=THAWED)


@case("an unreadable cgroup.events is refused")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    kept(name, home, "cgroup.events is unreadable", events="garbage\n")


def events_fifo(home: Path, *texts: str) -> None:
    ev = home / "cgroup.events"
    os.mkfifo(ev)

    def feed() -> None:
        for text in texts:
            try:
                with open(ev, "w") as f:
                    f.write(text)
            except OSError:
                return
            time.sleep(0.3)
    threading.Thread(target=feed, daemon=True).start()


for what, texts, left in (("thawed while the checker scans", (FROZEN, THAWED), {"t1", "t2"}),
                          ("running unfrozen at the scan, though frozen by the discard", (THAWED, FROZEN),
                           {"t1", "t2"}),
                          ("thawed after the first discard", (FROZEN, FROZEN, THAWED), {"t2"})):
    @case(f"a guest {what} keeps every task not yet discarded")
    def _(name, home, texts=texts, left=left):
        task(home / "work", "t1")
        task(home / "work", "t2")
        snapshot(home, "t1", "t2")
        events_fifo(home, *texts)
        rc, out, before, after = run(home, None)
        check(rc == 1 and {f.split("/")[0] for f, _ in after} == left and "unfrozen" in out, f"{name} ({rc}, {out!r})")


@case("a held slot lock keeps every task")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    with open(home / "slot.lock") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        kept(name, home, "slot.lock is held by a snapshot or reset of this slot")


@case("a wrong argument count prints a usage line")
def _(name, home):
    p = subprocess.run([PROGRAM, str(home / "work")], capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and p.stderr.startswith("usage: worker-reset"), f"{name} ({p.returncode}, {p.stderr!r})")


sys.exit(1 if failures else 0)
