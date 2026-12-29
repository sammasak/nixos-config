"""worker-reset discards a slot's task dirs only when the slot's snapshot holds every byte of each.

test-worker-reset.py PROGRAM TAR: each case plants a slot's work/ (git repos, a snapshot made by TAR, the tar line
of the slot's worker-snapshot unit with its exclusions, the container's cgroup.events, the slot's lock and its
slot.discarded) and runs PROGRAM WORK SNAPSHOT EVENTS LOCK; a refusal must exit 3, leave every file in place, byte for
byte, and record nothing in slot.discarded, and a discard must record the snapshot's sha256 there first. An unfrozen
guest exits 1, before or after a discard, so that unit fails. PROGRAM --keep SNAPSHOT KEPT LOCK renames an archive
slot.discarded lists into KEPT and in any other state exits 1 with every file in place.
"""

from __future__ import annotations

import fcntl
import hashlib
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
REFUSED, BUSY = 3, 1
FROZEN, THAWED = "populated 1\nfrozen 1\n", "populated 1\nfrozen 0\n"
BUILD = {"target", "node_modules", ".direnv", ".devenv"}
failures = 0


def settable() -> bool:
    with tempfile.NamedTemporaryFile() as f:
        try:
            os.setxattr(f.name, "user.probe", b"1")
        except OSError:
            return False
    return True


XATTRS = settable()
if not XATTRS:
    print("SKIP: setxattr is refused here (the Nix sandbox's seccomp filter), so the cases that set a user xattr on "
          "disk are left out; the snapshot-side xattr case still runs")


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
    git(at, "pack-refs", "--all")
    for p in at.iterdir():
        if p.name not in keep:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    return at


def snapshot(home: Path, *tids: str, later: float = 0, wrap: tuple[str, ...] = (), extra: tuple[str, ...] = ()) -> None:
    sessions = home / "sessions"
    sessions.write_bytes(b"")
    argv = [a.replace("%i", tids[0]) for a in TAR]
    argv[1:1] = extra
    for flag, value in (("-cf", home / "slot.tar.zst"), ("-C", home), ("-T", sessions)):
        argv[argv.index(flag) + 1] = str(value)
    subprocess.run([*wrap, *argv, *(f"work/{t}" for t in tids[1:])], check=True)
    if later:
        os.utime(home / "slot.tar.zst", (time.time() + later,) * 2)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def buried(home: Path) -> list[str]:
    return (home / "slot.discarded").read_text().split()


def held(home: Path) -> str:
    return subprocess.run(["tar", "--zstd", "-tf", str(home / "slot.tar.zst")], capture_output=True, text=True).stdout


def content(p: Path) -> str:
    try:
        return os.readlink(p) if p.is_symlink() else p.read_text(errors="replace") if p.is_file() else "dir"
    except OSError:
        return "unreadable"


def files(work: Path) -> list[tuple[str, str]]:
    return sorted((str(p.relative_to(work)), content(p)) for p in work.rglob("*"))


def run(home: Path, events: str | None = FROZEN, wrap: tuple[str, ...] = (), env: dict[str, str] | None = None
        ) -> tuple[int, str, list[tuple[str, str]], list[tuple[str, str]]]:
    ev = home / "cgroup.events"
    if events is not None:
        ev.write_text(events)
    work = home / "work"
    before = files(work)
    p = subprocess.run([*wrap, PROGRAM, str(work), str(home / "slot.tar.zst"), str(ev), str(home / "slot.lock")],
                       capture_output=True, text=True, errors="replace", timeout=120, env=env)
    return p.returncode, (p.stdout + p.stderr).replace(str(home), "HOME"), before, files(work)


def kept(name: str, home: Path, *needles: str, events: str | None = FROZEN, wrap: tuple[str, ...] = (),
         env: dict[str, str] | None = None, code: int = REFUSED) -> None:
    rc, out, before, after = run(home, events, wrap, env)
    check(rc == code and before == after and all(n in out for n in needles) and buried(home) == [],
          f"{name} ({rc}, {out!r}, {len(buried(home))} recorded)")


def gone(name: str, home: Path, events: str | None = FROZEN) -> None:
    rc, out, before, after = run(home, events)
    want = [sha(home / "slot.tar.zst")] if before else []
    check(rc == 0 and after == [] and (home / "work").is_dir() and buried(home) == want,
          f"{name} ({rc}, {out!r}, {after}, {len(buried(home))} recorded)")


def write_at(p: Path, offset: int, data: bytes) -> None:
    with open(p, "r+b") as f:
        f.seek(offset)
        f.write(data)


def case(name: str):
    def wrap(fn):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "work").mkdir()
            (home / "slot.lock").touch()
            (home / "slot.discarded").touch()
            fn(name, home)
        return fn
    return wrap


os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_COUNT="1",
                  GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
                  GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false")


@case("a complete snapshot of staged, edited and untracked work, a user xattr, an executable, results.md and a "
      "result link and a dangling link, build output left out, is discarded and extracts to the same HEAD, index and bytes")
