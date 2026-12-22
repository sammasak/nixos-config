"""worker-reset discards a slot's task dirs only when every one is pushed and clean or in the slot's snapshot.

test-worker-reset.py PROGRAM TAR: each case plants a slot's work/ (git repos with a bare remote, a snapshot made
by TAR, the tar line of the slot's worker-snapshot unit with its exclusions, the container's cgroup.events) and runs
PROGRAM WORK SNAPSHOT EVENTS; a refusal must exit 1 and leave every file in place, byte for byte.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROGRAM, TAR = sys.argv[1], shlex.split(sys.argv[2])
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def task(work: Path, remote: Path, tid: str, *, push: bool = True, state: str = "done") -> Path:
    d = work / tid
    git(remote.parent, "init", "-q", "--bare", "-b", "main", str(remote))
    git(d.parent, "clone", "-q", f"ssh://forge.invalid{remote}", str(d / "repo"))
    repo = d / "repo"
    git(repo, "switch", "-q", "-c", f"pool/{tid}")
    (repo / "a.txt").write_text("one\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "one")
    if push:
        git(repo, "push", "-q", "origin", f"pool/{tid}")
    (d / "task.json").write_text(json.dumps({"id": tid, "state": state}) + "\n")
    (d / "HANDOFF.md").write_text("# Handoff\n")
    return repo


def snapshot(home: Path, snap: Path, tid: str, later: float = 5) -> None:
    sessions = home / "sessions"
    sessions.write_bytes(b"")
    argv = [a.replace("%i", tid) for a in TAR]
    for flag, value in (("-cf", snap), ("-C", home), ("-T", sessions)):
        argv[argv.index(flag) + 1] = str(value)
    subprocess.run(argv, check=True)
    if later:
        os.utime(snap, (time.time() + later,) * 2)


def held(home: Path) -> str:
    return subprocess.run(["tar", "--zstd", "-tf", str(home / "slot.tar.zst")], capture_output=True, text=True).stdout


def files(work: Path) -> list[tuple[str, str]]:
    return sorted((str(p.relative_to(work)), os.readlink(p) if p.is_symlink() else p.read_text(errors="replace")
                   if p.is_file() else "dir") for p in work.rglob("*"))


def run(home: Path, events: str | None = "populated 1\nfrozen 1\n") -> tuple[int, str, list[str], list[str]]:
    ev = home / "cgroup.events"
    if events is not None:
        ev.write_text(events)
    work = home / "work"
    before = files(work)
    p = subprocess.run([PROGRAM, str(work), str(home / "slot.tar.zst"), str(ev)], capture_output=True, text=True,
                       errors="replace", timeout=120)
    return p.returncode, (p.stdout + p.stderr).replace(str(home), "HOME"), before, files(work)


def case(name: str):
    def wrap(fn):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "work").mkdir()
            (home / "remotes").mkdir()
            fn(name, home, home / "remotes")
        return fn
    return wrap


os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_COUNT="1",
                  GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false")
FAKE_SSH = Path(tempfile.mkdtemp()) / "ssh"
FAKE_SSH.write_text('#!/bin/sh\nexec sh -c "$2"\n')
FAKE_SSH.chmod(0o755)
os.environ.update(GIT_SSH_COMMAND=str(FAKE_SSH), GIT_SSH_VARIANT="simple")


@case("an unpushed head is refused and kept")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1", push=False)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out and "unpushed" in out, f"{name} ({rc}, {out!r})")


@case("a commit beyond the pushed head is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "two")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit on a detached HEAD (mid-rebase, a checked-out sha) is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "--detach")
    (repo / "a.txt").write_text("detached\n")
    git(repo, "commit", "-q", "-am", "detached")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit held only by a tag is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "--detach")
    (repo / "a.txt").write_text("tagged\n")
    git(repo, "commit", "-q", "-am", "tagged")
    git(repo, "tag", "keep")
    git(repo, "switch", "-q", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("a linked worktree outside the task dir, with an unpushed commit on its detached HEAD, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    wt = home / "wt"
    git(repo, "worktree", "add", "-q", "--detach", str(wt))
    (wt / "a.txt").write_text("worktree\n")
    git(wt, "commit", "-q", "-am", "worktree")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "linked worktree" in out, f"{name} ({rc}, {out!r})")


@case("a clean linked worktree is refused: its own files would be orphaned")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "worktree", "add", "-q", "--detach", str(home / "wt"))
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "linked worktree" in out, f"{name} ({rc}, {out!r})")


@case("a repo with a submodule is refused: its unpushed commits and stash are not checked")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    sub = remotes / "sub"
    git(remotes, "init", "-q", "-b", "main", str(sub))
    (sub / "s.txt").write_text("s\n")
    git(sub, "add", "s.txt")
    git(sub, "commit", "-q", "-m", "s")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "sub")
    git(repo, "commit", "-q", "-m", "sub")
    git(repo, "push", "-q", "origin", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a submodule" in out, f"{name} ({rc}, {out!r})")


@case("a nested repo in an ignored build dir, with a local-only commit, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("target/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    dep = repo / "target" / "dep"
    git(repo, "init", "-q", "-b", "main", str(dep))
    (dep / "d.txt").write_text("d\n")
    git(dep, "add", "d.txt")
    git(dep, "commit", "-q", "-m", "local only")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out, f"{name} ({rc}, {out!r})")


@case("a removed submodule's repo left in .git/modules is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    sub = remotes / "sub"
    git(remotes, "init", "-q", "-b", "main", str(sub))
    (sub / "s.txt").write_text("s\n")
    git(sub, "add", "s.txt")
    git(sub, "commit", "-q", "-m", "s")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "sub")
    git(repo, "commit", "-q", "-m", "sub")
    git(repo, "submodule", "deinit", "-q", "-f", "sub")
    git(repo, "rm", "-q", "-f", "sub")
    git(repo, "commit", "-q", "-m", "drop sub")
    git(repo, "push", "-q", "origin", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out, f"{name} ({rc}, {out!r})")


for flag in ("--assume-unchanged", "--skip-worktree"):
    @case(f"an edit hidden from git status by {flag} is refused")
    def _(name, home, remotes, flag=flag):
        repo = task(home / "work", remotes / "a.git", "t1")
        git(repo, "update-index", flag, "a.txt")
        (repo / "a.txt").write_text("hidden edit\n")
        rc, out, before, after = run(home)
        check(rc == 1 and before == after and "hidden from git status" in out, f"{name} ({rc}, {out!r})")


@case("the guest repo's core.fsmonitor command never runs in the checker")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    ran = home / "fsmonitor-ran"
    hook = home / "fsmonitor"
    hook.write_text(f"#!/bin/sh\ntouch {ran}\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    rc, out, before, after = run(home)
    check(rc == 0 and not ran.exists(), f"{name} ({rc}, {out!r}, ran={ran.exists()})")


@case("an unreadable dir inside repo is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("target/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    (repo / "target" / "x").mkdir(parents=True)
    (repo / "target").chmod(0)
    rc, out, before, after = run(home)
    (repo / "target").chmod(0o755)
    check(rc == 1 and "unreadable dir" in out and (repo / "target" / "x").is_dir(), f"{name} ({rc}, {out!r})")


@case("an unreadable dir in a snapshotted task is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    (repo / "notes" / "x").mkdir(parents=True)
    snapshot(home, home / "slot.tar.zst", "t1")
    (repo / "notes").chmod(0)
    rc, out, before, after = run(home)
    (repo / "notes").chmod(0o755)
    check(rc == 1 and "a path in the task dir is unreadable" in out and (repo / "notes" / "x").is_dir()
          and (repo / "a.txt").is_file(), f"{name} ({rc}, {out!r})")


@case("a push to a bare remote stored inside the task dir does not count as pushed")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    bk = repo / ".git" / "bk.git"
    git(repo, "init", "-q", "--bare", str(bk))
    git(repo, "remote", "add", "bk", str(bk))
    git(repo, "push", "-q", "bk", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an origin that is a local path is refused, though its refs/remotes hold every commit")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "set-url", "origin", str(remotes / "a.git"))
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "local path" in out, f"{name} ({rc}, {out!r})")


@case("an origin whose push URL is a local path is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "set-url", "--push", "origin", f"file://{remotes / 'a.git'}")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "local path" in out, f"{name} ({rc}, {out!r})")


@case("a repo with no origin remote is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "rename", "origin", "upstream")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "no origin" in out and "No such remote" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit on a branch that is not checked out is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "-c", "side")
    (repo / "a.txt").write_text("side\n")
    git(repo, "commit", "-q", "-am", "side")
    git(repo, "switch", "-q", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("a dirty tree is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "new.txt").write_text("x\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "uncommitted" in out, f"{name} ({rc}, {out!r})")


@case("a stash is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "a.txt").write_text("stashed\n")
    git(repo, "stash", "-q")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "stash" in out, f"{name} ({rc}, {out!r})")


@case("a file beside repo other than task.json and HANDOFF.md is refused")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    (home / "work" / "t1" / "notes.md").write_text("x\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "notes.md" in out, f"{name} ({rc}, {out!r})")


@case("a task dir without a repo is refused")
def _(name, home, remotes):
    (home / "work" / "t1").mkdir()
    (home / "work" / "t1" / "task.json").write_text("{}\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out, f"{name} ({rc}, {out!r})")


@case("a pushed and clean task is discarded, ignored build output with it")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("target\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("x\n")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [] and (home / "work").is_dir(), f"{name} ({rc}, {out!r}, {after})")


@case("an unpushed task not yet done, in the slot's snapshot, is discarded")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1", push=False, state="running")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


def result_task(work: Path, remotes: Path) -> Path:
    task(work, remotes / "a.git", "a")
    repo = task(work, remotes / "b.git", "b")
    (repo / "src").mkdir()
    (repo / "src" / "result.py").write_text("value = 1\n")
    git(repo, "add", "src/result.py")
    git(repo, "commit", "-q", "-m", "result")
    git(repo, "push", "-q", "origin", "pool/b")
    return repo


def edit(repo: Path) -> None:
    (repo / "src" / "result.py").write_text("value = 42\n")


def stage(repo: Path) -> None:
    edit(repo)
    git(repo, "add", "src/result.py")


def untracked(path: str):
    return lambda repo: (repo / path).write_text("value = 7\n")


def unpushed_branch(repo: Path) -> None:
    git(repo, "switch", "-q", "-c", "result-x")
    (repo / "a.txt").write_text("on result-x\n")
    git(repo, "commit", "-q", "-am", "result-x")
    git(repo, "switch", "-q", "pool/b")


for what, change in (("a tracked edit in src/result.py", edit), ("a staged edit of src/result.py", stage),
                     ("an untracked result.py", untracked("result.py")),
                     ("an untracked src/result-x.py", untracked("src/result-x.py")),
                     ("an unpushed commit on branch result-x", unpushed_branch)):
    @case(f"{what}, left out by the snapshot's result* exclusion, keeps both tasks")
    def _(name, home, remotes, change=change):
        change(result_task(home / "work", remotes))
        snapshot(home, home / "slot.tar.zst", "b")
        rc, out, before, after = run(home)
        check(rc == 1 and before == after and "work/b" in out and "work/a" not in out, f"{name} ({rc}, {out!r})")


@case("a complete snapshot of unpushed, staged, edited and untracked work, ignored build output left out, "
      "is discarded and extracts to the same HEAD, index and bytes")
def _(name, home, remotes):
    work = home / "work"
    task(work, remotes / "a.git", "a")
    repo = task(work, remotes / "b.git", "b")
    (repo / ".gitignore").write_text("result\ntarget\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "unpushed")
    (repo / "staged.txt").write_text("staged\n")
    git(repo, "add", "staged.txt")
    (repo / "a.txt").write_text("edited\n")
    (repo / "notes.txt").write_text("untracked\n")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("build\n")
    (repo / "result").symlink_to("/nix/store")
    want = (git(repo, "rev-parse", "HEAD"), git(repo, "ls-files", "-s"), git(repo, "status", "--porcelain"),
            [f for f in files(work) if f[0].split("/")[0] == "b" and "/target" not in f[0] and f[0] != "b/repo/result"])
    snapshot(home, home / "slot.tar.zst", "b")
    rc, out, before, after = run(home)
    dst = home / "dst"
    dst.mkdir()
    subprocess.run(["tar", "--zstd", "-xf", str(home / "slot.tar.zst"), "-C", str(dst)], check=True)
    back = dst / "work" / "b" / "repo"
    restored = files(dst / "work")
    got = (git(back, "rev-parse", "HEAD"), git(back, "ls-files", "-s"), git(back, "status", "--porcelain"), restored)
    diff = [g for g, w in zip(got[:3], want[:3]) if g != w] + sorted(set(restored) ^ set(want[3]))
    check(rc == 0 and after == [] and got == want, f"{name} ({rc}, {out!r}, differs: {diff})")


@case("an untracked target dir git does not ignore, left out by the snapshot's target exclusion, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    (repo / "target").mkdir()
    (repo / "target" / "notes.md").write_text("only copy\n")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after, f"{name} ({rc}, {out!r})")


def nested_dep(repo: Path, where: str, *init: str) -> Path:
    (repo / ".gitignore").write_text(f"{where.split('/')[0]}/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", f"pool/{repo.parent.name}")
    dep = repo / where
    git(repo, "init", "-q", "-b", "main", *init, str(dep))
    (dep / "d.txt").write_text("local only\n")
    git(dep, "add", "d.txt")
    git(dep, "commit", "-q", "-m", "local only")
    return dep


@case("a nested repo with a local-only commit under an ignored target/, left out by the snapshot, keeps both tasks")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "a")
    dep = nested_dep(task(home / "work", remotes / "b.git", "b"), "target/dep")
    snapshot(home, home / "slot.tar.zst", "b")
    rc, out, before, after = run(home)
    kept = (dep / ".git").is_dir() and git(dep, "log", "--format=%s").strip() == "local only"
    check(rc == 1 and before == after and kept, f"{name} ({rc}, {out!r})")


@case("a commit in an ignored nested repo after the snapshot that held it keeps both tasks")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "a")
    dep = nested_dep(task(home / "work", remotes / "b.git", "b"), "vendor/dep")
    time.sleep(1.1)
    snapshot(home, home / "slot.tar.zst", "b")
    os.utime(home / "slot.tar.zst")
    time.sleep(1.1)
    (dep / "d.txt").write_text("after the snapshot\n")
    git(dep, "commit", "-q", "-am", "after")
    rc, out, before, after = run(home)
    kept = (dep / ".git").is_dir() and git(dep, "log", "-1", "--format=%s").strip() == "after"
    listed = held(home)
    check("work/b/repo/vendor/dep/.git/HEAD" in listed and rc == 1 and before == after and kept,
          f"{name} ({rc}, {out!r})")


@case("a tracked edit to src/result.py in an ignored nested repo whose .git the snapshot holds keeps both tasks")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "a")
    dep = nested_dep(task(home / "work", remotes / "b.git", "b"), "vendor/dep")
    (dep / "src").mkdir()
    (dep / "src" / "result.py").write_text("value = 1\n")
    git(dep, "add", "src")
    git(dep, "commit", "-q", "-m", "result")
    (dep / "src" / "result.py").write_text("value = 42\n")
    snapshot(home, home / "slot.tar.zst", "b")
    listed = held(home)
    rc, out, before, after = run(home)
    edit = dep / "src" / "result.py"
    kept = edit.exists() and edit.read_text() == "value = 42\n"
    check("work/b/repo/vendor/dep/.git/HEAD" in listed and "work/b/repo/vendor/dep/src/result.py" not in listed
          and rc == 1 and before == after and kept, f"{name} ({rc}, {out!r})")


@case("an ignored nested repo the snapshot holds in full still lets both tasks go")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "a")
    dep = nested_dep(task(home / "work", remotes / "b.git", "b"), "vendor/dep")
    (dep / "d.txt").write_text("edited, held by the snapshot\n")
    snapshot(home, home / "slot.tar.zst", "b")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


@case("a same-size edit after the snapshot, which keeps its real time, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    snapshot(home, home / "slot.tar.zst", "t1", later=0)
    time.sleep(0.05)
    (repo / "a.txt").write_text("two\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a.txt changed after the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("a same-size edit whose ctime equals the snapshot's mtime to the nanosecond is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    snapshot(home, home / "slot.tar.zst", "t1")
    (repo / "a.txt").write_text("two\n")
    ns = os.lstat(repo / "a.txt").st_ctime_ns
    os.utime(home / "slot.tar.zst", ns=(ns, ns))
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "changed after the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("a snapshot of another task does not cover this one")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1", push=False)
    task(home / "work", remotes / "b.git", "t2")
    snapshot(home, home / "slot.tar.zst", "t2")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out and "work/t2" not in out, f"{name} ({rc}, {out!r})")


@case("one blocked task keeps every task")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    task(home / "work", remotes / "b.git", "t2", push=False)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and any(f.startswith("t1/") for f, _ in after), f"{name} ({rc}, {out!r})")


@case("a running guest that is not frozen is refused")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    rc, out, before, after = run(home, "populated 1\nfrozen 0\n")
    check(rc == 1 and before == after and "frozen" in out, f"{name} ({rc}, {out!r})")


@case("a stopped guest needs no freeze")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    rc, out, before, after = run(home, None)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


@case("an empty work dir is already reset")
def _(name, home, remotes):
    rc, out, before, after = run(home, "populated 0\nfrozen 0\n")
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r})")


def ignore(repo: Path, patterns: str) -> None:
    (repo / ".gitignore").write_text(patterns)
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", f"pool/{repo.parent.name}")


def only_copy(repo: Path, bare: Path) -> None:
    git(repo, "init", "-q", "--bare", str(bare))
    git(repo, "switch", "-q", "-c", "only")
    (repo / "a.txt").write_text("only copy\n")
    git(repo, "commit", "-q", "-am", "only copy")
    git(repo, "push", "-q", str(bare), "only")
    git(repo, "switch", "-q", f"pool/{repo.parent.name}")
    git(repo, "branch", "-q", "-D", "only")


def has_only_copy(bare: Path) -> bool:
    return git(bare, "log", "-1", "--format=%s", "only").strip() == "only copy"


@case("an ignored PLAN.md listed in .git/info/exclude keeps a pushed, clean, done task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".git" / "info" / "exclude").write_text("PLAN.md\n")
    (repo / "PLAN.md").write_text("only copy\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "ignored files outside the build dirs: PLAN.md" in out,
          f"{name} ({rc}, {out!r})")


@case("a core.excludesFile that ignores everything keeps a task with an untracked new.rs")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (home / "work" / "t1" / "repo" / ".git" / "all").write_text("*\n")
    git(repo, "config", "core.excludesFile", str(repo / ".git" / "all"))
    (repo / "new.rs").write_text("fn main() {}\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "new.rs" in out, f"{name} ({rc}, {out!r})")


@case("an ignored .env keeps a pushed, clean, done task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    ignore(repo, ".env\ntarget/\n")
    (repo / ".env").write_text("only copy\n")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("build\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "build dirs: .env," in out and "target" not in out,
          f"{name} ({rc}, {out!r})")


@case("an ignored bare repo bk.git holding the only copy of a deleted branch keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".git" / "info" / "exclude").write_text("*.git\n")
    only_copy(repo, repo / "bk.git")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and has_only_copy(repo / "bk.git"), f"{name} ({rc}, {out!r})")


@case("a bare repo at .git/bk.git holding the only copy of a deleted branch keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    only_copy(repo, repo / ".git" / "bk.git")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out and has_only_copy(repo / ".git" / "bk.git"),
          f"{name} ({rc}, {out!r})")


@case("a bare repo under an ignored target/ holding the only copy of a deleted branch keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    ignore(repo, "target/\n")
    only_copy(repo, repo / "target" / "mirror.git")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out
          and has_only_copy(repo / "target" / "mirror.git"), f"{name} ({rc}, {out!r})")


@case("a bare repo under an ignored target/, left out by the snapshot, keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    ignore(repo, "target/\n")
    git(repo, "push", "-q", "origin", "--delete", "pool/t1")
    only_copy(repo, repo / "target" / "mirror.git")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check("work/t1/repo/target" not in held(home) and rc == 1 and before == after
          and has_only_copy(repo / "target" / "mirror.git"), f"{name} ({rc}, {out!r})")


@case("a repo created at .git/keep with a local-only commit keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    keep = repo / ".git" / "keep"
    git(repo, "init", "-q", "-b", "main", str(keep))
    (keep / "k.txt").write_text("only copy\n")
    git(keep, "add", "k.txt")
    git(keep, "commit", "-q", "-m", "only copy")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out, f"{name} ({rc}, {out!r})")


@case("a same-size edit with its mtime restored, under the guest's core.trustctime=false and checkStat=minimal, "
      "is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "config", "core.trustctime", "false")
    git(repo, "config", "core.checkStat", "minimal")
    old = time.time() - 1000
    os.utime(repo / "a.txt", (old, old))
    git(repo, "update-index", "-q", "--refresh")
    st = os.stat(repo / "a.txt")
    time.sleep(1.1)
    (repo / "a.txt").write_text("two\n")
    os.utime(repo / "a.txt", ns=(st.st_atime_ns, st.st_mtime_ns))
    hidden = git(repo, "status", "--porcelain") == ""
    rc, out, before, after = run(home)
    check(hidden and rc == 1 and before == after and "uncommitted" in out, f"{name} ({rc}, {out!r})")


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


FROZEN, THAWED = "populated 1\nfrozen 1\n", "populated 1\nfrozen 0\n"


@case("a guest thawed while the checker scans keeps every task")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    events_fifo(home, FROZEN, THAWED)
    rc, out, before, after = run(home, None)
    check(rc == 1 and before == after and "unfrozen" in out and "nothing more discarded" in out,
          f"{name} ({rc}, {out!r})")


@case("a guest running unfrozen at the scan keeps every task, though it is frozen by the discard")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    events_fifo(home, THAWED, FROZEN)
    rc, out, before, after = run(home, None)
    check(rc == 1 and before == after and "unfrozen: refused, nothing discarded" in out, f"{name} ({rc}, {out!r})")


@case("a guest thawed after the first discard keeps the next task")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    task(home / "work", remotes / "b.git", "t2")
    events_fifo(home, FROZEN, FROZEN, THAWED)
    rc, out, before, after = run(home, None)
    kept = {f.split("/")[0] for f, _ in after}
    check(rc == 1 and kept == {"t2"} and "unfrozen before work/t2" in out, f"{name} ({rc}, {out!r}, {kept})")


for what, body in (("state running", '{"id": "t1", "state": "running"}'), ("no state", '{"id": "t1"}'),
                   ("a list", '["done"]'), ("broken JSON", '{"state": "done"'), ("no task.json", None)):
    @case(f"a pushed and clean task whose task.json has {what} is not done and is refused")
    def _(name, home, remotes, body=body):
        task(home / "work", remotes / "a.git", "t1")
        tj = home / "work" / "t1" / "task.json"
        if body is None:
            tj.unlink()
        else:
            tj.write_text(body + "\n")
        rc, out, before, after = run(home)
        check(rc == 1 and before == after and "task not done, and no snapshot holds it" in out,
              f"{name} ({rc}, {out!r})")


@case("an untracked :foo/target/notes.md git does not ignore, left out by the snapshot, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    (repo / ".gitignore").write_text("/foo/target\n")
    (repo / ":foo" / "target").mkdir(parents=True)
    (repo / ":foo" / "target" / "notes.md").write_text("only copy\n")
    untracked = "?? .gitignore\n?? :foo/target/notes.md\n" == git(repo, "status", "--porcelain", "-uall")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(untracked and rc == 1 and before == after and "git does not ignore it" in out, f"{name} ({rc}, {out!r})")


def replace_file_with_link(repo: Path) -> None:
    (repo / "n").unlink()
    (repo / "n").symlink_to("wxyz")


def replace_dir_with_file(repo: Path) -> None:
    (repo / "d" / "x").unlink()
    (repo / "d").rmdir()
    (repo / "d").write_text("x\n")


for what, change in (("a resized file", lambda repo: (repo / "a.txt").write_text("three\n")),
                     ("a file replaced by a symlink of the same size", replace_file_with_link),
                     ("a dir replaced by a file", replace_dir_with_file)):
    @case(f"{what} after the snapshot, whose time cannot tell, is refused")
    def _(name, home, remotes, change=change):
        repo = task(home / "work", remotes / "a.git", "t1", push=False)
        (repo / "n").write_text("abcd")
        (repo / "d").mkdir()
        (repo / "d" / "x").write_text("x\n")
        snapshot(home, home / "slot.tar.zst", "t1")
        change(repo)
        rc, out, before, after = run(home)
        check(rc == 1 and before == after and "differs from the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit on branch result-x, its ref left out by an ignored result* exclusion, keeps the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    ignore(repo, "result*\n")
    git(repo, "switch", "-q", "-c", "result-x")
    (repo / "a.txt").write_text("on result-x\n")
    git(repo, "commit", "-q", "-am", "result-x")
    git(repo, "switch", "-q", "pool/t1")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check("work/t1/repo/.git/refs/heads/result-x" not in held(home) and rc == 1 and before == after
          and (repo / ".git" / "refs" / "heads" / "result-x").is_file(), f"{name} ({rc}, {out!r})")


@case("a tracked edit to src/result.py in an ignored nested repo whose .git is a file keeps both tasks")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "a")
    dep = nested_dep(task(home / "work", remotes / "b.git", "b"), "vendor/dep", "--separate-git-dir",
                     str(home / "sep"))
    (dep / "src").mkdir()
    (dep / "src" / "result.py").write_text("value = 1\n")
    git(dep, "add", "src")
    git(dep, "commit", "-q", "-m", "result")
    (dep / "src" / "result.py").write_text("value = 42\n")
    snapshot(home, home / "slot.tar.zst", "b")
    rc, out, before, after = run(home)
    check((dep / ".git").is_file() and "work/b/repo/vendor/dep/src/result.py" not in held(home) and rc == 1
          and before == after and "work/a" not in out, f"{name} ({rc}, {out!r})")


@case("an edit to a force-added result.py that matches an ignore pattern, left out by the snapshot, is refused")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("result*\n")
    (repo / "result.py").write_text("value = 1\n")
    git(repo, "add", ".gitignore")
    git(repo, "add", "-f", "result.py")
    git(repo, "commit", "-q", "-m", "result")
    git(repo, "push", "-q", "origin", "pool/t1")
    (repo / "result.py").write_text("value = 42\n")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "result.py is not in the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("ignored build output and an untracked result.py git does not ignore, both left out, keep the task")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1")
    ignore(repo, "target/\n")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("build\n")
    (repo / "result.py").write_text("only copy\n")
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "result.py is not in the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("an ignored .env the snapshot does not hold keeps the task, though its time cannot tell")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    ignore(repo, ".env\n")
    snapshot(home, home / "slot.tar.zst", "t1")
    (repo / ".env").write_text("only copy\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and ".env is not in the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("build output beside repo, which the snapshot left out, keeps the task")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1", push=False)
    snapshot(home, home / "slot.tar.zst", "t1")
    (home / "work" / "t1" / "target").mkdir()
    (home / "work" / "t1" / "target" / "x").write_text("only copy\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "../target is not in the snapshot" in out, f"{name} ({rc}, {out!r})")


@case("an unreadable cgroup.events is refused")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    rc, out, before, after = run(home, "garbage\n")
    check(rc == 1 and before == after and "unreadable" in out, f"{name} ({rc}, {out!r})")


@case("a stray file and a symlinked task dir under work/ are refused as not task dirs, with no snapshot clause")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    task(home, remotes / "b.git", "t2")
    (home / "work" / "notes.md").write_text("x\n")
    (home / "work" / "t3").symlink_to(home / "t2")
    rc, out, before, after = run(home)
    lines = [line for line in out.splitlines() if "not a task dir" in line]
    check(rc == 1 and before == after and len(lines) == 2 and not any("snapshot" in line for line in lines)
          and (home / "t2" / "repo" / "a.txt").is_file(), f"{name} ({rc}, {out!r})")


for what, damage in (("truncated", lambda b: b[:len(b) // 2]),
                     ("corrupted", lambda b: b[:len(b) // 2] + bytes(x ^ 0xFF for x in b[len(b) // 2:]))):
    @case(f"a {what} snapshot counts as no snapshot: a pushed, clean task goes, an unpushed one stays")
    def _(name, home, remotes, damage=damage):
        repo = task(home / "work", remotes / "a.git", "t1")
        (repo / "blob.bin").write_bytes(os.urandom(1 << 18))
        git(repo, "add", "blob.bin")
        git(repo, "commit", "-q", "-m", "blob")
        git(repo, "push", "-q", "origin", "pool/t1")
        snap = home / "slot.tar.zst"
        snapshot(home, snap, "t1")
        snap.write_bytes(damage(snap.read_bytes()))
        rc, out, before, after = run(home)
        task(home / "work", remotes / "b.git", "t2", push=False)
        rc2, out2, before2, after2 = run(home)
        check(rc == 0 and after == [] and rc2 == 1 and before2 == after2 and "unpushed" in out2
              and "the snapshot is unreadable" in out2, f"{name} ({rc}, {out!r}, {rc2}, {out2!r})")


@case("an unreadable task dir is refused by name")
def _(name, home, remotes):
    task(home / "work", remotes / "a.git", "t1")
    (home / "work" / "t1").chmod(0)
    rc, out, before, after = run(home)
    (home / "work" / "t1").chmod(0o755)
    check(rc == 1 and "work/t1: unreadable task dir" in out and (home / "work" / "t1" / "repo").is_dir(),
          f"{name} ({rc}, {out!r})")


@case("a wrong argument count prints a usage line")
def _(name, home, remotes):
    p = subprocess.run([PROGRAM, str(home / "work")], capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and p.stderr.startswith("usage: worker-reset"), f"{name} ({p.returncode}, {p.stderr!r})")


@case("a non-UTF-8 name in ignored build output the snapshot left out does not stop the discard")
def _(name, home, remotes):
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    ignore(repo, "target/\n")
    (repo / "target").mkdir()
    os.close(os.open(os.fsencode(repo / "target") + b"/\xff", os.O_CREAT | os.O_WRONLY))
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


sys.exit(1 if failures else 0)