def _(name, home):
    work = home / "work"
    repo = task(work)
    ignore(repo, "result*\ntarget/\nnode_modules/\n.direnv/\n.devenv/\n")
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    (repo / "a.txt").write_text("edited\n")
    (repo / "notes.txt").write_text("untracked\n")
    os.link(repo / "notes.txt", repo / "same.txt")
    if XATTRS:
        os.setxattr(repo / "notes.txt", "user.note", b"held \xff")
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "run.sh").chmod(0o755)
    (repo / "results.md").write_text("bench\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "results-2026-12.md").write_text("bench\n")
    (repo / "result").symlink_to("/nix/store")
    (repo / "stale").symlink_to("gone/x")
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


@case("a read-only dir and file, and a read-only .git, in a snapshotted task are discarded")
def _(name, home):
    repo = task(home / "work")
    (repo / "ro").mkdir()
    (repo / "ro" / "f").write_text("x\n")
    (repo / "ro" / "f").chmod(0o444)
    (repo / "ro").chmod(0o555)
    (repo / ".git").chmod(0o555)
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
    ignore(repo, "target/\n")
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
    check(rc == REFUSED and before == after and "work/t1" in out and "work/t2" not in out, f"{name} ({rc}, {out!r})")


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
        ("a new file under an ignored dir", lambda repo: (repo / "cache" / "notes.md").write_text("only copy\n"), 0),
        ("a same-size write past the first MiB of a 3 MiB file", lambda repo: write_at(repo / "big.bin", 3 << 19,
                                                                                         b"ONLY COPY"), 0),
        ("an uncommitted chmod +x", lambda repo: (repo / "a.txt").chmod(0o755), 0),
        *((("a new user xattr", lambda repo: os.setxattr(repo / "a.txt", "user.draft", b"only copy"), 0),
           ("a changed user xattr", lambda repo: os.setxattr(repo / "n", "user.note", b"two"), 0)) if XATTRS else ()),
        ("a dir's mode changed", lambda repo: (repo / "d").chmod(0o751), 0),
        ("the task dir's mode changed", lambda repo: repo.parent.chmod(0o751), 0)):
    @case(f"{what} after the snapshot keeps the task")
    def _(name, home, change=change, later=later):
        repo = task(home / "work")
        ignore(repo, "result*\ncache/\n")
        (repo / "results.md").write_text("bench\n")
        (repo / "n").write_text("abcd")
        if XATTRS:
            os.setxattr(repo / "n", "user.note", b"one")
        (repo / "big.bin").write_bytes(bytes(3 << 20))
        (repo / "d").mkdir()
        (repo / "d" / "x").write_text("x\n")
        (repo / "l").symlink_to("a.txt")
        (repo / "cache").mkdir()
        snapshot(home, "t1", later=later)
        change(repo)
        kept(name, home, "the snapshot")


@case("a user xattr the snapshot holds and the disk lacks keeps the task")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1", extra=("--pax-option=SCHILY.xattr.user.note:=held",))
    kept(name, home, "differs from the snapshot")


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
    check(rc == REFUSED and before == after and "repo/data.db differs" in out and db.read_bytes()[:6] == b"SECOND",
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
    kept(name, home, "repo/target/keep.txt is tracked or not ignored")


@case("build output beside repo, which the snapshot left out, keeps the task")
def _(name, home):
    task(home / "work")
    (home / "work" / "t1" / "target").mkdir()
    (home / "work" / "t1" / "target" / "x").write_text("only copy\n")
    snapshot(home, "t1")
    kept(name, home, "work/t1: target is not in the snapshot")


def merge_wt(home: Path, patterns: str = ".devenv/\n") -> Path:
    repo = task(home / "work")
    ignore(repo, patterns)
    git(repo, "worktree", "add", "-q", "-b", "merge", str(repo.parent / "merge-wt"))
    (repo.parent / "merge-wt" / ".devenv" / "state").mkdir(parents=True)
    (repo.parent / "merge-wt" / ".devenv" / "state" / "db").write_text("build\n")
    return repo.parent / "merge-wt"


@case("a second worktree of repo beside it, its ignored .devenv/ left out of the snapshot, lets the task go (#2275)")
def _(name, home):
    merge_wt(home)
    snapshot(home, "t1")
    check("work/t1/merge-wt/.devenv" not in held(home), f"{name}: the snapshot leaves merge-wt/.devenv out")
    gone(name, home)


@case("a tracked file under a second worktree's .devenv/, beside repo's ignored target/, both left out, keeps the task")
def _(name, home):
    wt = merge_wt(home, ".devenv/\ntarget/\n")
    (wt.parent / "repo" / "target").mkdir()
    (wt.parent / "repo" / "target" / "out").write_text("build\n")
    (wt / ".devenv" / "keep.txt").write_text("tracked\n")
    commit(wt, ".devenv/keep.txt")
    snapshot(home, "t1")
    kept(name, home, "merge-wt/.devenv/keep.txt is tracked or not ignored, and not in the snapshot")


@case("a file under a second worktree's .devenv/ that its own ignore rules do not ignore keeps the task")
def _(name, home):
    merge_wt(home, "target/\n")
    snapshot(home, "t1")
    kept(name, home, "merge-wt/.devenv/state/db is tracked or not ignored, and not in the snapshot")


@case("a tracked file under repo's target/ beside a second worktree's ignored .devenv/, both left out, keeps the task")
def _(name, home):
    repo = merge_wt(home, ".devenv/\ntarget/\n").parent / "repo"
    (repo / "target").mkdir()
    (repo / "target" / "keep.txt").write_text("tracked\n")
    commit(repo, "target/keep.txt")
    snapshot(home, "t1")
    kept(name, home, "repo/target/keep.txt is tracked or not ignored, and not in the snapshot")


@case("a nested repo under a second worktree's .devenv/, left out of the snapshot, keeps the task")
def _(name, home):
    nested(merge_wt(home), ".devenv/dep")
    snapshot(home, "t1")
    kept(name, home, "merge-wt/.devenv/dep is not in the snapshot and lies in a git dir")


@case("a .devenv/ under a dir beside repo that is no git worktree, left out of the snapshot, keeps the task")
def _(name, home):
    task(home / "work")
    (home / "work" / "t1" / "notes" / ".devenv").mkdir(parents=True)
    (home / "work" / "t1" / "notes" / ".devenv" / "x").write_text("only copy\n")
    snapshot(home, "t1")
    kept(name, home, "work/t1: notes/.devenv is not in the snapshot")


@case("a second worktree whose .git names no git dir, its .devenv/ left out, keeps the task")
def _(name, home):
    wt = merge_wt(home)
    (wt / ".git").write_text("gitdir: /nonexistent\n")
    snapshot(home, "t1")
    kept(name, home, "no readable git repo in merge-wt (git ls-files")


def loose_objects(repo: Path, target: Path) -> None:
    objects = bare(repo, target / "bk.git", "HEAD", "objects") / "objects"
    for d in ("pack", "info"):
        shutil.rmtree(objects / d)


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
            "/x/.git\n")),
        ("a bare repo with its HEAD removed, objects and packed-refs left", lambda repo, target: bare(
            repo, target / "bk.git", "objects", "packed-refs")),
        ("a refs dir with no HEAD", lambda repo, target: bare(repo, target / "bk.git", "refs")),
        ("a packed-refs file alone", lambda repo, target: bare(repo, target / "bk.git", "packed-refs")),
        ("a git dir of HEAD and loose objects only", loose_objects)):
    @case(f"{what} under target/, which the snapshot left out, keeps the task")
    def _(name, home, plant=plant):
        repo = task(home / "work")
        ignore(repo, "target/\n")
        (repo / "target").mkdir()
        plant(repo, repo / "target")
        snapshot(home, "t1")
        kept(name, home, "lies in a git dir")


def pushed(home: Path) -> Path:
    repo = task(home / "work")
    ignore(repo, "target/\n")
    git(home, "init", "-q", "--bare", str(home / "origin.git"))
    git(repo, "remote", "add", "origin", str(home / "origin.git"))
    git(repo, "push", "-q", "-u", "origin", "main")
    doc = repo / "target" / "doc"
    for p in ("herman_e2e/index.html", "herman_e2e/sidebar-items.js", "herman_e2e/refs/index.html",
              "herman_e2e/refs/fn.resolve.html", "herman_e2e/refs/sidebar-items.js", "src/herman_e2e/refs.rs.html",
              "crates.js", "search-index.js"):
        (doc / p).parent.mkdir(parents=True, exist_ok=True)
        (doc / p).write_text("rustdoc\n")
    return repo


@case("a pushed checkout whose ignored target/ holds rustdoc output with a refs/ module dir lets the task go")
def _(name, home):
    pushed(home)
    snapshot(home, "t1")
    gone(name, home)


def separate(repo: Path, target: Path) -> None:
    elsewhere = repo.parent.parent.parent / "elsewhere"
    git(repo, "init", "-q", "-b", "main", f"--separate-git-dir={target / 'gd'}", str(elsewhere))
    (elsewhere / "e.txt").write_text("only here\n")
    commit(elsewhere, "e.txt")


def parked(repo: Path, target: Path) -> None:
    loose_objects(repo, target)
    (target / "bk.git" / "objects").rename(target / "objects")
    shutil.rmtree(target / "bk.git")


for what, plant, needle in (
        ("a bare repo", lambda repo, target: bare(repo, target / "keep.git", "HEAD", "objects", "refs", "config"),
         "lies in a git dir"),
        ("a --separate-git-dir", separate, "lies in a git dir"),
        ("loose objects in target/objects", parked, "holds git objects")):
    @case(f"{what} beside rustdoc output in a pushed checkout's ignored target/ keeps the task")
    def _(name, home, plant=plant, needle=needle):
        repo = pushed(home)
        plant(repo, repo / "target")
        snapshot(home, "t1")
        kept(name, home, needle)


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
    kept(name, home, "repo/.git/logs/refs/heads/target is not in the snapshot")


@case("a repo with no .git, inside a repo at the task dir, its target/ left out, keeps the task")
def _(name, home):
    d = home / "work" / "t1"
    git(home, "init", "-q", str(d))
    (d / "repo" / "target").mkdir(parents=True)
    (d / "repo" / "target" / "notes.md").write_text("only copy\n")
    snapshot(home, "t1")
    kept(name, home, "no readable git repo in repo (git ls-files")


@case("a tracked file under a target/ whose path reads as pathspec magic keeps the task")
def _(name, home):
    repo = task(home / "work")
    keep = repo / ":(attr:x)foo" / "target" / "keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("tracked\n")
    commit(repo, ":(literal):(attr:x)foo/target/keep.txt")
    snapshot(home, "t1")
    kept(name, home, "keep.txt is tracked or not ignored")


@case("the guest repo's core.fsmonitor command never runs in the checker")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "target/\n")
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


for what, path, first in (("file", "repo/secret", False), ("dir, held as unreadable,", "repo/notes", True),
                          ("task dir", ".", False)):
    @case(f"an unreadable {what} in a snapshotted task is refused by path and errno")
    def _(name, home, path=path, first=first):
        repo = task(home / "work")
        (repo / "secret").write_text("x\n")
        (repo / "notes").mkdir()
        (repo / "notes" / "n.md").write_text("x\n")
        if first:
            (home / "work" / "t1" / path).chmod(0)
        snapshot(home, "t1", extra=("--ignore-failed-read",) if first else ())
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
    kept(name, home, "the guest runs unfrozen: refused, nothing discarded", events=THAWED, code=BUSY)


@case("an unreadable cgroup.events is refused")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    kept(name, home, "cgroup.events is unreadable", events="garbage\n", code=BUSY)


def events_fifo(home: Path, *texts: str, hook=None) -> None:
    ev = home / "cgroup.events"
    os.mkfifo(ev)

    def feed() -> None:
        for i, text in enumerate(texts):
            try:
                with open(ev, "w") as f:
                    if hook and i == 1:
                        hook()
                    f.write(text)
            except OSError:
                return
            time.sleep(0.3)
    threading.Thread(target=feed, daemon=True).start()


for what, texts, left, records in (("thawed while the checker scans", (FROZEN, THAWED), {"t1", "t2"}, 0),
                                   ("running unfrozen at the scan, though frozen by the discard", (THAWED, FROZEN),
                                    {"t1", "t2"}, 0),
                                   ("thawed after the first discard", (FROZEN, FROZEN, THAWED), {"t2"}, 1)):
    @case(f"a guest {what} keeps every task not yet discarded, and records the snapshot only for a discard")
    def _(name, home, texts=texts, left=left, records=records):
        task(home / "work", "t1")
        task(home / "work", "t2")
        snapshot(home, "t1", "t2")
        events_fifo(home, *texts)
        rc, out, before, after = run(home, None)
        check(rc == BUSY and {f.split("/")[0] for f, _ in after} == left and "unfrozen" in out
              and buried(home) == [sha(home / "slot.tar.zst")] * records, f"{name} ({rc}, {out!r}, {len(buried(home))} recorded)")


for what, plant in (("an untracked file named docs/target", lambda repo: (repo / "docs").mkdir() or (
        repo / "docs" / "target").write_text("only copy\n")),
                    ("an untracked file named node_modules", lambda repo: (repo / "node_modules").write_text(
                        "only copy\n")),
                    ("a symlink named target to a dir", lambda repo: (repo / "src").mkdir() or (
                        repo / "target").symlink_to("src"))):
    @case(f"{what}, which the snapshot left out though it is no build dir, keeps the task")
    def _(name, home, plant=plant):
        repo = task(home / "work")
        plant(repo)
        snapshot(home, "t1")
        kept(name, home, "is not in the snapshot")


def borrowed(repo: Path) -> None:
    cache = repo / "target" / "objcache"
    cache.mkdir()
    (repo / ".git" / "objects" / "info" / "alternates").write_text("../../target/objcache\n")
    git(repo, "switch", "-q", "-c", "wip")
    (repo / "wip.md").write_text("unpushed\n")
    commit(repo, "wip.md")
    for oid in git(repo, "rev-list", "--objects", "main..wip").split():
        if len(oid) == 40:
            (cache / oid[:2]).mkdir(exist_ok=True)
            (repo / ".git" / "objects" / oid[:2] / oid[2:]).rename(cache / oid[:2] / oid[2:])
    (repo / ".git" / "objects" / "info").rename(repo / "target" / "i")
    (repo / ".git" / "objects" / "info").symlink_to("../../target/i")


def packed(link: str = "../../target/p"):
    def plant(repo: Path) -> None:
        git(repo, "gc", "-q")
        (repo / ".git" / "objects" / "pack").rename(repo / "target" / "p")
        (repo / ".git" / "objects" / "pack").symlink_to(link)
    return plant


def through_cache(repo: Path) -> None:
    hop = repo.parents[2] / ".cache" / "o"
    hop.parent.mkdir()
    (repo / ".git" / "objects").rename(repo / "target" / "o")
    hop.symlink_to(repo / "target" / "o")
    (repo / ".git" / "objects").symlink_to(hop)


def moved(at: str, link: str, *emptied: str):
    def plant(repo: Path) -> None:
        (repo / ".git" / "objects").rename(repo / at)
        (repo / ".git" / "objects").symlink_to(link.replace("REPO", str(repo)))
        for e in emptied:
            (repo / at / e).rmdir()
    return plant


for what, plant in (("objects dir moved to target/o behind a symlink", moved("target/o", "../target/o")),
                    ("alternates moved to target/i behind a symlinked objects/info", borrowed),
                    ("pack dir moved to target/p behind a symlink after gc", packed()),
                    ("objects dir moved to target/objects, emptied of pack and info, behind a symlink",
                     moved("target/objects", "../target/objects", "pack", "info")),
                    ("objects dir moved to target/o behind an absolute symlink", moved("target/o", "REPO/target/o")),
                    ("objects dir moved to target/o behind a link through ~/.cache", through_cache)):
    @case(f"an unpushed commit whose {what} keeps the task")
    def _(name, home, plant=plant):
        repo = task(home / "work")
        ignore(repo, "target/\n")
        (repo / "target").mkdir()
        (repo / "work.md").write_text("unpushed\n")
        commit(repo, "work.md")
        plant(repo)
        check(git(repo, "log", "-1", "--format=%s", "wip" if (repo / "wip.md").exists() else "main") == "c\n",
              f"{name}: git still reads the commit")
        snapshot(home, "t1")
        kept(name, home, "leads to repo/target/", ", not in the snapshot")


def unpushed(home: Path) -> Path:
    repo = task(home / "work")
    ignore(repo, "target/\n")
    (repo / "target").mkdir()
    (repo / "work.md").write_text("unpushed\n")
    commit(repo, "work.md")
    return repo


for what, plant, needle in (
        ("objects dir behind a link through /proc/self/cwd", moved("target/o", "/proc/self/cwd/target/o"),
         "repo/.git/objects leads through /proc"),
        ("pack dir behind a link through /proc/self/cwd after gc", packed("/proc/self/cwd/target/p"),
         "repo/.git/objects/pack leads through /proc")):
    @case(f"an unpushed commit whose {what} keeps the task")
    def _(name, home, plant=plant, needle=needle):
        repo = unpushed(home)
        plant(repo)
        check(subprocess.run(["git", "log", "-1", "--format=%s"], cwd=repo, capture_output=True, text=True).stdout
              == "c\n", f"{name}: git, run in the repo, still reads the commit")
        snapshot(home, "t1")
        kept(name, home, needle)


@case("an unpushed commit whose pack dir sits behind a hop outside the home, hidden from the checker, keeps the task")
def _(name, home):
    repo = unpushed(home)
    outside = home.parent / f"{home.name}-outside"
    outside.mkdir()
    packed(str(outside / "hop"))(repo)
    (outside / "hop").symlink_to(repo / "target" / "p")
    check(git(repo, "log", "-1", "--format=%s") == "c\n", f"{name}: git still reads the commit")
    snapshot(home, "t1")
    wrap = ("unshare", "-rm", "sh", "-c", 'mount -t tmpfs hidden "$1" && shift && exec "$@"', "sh", str(outside))
    kept(name, home, "repo/.git/objects/pack leads to", "outside the home and the store", wrap=wrap)
    shutil.rmtree(outside)


for what, gc in (("loose", False), ("packed", True)):
    @case(f"an unpushed commit whose {what} objects moved to target/objects for GIT_OBJECT_DIRECTORY keeps the task")
    def _(name, home, gc=gc):
        repo = unpushed(home)
        if gc:
            git(repo, "gc", "-q")
        (repo / ".git" / "objects").rename(repo / "target" / "objects")
        for d in ("info", "pack"):
            (repo / ".git" / "objects" / d).mkdir(parents=True)
        env = {**os.environ, "GIT_OBJECT_DIRECTORY": str(repo / "target" / "objects")}
        check(subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%s"], env=env, capture_output=True,
                             text=True).stdout == "c\n", f"{name}: git with GIT_OBJECT_DIRECTORY still reads the commit")
        snapshot(home, "t1")
        kept(name, home, "is not in the snapshot and holds git objects")


@case("a cache file named .pack that is no git pack, in build output, does not stop the discard")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "node_modules/\ntarget/\n")
    cache = repo / "node_modules" / ".cache" / "webpack" / "default"
    cache.mkdir(parents=True)
    (cache / "0.pack").write_bytes(b"wpck" + bytes(64))
    (repo / "target").mkdir()
    (repo / "target" / "ab").mkdir()
    (repo / "target" / "ab" / "notes").write_text("build\n")
    snapshot(home, "t1")
    gone(name, home)


for what, ignored, plant in (("src/target/mod.rs, with only /target ignored", "/target\n", "src/target/mod.rs"),
                             ("src/node_modules/x.js, with only /node_modules ignored", "/node_modules\n",
                              "src/node_modules/x.js")):
    @case(f"untracked {what}, which the snapshot left out though git does not ignore it, keeps the task")
    def _(name, home, ignored=ignored, plant=plant):
        repo = task(home / "work")
        ignore(repo, ignored)
        (repo / plant).parent.mkdir(parents=True)
        (repo / plant).write_text("only copy\n")
        (repo / "src" / "lib.rs").write_text("mod target;\n")
        snapshot(home, "t1")
        kept(name, home, f"repo/{plant} is tracked or not ignored, and not in the snapshot")


@case("build output under an ignored /target goes")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "/target\n")
    (repo / "target" / "debug").mkdir(parents=True)
    (repo / "target" / "debug" / "app").write_text("build\n")
    snapshot(home, "t1")
    gone(name, home)

@case("objects borrowed through objects/info/alternates from a dir the snapshot left out keep the task")
def _(name, home):
    repo = task(home / "work")
    ignore(repo, "target/\n")
    cache = repo / "target" / "objcache"
    cache.mkdir(parents=True)
    (repo / ".git" / "objects" / "info" / "alternates").write_text("../../target/objcache\n")
    git(repo, "switch", "-q", "-c", "wip")
    (repo / "wip.md").write_text("unpushed\n")
    commit(repo, "wip.md")
    for oid in git(repo, "rev-list", "--objects", "main..wip").split():
        if len(oid) == 40:
            loose = repo / ".git" / "objects" / oid[:2] / oid[2:]
            (cache / oid[:2]).mkdir(exist_ok=True)
            loose.rename(cache / oid[:2] / oid[2:])
    git(repo, "switch", "-q", "main")
    snapshot(home, "t1")
    kept(name, home, "objects/info/alternates")


@case("a dir the reset uid neither owns nor can write keeps the whole task, so no discard stops partway")
def _(name, home):
    repo = task(home / "work")
    (repo / "vendor").mkdir()
    wrap = ("unshare", "-rm", "sh", "-c", 'mount --bind "$1" "$2" && shift 2 && exec "$@"', "sh",
            str(Path(sys.executable).resolve().parent), str(repo / "vendor"))
    snapshot(home, "t1", wrap=wrap)
    kept(name, home, "work/t1: repo/vendor belongs to uid", wrap=wrap)


@case("a dir that turns unreadable between the scan and its discard fails that task, and the next still goes")
def _(name, home):
    task(home / "work", "t1")
    task(home / "work", "t2")
    sub = home / "work" / "t1" / "repo" / "sub"
    sub.mkdir()
    snapshot(home, "t1", "t2")
    events_fifo(home, FROZEN, FROZEN, FROZEN, hook=lambda: sub.chmod(0))
    rc, out, before, after = run(home, None)
    sub.chmod(0o755)
    check(rc == 1 and "work/t1: discard failed partway" in out and (home / "work" / "t1").is_dir()
          and not (home / "work" / "t2").exists(), f"{name} ({rc}, {out!r})")


@case("a git that cannot start is named, not taken for a path in the task")
def _(name, home):
    repo = task(home / "work")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("build\n")
    snapshot(home, "t1")
    kept(name, home, "work/t1: git ls-files could not run (No such file or directory)",
         env={**os.environ, "PATH": "/nonexistent"})


@case("a snapshot path that is a directory covers nothing")
def _(name, home):
    task(home / "work")
    (home / "slot.tar.zst").mkdir()
    kept(name, home, "the snapshot is unreadable (IsADirectoryError)")


@case("a work dir that is a symlink is refused")
def _(name, home):
    (home / "work").rename(home / "real")
    task(home / "real")
    (home / "work").symlink_to(home / "real")
    snapshot(home, "t1")
    kept(name, home, "HOME/work is a symlink")


def gate(home: Path, *command: str, wrap: tuple[str, ...] = (), tid: str = "t2") -> subprocess.CompletedProcess[str]:
    return subprocess.run([*wrap, PROGRAM, "--frozen", str(home / "cgroup.events"), str(home / "work" / tid),
                           str(home / f"{tid}.part"), str(home / "slot.tar.zst"), *command],
                          capture_output=True, text=True, timeout=60)


def relink(p: Path) -> None:
    p.rename(p.with_name(p.name + ".real"))
    p.symlink_to(p.name + ".real")


def discarded(home: Path) -> None:
    task(home / "work", "t1")
    snapshot(home, "t1")
    shutil.rmtree(home / "work" / "t1")


def kept_t1(home: Path) -> None:
    task(home / "work", "t1")
    snapshot(home, "t1")


for what, events, setup, ran, needle in (
        ("a frozen guest", FROZEN, None, True, ""),
        ("a stopped guest", "populated 0\nfrozen 0\n", None, True, ""),
        ("a running guest", THAWED, None, False, "the guest runs unfrozen"),
        ("an unreadable cgroup.events", "garbage\n", None, False, "cgroup.events is unreadable"),
        ("a task whose repo/.git/HEAD is gone", FROZEN,
         lambda home: (home / "work" / "t2" / "repo" / ".git" / "HEAD").unlink(), False, "work/t2/repo/.git/HEAD is gone"),
        ("a task whose repo/.git/HEAD is a symlink", FROZEN, lambda home: relink(home / "work" / "t2" / "repo" / ".git" / "HEAD"),
         False, "work/t2/repo/.git/HEAD is gone"),
        ("a task whose repo is a symlink to a checkout", FROZEN, lambda home: relink(home / "work" / "t2" / "repo"), False,
         "work/t2/repo/.git/HEAD is gone"),
        ("a task whose repo cannot be searched", FROZEN, lambda home: (home / "work" / "t2" / "repo").chmod(0), False,
         "work/t2/repo/.git/HEAD is gone"),
        ("a slot snapshot of a task since discarded", FROZEN, discarded, False,
         "holds work/t1, which is no longer in work/: move or remove it first"),
        ("a slot snapshot of a task still in work/", FROZEN, kept_t1, True, ""),
        ("a slot snapshot of a task whose remnant kept its files but not repo/.git/HEAD", FROZEN,
         lambda home: discarded(home) or (task(home / "work", "t1") / ".git" / "HEAD").unlink(), False, "holds work/t1, which is no longer in work/"),
        ("a slot snapshot of a task a partway reset left as work/t1/repo", FROZEN,
         lambda home: discarded(home) or (home / "work" / "t1" / "repo").mkdir(parents=True), False,
         "holds work/t1, which is no longer in work/"),
        ("a slot snapshot of a task left as an empty work/t1", FROZEN,
         lambda home: discarded(home) or (home / "work" / "t1").mkdir(), False, "holds work/t1, which is no longer in work/"),
        ("a slot snapshot of the same task", FROZEN, lambda home: snapshot(home, "t2"), True, ""),
        ("a slot snapshot beside an unreadable slot.discarded", FROZEN,
         lambda home: kept_t1(home) or (home / "slot.discarded").chmod(0), False, "slot.discarded is unreadable"),
        ("a slot snapshot of a task still in work/ with no slot.discarded", FROZEN,
         lambda home: kept_t1(home) or (home / "slot.discarded").unlink(), False, "slot.discarded is unreadable"),
        ("a slot snapshot beside a slot.discarded holding a token that is no sha256", FROZEN,
         lambda home: kept_t1(home) or (home / "slot.discarded").write_text("\n" + "A" * 64 + "\n"), False,
         "slot.discarded holds a record that is no sha256"),
        ("an unreadable slot snapshot", FROZEN, lambda home: (home / "slot.tar.zst").write_bytes(b"junk"), False,
         "is unreadable (ReadError): move or remove it first")):
    @case(f"the snapshot's gate {'runs' if ran else 'refuses'} tar on {what}")
    def _(name, home, events=events, setup=setup, ran=ran, needle=needle):
        task(home / "work", "t2")
        if setup:
            setup(home)
        ev, snap = home / "cgroup.events", home / "slot.tar.zst"
        ev.write_text(events)
        before = snap.read_bytes() if snap.is_file() else None
        p = gate(home, "sh", "-c", 'echo new > "$1"', "sh", str(home / "t2.part"))
        err = p.stderr.replace(str(home), "HOME")
        after = snap.read_bytes() if snap.is_file() else None
        code = 0 if ran else BUSY if events in (THAWED, "garbage\n") else REFUSED
        check(p.returncode == code and needle in err and after == (b"new\n" if ran else before)
              and not (home / "t2.part").exists(), f"{name} ({p.returncode}, {err!r})")


for what, command in (("fails", ("sh", "-c", 'echo half > "$1"; exit 2', "sh")),
                      ("is killed", ("sh", "-c", 'echo half > "$1"; kill -TERM $$', "sh")),
                      ("succeeds but writes no .part", ("true",))):
    @case(f"a tar that {what} keeps the last good snapshot")
    def _(name, home, command=command):
        task(home / "work", "t2")
        snapshot(home, "t2")
        (home / "cgroup.events").write_text(FROZEN)
        good = (home / "slot.tar.zst").read_bytes()
        p = gate(home, *command, *([str(home / "t2.part")] if len(command) > 1 else []))
        check(p.returncode == 1 and (home / "slot.tar.zst").read_bytes() == good,
              f"{name} ({p.returncode}, {p.stderr.replace(str(home), 'HOME')!r})")


@case("the gate syncs the .part, renames it over the snapshot and then syncs the snapshots dir, all before it exits")
def _(name, home):
    task(home / "work", "t2")
    (home / "cgroup.events").write_text(FROZEN)
    strace = shutil.which("strace")
    if not strace or subprocess.run([strace, "-o", "/dev/null", "true"], capture_output=True).returncode:
        print(f"SKIP: {name}: strace cannot trace here")
        return
    log = home / "strace"
    p = gate(home, "sh", "-c", 'echo new > "$1"', "sh", str(home / "t2.part"),
             wrap=(strace, "-qq", "-o", str(log), "-e", "trace=openat,fsync,rename,renameat,renameat2"))
    kinds: list[str] = []
    fds: dict[str, str] = {}
    for line in log.read_text().splitlines():
        if line.startswith("openat(") and "= " in line:
            fds[line.rsplit("= ", 1)[1].split()[0]] = ("part" if ".part" in line else "dir" if f'"{home}"' in line
                                                       and "O_DIRECTORY" in line else "other")
        elif line.startswith("fsync("):
            kinds.append(fds.get(line[6:line.index(")")], "?"))
        elif line.startswith("rename"):
            kinds.append("rename")
    check(p.returncode == 0 and kinds == ["part", "rename", "dir"] and (home / "slot.tar.zst").read_text() == "new\n",
          f"{name} ({p.returncode}, {kinds})")


@case("a reset that stops partway has unlinked the task's repo/.git/HEAD first, so the gate refuses a snapshot of the "
      "remnant and keeps the slot's snapshot")
def _(name, home):
    t1 = home / "work" / "t1"
    task(home / "work", "t1")
    snapshot(home, "t1")
    good = (home / "slot.tar.zst").read_bytes()
    events_fifo(home, FROZEN, FROZEN, hook=lambda: t1.chmod(0o300))
    rc, out, before, after = run(home, None)
    t1.chmod(0o755)
    (home / "cgroup.events").unlink()
    (home / "cgroup.events").write_text(FROZEN)
    part = home / "t1.part"
    p = subprocess.run([PROGRAM, "--frozen", str(home / "cgroup.events"), str(t1), str(part), str(home / "slot.tar.zst"),
                        "sh", "-c", 'echo new > "$1"', "sh", str(part)], capture_output=True, text=True, timeout=60)
    check(rc == 1 and "work/t1: discard failed partway" in out and (t1 / "repo" / "a.txt").is_file()
          and not (t1 / "repo" / ".git" / "HEAD").exists() and p.returncode == REFUSED and "repo/.git/HEAD is gone" in p.stderr
          and (home / "slot.tar.zst").read_bytes() == good, f"{name} ({rc}, {out!r}, {p.stderr.replace(str(home), 'HOME')!r})")


BURIED = "holds a task a reset discarded"


def regate(home: Path, tid: str) -> subprocess.CompletedProcess[str]:
    (home / "cgroup.events").write_text(FROZEN)
    return gate(home, "sh", "-c", 'echo new > "$1"', "sh", str(home / f"{tid}.part"), tid=tid)


@case("a task id dispatched again to the slot after its reset never replaces the snapshot that holds the discarded "
      "task's only copy, until slot.discarded is emptied")
def _(name, home):
    task(home / "work", "repo-7")
    snapshot(home, "repo-7")
    good = (home / "slot.tar.zst").read_bytes()
    rc, out, before, after = run(home)
    tomb = buried(home)
    task(home / "work", "repo-7")
    p = regate(home, "repo-7")
    kept_good = (home / "slot.tar.zst").read_bytes() == good and not (home / "repo-7.part").exists()
    (home / "slot.discarded").write_bytes(b"")
    q = regate(home, "repo-7")
    check(rc == 0 and after == [] and tomb == [hashlib.sha256(good).hexdigest()] and p.returncode == REFUSED and BURIED in p.stderr and kept_good
          and q.returncode == 0 and (home / "slot.tar.zst").read_text() == "new\n",
          f"{name} ({rc}, {out!r}, {p.returncode}, {p.stderr.replace(str(home), 'HOME')!r}, {q.returncode})")


@case("a reset that stops partway records the snapshot first, so a git init in the remnant's repo does not let the gate "
      "replace the slot's snapshot")
def _(name, home):
    t1 = home / "work" / "t1"
    task(home / "work", "t1")
    snapshot(home, "t1")
    good = (home / "slot.tar.zst").read_bytes()
    events_fifo(home, FROZEN, FROZEN, hook=lambda: t1.chmod(0o300))
    rc, out, before, after = run(home, None)
    t1.chmod(0o755)
    (home / "cgroup.events").unlink()
    git(home, "init", "-q", str(t1 / "repo"))
    p = regate(home, "t1")
    check(rc == 1 and "discard failed partway" in out and (t1 / "repo" / ".git" / "HEAD").is_file()
          and buried(home) == [sha(home / "slot.tar.zst")] and p.returncode == REFUSED and BURIED in p.stderr
          and (home / "slot.tar.zst").read_bytes() == good, f"{name} ({rc}, {out!r}, {p.stderr.replace(str(home), 'HOME')!r})")


@case("a discarded task's snapshot moved off the slot frees it: a new task snapshots and snapshots again though "
      "slot.discarded still names the old archive, and a copy of that archive put back is refused again")
def _(name, home):
    task(home / "work", "t1")
    snapshot(home, "t1")
    rc, out, before, after = run(home)
    (home / "slot.tar.zst").rename(home / "moved.tar.zst")
    task(home / "work", "t2")
    snapshot(home, "t2")
    p = regate(home, "t2")
    shutil.copyfile(home / "moved.tar.zst", home / "slot.tar.zst")
    q = regate(home, "t2")
    check(rc == 0 and len(buried(home)) == 1 and p.returncode == 0 and q.returncode == REFUSED and BURIED in q.stderr
          and sha(home / "slot.tar.zst") == buried(home)[0],
          f"{name} ({rc}, {p.returncode}, {p.stderr.replace(str(home), 'HOME')!r}, {q.returncode}, {q.stderr.replace(str(home), 'HOME')!r})")


@case("a torn record left in slot.discarded does not fuse with the next one, so a re-dispatched id is still refused")
def _(name, home):
    (home / "slot.discarded").write_text("0123abc")
    task(home / "work", "repo-7")
    snapshot(home, "repo-7")
    good = (home / "slot.tar.zst").read_bytes()
    rc, out, before, after = run(home)
    task(home / "work", "repo-7")
    p = regate(home, "repo-7")
    check(rc == 0 and after == [] and hashlib.sha256(good).hexdigest() in buried(home) and p.returncode == REFUSED
          and "slot.discarded" in p.stderr and (home / "slot.tar.zst").read_bytes() == good,
          f"{name} ({rc}, {p.returncode}, {p.stderr.replace(str(home), 'HOME')!r})")


def bound(home: Path) -> int:
    real = home / "bound.tar.zst"
    (home / "slot.tar.zst").rename(real)
    fd = os.open(real, os.O_RDONLY)
    (home / "slot.tar.zst").symlink_to(f"/proc/{os.getpid()}/fd/{fd}")
    return fd


@case("a reset whose bound snapshot was renamed over before it took the lock refuses, discarding and recording nothing")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    fd = bound(home)
    (home / "bound.tar.zst").unlink()
    try:
        kept(name, home, "was replaced before this reset took the lock")
    finally:
        os.close(fd)


@case("a reset whose bound snapshot is renamed over while it checks refuses before its record, discarding nothing")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    fd = bound(home)
    events_fifo(home, FROZEN, FROZEN, hook=lambda: (home / "bound.tar.zst").unlink())
    try:
        rc, out, before, after = run(home, None)
    finally:
        os.close(fd)
    check(rc == REFUSED and before == after and "was replaced while this reset checked it" in out and buried(home) == [],
          f"{name} ({rc}, {out!r}, {len(buried(home))} recorded)")


@case("a missing slot.discarded keeps every task, and the reset does not create it")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    (home / "slot.discarded").unlink()
    rc, out, before, after = run(home)
    check(rc == REFUSED and before == after and "slot.discarded" in out and "nothing discarded" in out
          and not (home / "slot.discarded").exists(), f"{name} ({rc}, {out!r})")


@case("the reset appends to slot.discarded, never creating it, and syncs it before it unlinks anything")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    strace = shutil.which("strace")
    if not strace or subprocess.run([strace, "-o", "/dev/null", "true"], capture_output=True).returncode:
        print(f"SKIP: {name}: strace cannot trace here")
        return
    log = home / "strace"
    rc, out, before, after = run(home, wrap=(strace, "-qq", "-o", str(log), "-e", "trace=openat,fsync,unlink,unlinkat"))
    seq: list[str] = []
    fds: set[str] = set()
    for line in log.read_text().splitlines():
        if line.startswith("openat(") and "slot.discarded" in line and "= " in line:
            fds.add(line.rsplit("= ", 1)[1].split()[0])
            seq.append("open" if "O_APPEND" in line and "O_CREAT" not in line and "O_TRUNC" not in line else line)
        elif line.startswith("fsync(") and line[6:line.index(")")] in fds:
            seq.append("fsync")
        elif line.startswith(("unlink(", "unlinkat(")):
            seq.append("unlink")
    check(rc == 0 and after == [] and seq[:3] == ["open", "fsync", "unlink"] and buried(home) == [sha(home / "slot.tar.zst")],
          f"{name} ({rc}, {seq[:4]})")


@case("a guest thawed while the tar ran fails the gate after the tar: the .part is dropped and the snapshot kept")
def _(name, home):
    task(home / "work", "t2")
    snapshot(home, "t2")
    good = (home / "slot.tar.zst").read_bytes()
    (home / "cgroup.events").write_text(FROZEN)
    p = gate(home, "sh", "-c", 'echo new > "$1"; printf "populated 1\\nfrozen 0\\n" > "$2"', "sh",
             str(home / "t2.part"), str(home / "cgroup.events"))
    check(p.returncode == 1 and "the guest runs unfrozen" in p.stderr and (home / "slot.tar.zst").read_bytes() == good
          and not (home / "t2.part").exists(), f"{name} ({p.returncode}, {p.stderr.replace(str(home), 'HOME')!r})")


@case("a task whose repo is a symlink to a checkout elsewhere in the home goes without touching that checkout's HEAD")
def _(name, home):
    (home / "keep").mkdir()
    elsewhere = task(home / "keep", "t1")
    (home / "work" / "t1").mkdir()
    (home / "work" / "t1" / "repo").symlink_to(elsewhere)
    snapshot(home, "t1")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [] and (elsewhere / ".git" / "HEAD").is_file(), f"{name} ({rc}, {out!r})")


@case("a held slot lock keeps every task")
def _(name, home):
    task(home / "work")
    snapshot(home, "t1")
    with open(home / "slot.lock") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        kept(name, home, "slot.lock is held by a snapshot or reset of this slot")


def keep(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([PROGRAM, "--keep", str(home / "slot.tar.zst"), str(home / "kept"), str(home / "slot.lock")],
                          capture_output=True, text=True, timeout=60)


def state(home: Path) -> tuple[bytes | None, list[str], bytes]:
    snap = home / "slot.tar.zst"
    kept_dir = home / "kept"
    return (snap.read_bytes() if snap.is_file() else None, sorted(os.listdir(kept_dir)) if kept_dir.is_dir() else [],
            (home / "slot.discarded").read_bytes() if os.access(home / "slot.discarded", os.R_OK) else b"-")


@case("after a reset the keep renames the discarded task's archive into kept/ as slot-<sha256>.tar.zst, the same inode, "
      "so the slot's next snapshot runs, and a second keep finds no archive and refuses")
def _(name, home):
    (home / "kept").mkdir()
    task(home / "work", "t1")
    snapshot(home, "t1")
    good, ino = (home / "slot.tar.zst").read_bytes(), (home / "slot.tar.zst").stat().st_ino
    rc, out, before, after = run(home)
    p = keep(home)
    dest = home / "kept" / f"slot-{hashlib.sha256(good).hexdigest()}.tar.zst"
    moved = dest.is_file() and dest.read_bytes() == good and dest.stat().st_ino == ino and not (home / "slot.tar.zst").exists()
    task(home / "work", "t2")
    q = regate(home, "t2")
    again = keep(home)
    check(rc == 0 and after == [] and p.returncode == 0 and moved and q.returncode == 0
          and (home / "slot.tar.zst").read_text() == "new\n" and again.returncode == 1 and dest.read_bytes() == good
          and os.listdir(home / "kept") == [dest.name],
          f"{name} ({rc}, {p.returncode}, {p.stderr!r}, {q.returncode}, {q.stderr!r}, {again.returncode}, {again.stderr!r})")


def listed(home: Path) -> Path:
    kept_t1(home)
    (home / "slot.discarded").write_text(sha(home / "slot.tar.zst") + "\n")
    return home / "kept" / f"slot-{sha(home / 'slot.tar.zst')}.tar.zst"


def linked(home: Path, name: str) -> None:
    listed(home)
    (home / name).rename(home / "real")
    (home / name).symlink_to(home / "real")


for what, setup, needle in (
        ("an archive slot.discarded does not list (a refused reset kept the task)", kept_t1, "slot.discarded does not list"),
        ("no archive", lambda home: None, "slot.tar.zst"),
        ("a listed archive beside a slot.discarded holding a token that is no sha256",
         lambda home: listed(home) and (home / "slot.discarded").write_text(
             sha(home / "slot.tar.zst") + "\n" + "A" * 64 + "\n"), "holds a record that is no sha256"),
        ("an unreadable slot.discarded", lambda home: listed(home) and (home / "slot.discarded").chmod(0), "slot.discarded"),
        ("no kept dir", lambda home: listed(home) and (home / "kept").rmdir(), "kept"),
        ("a kept archive of that sha256 already there", lambda home: listed(home).write_bytes(b"older\n"), "already"),
        ("a listed archive that is a symlink", lambda home: linked(home, "slot.tar.zst"),
         "slot.tar.zst is unreadable or a symlink"),
        ("a kept dir that is a symlink", lambda home: linked(home, "kept"), "kept is no directory, a symlink")):
    @case(f"the keep refuses {what} and changes nothing")
    def _(name, home, setup=setup, needle=needle):
        (home / "kept").mkdir()
        setup(home)
        before = state(home)
        p = keep(home)
        after = state(home)
        err = p.stderr.replace(str(home), "HOME")
        check(p.returncode == 1 and needle in err and "nothing moved" in err and before == after,
              f"{name} ({p.returncode}, {err!r})")


@case("a held slot lock makes the keep refuse and change nothing")
def _(name, home):
    (home / "kept").mkdir()
    listed(home)
    before = state(home)
    with open(home / "slot.lock") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        p = keep(home)
    check(p.returncode == 1 and "slot.lock is held" in p.stderr and state(home) == before, f"{name} ({p.returncode}, {p.stderr!r})")


@case("a wrong argument count prints a usage line")
def _(name, home):
    p = subprocess.run([PROGRAM, str(home / "work")], capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and p.stderr.startswith("usage: worker-reset"), f"{name} ({p.returncode}, {p.stderr!r})")


sys.exit(1 if failures else 0)
