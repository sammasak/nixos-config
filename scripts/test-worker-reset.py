"""worker-reset discards a slot's task dirs only when every one is pushed and clean or in the slot's snapshot.

test-worker-reset.py PROGRAM: each case plants a slot's work/ (git repos with a bare remote, a PR 6 style
snapshot, the container's cgroup.events) and runs PROGRAM WORK SNAPSHOT EVENTS; a refusal must exit 1 and
leave every file in place.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROGRAM = sys.argv[1]
PRODUCER = sys.argv[2:]
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def task(work: Path, remote: Path, tid: str, *, push: bool = True) -> Path:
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
    (d / "task.json").write_text(f'{{"id": "{tid}"}}\n')
    (d / "HANDOFF.md").write_text("# Handoff\n")
    return repo


def snapshot(home: Path, snap: Path, tid: str, *flags: str) -> None:
    subprocess.run(["tar", "--zstd", *flags, "-cf", str(snap), "-C", str(home), f"work/{tid}"], check=True)
    later = time.time() + 5
    os.utime(snap, (later, later))


def files(work: Path) -> list[str]:
    return sorted(str(p.relative_to(work)) for p in work.rglob("*"))


def run(home: Path, events: str | None = "populated 1\nfrozen 1\n") -> tuple[int, str, list[str], list[str]]:
    ev = home / "cgroup.events"
    if events is not None:
        ev.write_text(events)
    work = home / "work"
    before = files(work)
    p = subprocess.run([PROGRAM, str(work), str(home / "slot.tar.zst"), str(ev)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr, before, files(work)


def case(name: str):
    def wrap(fn):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            (home / "work").mkdir()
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
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1", push=False)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out and "unpushed" in out, f"{name} ({rc}, {out!r})")


@case("a commit beyond the pushed head is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "a.txt").write_text("two\n")
    git(repo, "commit", "-q", "-am", "two")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit on a detached HEAD (mid-rebase, a checked-out sha) is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "--detach")
    (repo / "a.txt").write_text("detached\n")
    git(repo, "commit", "-q", "-am", "detached")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit held only by a tag is refused")
def _(name, home, remotes):
    remotes.mkdir()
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
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    wt = home / "wt"
    git(repo, "worktree", "add", "-q", "--detach", str(wt))
    (wt / "a.txt").write_text("worktree\n")
    git(wt, "commit", "-q", "-am", "worktree")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "linked worktree" in out, f"{name} ({rc}, {out!r})")


@case("a clean linked worktree is refused: its own files would be orphaned")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "worktree", "add", "-q", "--detach", str(home / "wt"))
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "linked worktree" in out, f"{name} ({rc}, {out!r})")


@case("a repo with a submodule is refused: its unpushed commits and stash are not checked")
def _(name, home, remotes):
    remotes.mkdir()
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


@case("a nested repo in an ignored path, with a local-only commit, is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("vendor/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    dep = repo / "vendor" / "dep"
    git(repo, "init", "-q", "-b", "main", str(dep))
    (dep / "d.txt").write_text("d\n")
    git(dep, "add", "d.txt")
    git(dep, "commit", "-q", "-m", "local only")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "a nested git repo" in out, f"{name} ({rc}, {out!r})")


@case("a removed submodule's repo left in .git/modules is refused")
def _(name, home, remotes):
    remotes.mkdir()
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
    check(rc == 1 and before == after and ".git/modules" in out, f"{name} ({rc}, {out!r})")


for flag in ("--assume-unchanged", "--skip-worktree"):
    @case(f"an edit hidden from git status by {flag} is refused")
    def _(name, home, remotes, flag=flag):
        remotes.mkdir()
        repo = task(home / "work", remotes / "a.git", "t1")
        git(repo, "update-index", flag, "a.txt")
        (repo / "a.txt").write_text("hidden edit\n")
        rc, out, before, after = run(home)
        check(rc == 1 and before == after and "hidden from git status" in out, f"{name} ({rc}, {out!r})")


@case("the guest repo's core.fsmonitor command never runs in the checker")
def _(name, home, remotes):
    remotes.mkdir()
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
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("cache/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    (repo / "cache" / "x").mkdir(parents=True)
    (repo / "cache").chmod(0)
    rc, out, before, after = run(home)
    (repo / "cache").chmod(0o755)
    check(rc == 1 and "unreadable dir" in out and (repo / "cache" / "x").is_dir(), f"{name} ({rc}, {out!r})")


@case("a push to a bare remote stored inside the task dir does not count as pushed")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    bk = repo / ".git" / "bk.git"
    git(repo, "init", "-q", "--bare", str(bk))
    git(repo, "remote", "add", "bk", str(bk))
    git(repo, "push", "-q", "bk", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("an origin that is a local path is refused, though its refs/remotes hold every commit")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "set-url", "origin", str(remotes / "a.git"))
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "local path" in out, f"{name} ({rc}, {out!r})")


@case("an origin whose push URL is a local path is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "set-url", "--push", "origin", f"file://{remotes / 'a.git'}")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "local path" in out, f"{name} ({rc}, {out!r})")


@case("a repo with no origin remote is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "remote", "rename", "origin", "upstream")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "no origin" in out, f"{name} ({rc}, {out!r})")


@case("an unpushed commit on a branch that is not checked out is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "-c", "side")
    (repo / "a.txt").write_text("side\n")
    git(repo, "commit", "-q", "-am", "side")
    git(repo, "switch", "-q", "pool/t1")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "1 unpushed" in out, f"{name} ({rc}, {out!r})")


@case("a dirty tree is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "new.txt").write_text("x\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "uncommitted" in out, f"{name} ({rc}, {out!r})")


@case("a stash is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / "a.txt").write_text("stashed\n")
    git(repo, "stash", "-q")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "stash" in out, f"{name} ({rc}, {out!r})")


@case("a file beside repo other than task.json and HANDOFF.md is refused")
def _(name, home, remotes):
    remotes.mkdir()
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
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    (repo / ".gitignore").write_text("target\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    git(repo, "push", "-q", "origin", "pool/t1")
    (repo / "target").mkdir()
    (repo / "target" / "out").write_text("x\n")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [] and (home / "work").is_dir(), f"{name} ({rc}, {out!r}, {after})")


@case("an unpushed task in the slot's snapshot is discarded")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1", push=False)
    snapshot(home, home / "slot.tar.zst", "t1")
    rc, out, before, after = run(home)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


def edited(work: Path, remote: Path, tid: str, name: str) -> Path:
    repo = task(work, remote, tid)
    (repo / "src").mkdir()
    (repo / "src" / name).write_text("value = 1\n")
    git(repo, "add", "src")
    git(repo, "commit", "-q", "-m", name)
    git(repo, "push", "-q", "origin", f"pool/{tid}")
    (repo / "src" / name).write_text("value = 42\n")
    return repo


@case("a snapshot the producer's exclusions cut short (a tracked edit to src/result.py) keeps both tasks")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "a")
    repo = edited(home / "work", remotes / "b.git", "b", "result.py")
    snapshot(home, home / "slot.tar.zst", "b", *PRODUCER)
    rc, out, before, after = run(home)
    edit = repo / "src" / "result.py"
    kept = edit.exists() and edit.read_text() == "value = 42\n"
    check(PRODUCER != [] and rc == 1 and before == after and kept and "work/b" in out, f"{name} ({rc}, {out!r})")


@case("a complete snapshot of a tracked edit lets both tasks go, and restores the edit")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "a")
    edited(home / "work", remotes / "b.git", "b", "value.py")
    snapshot(home, home / "slot.tar.zst", "b", *PRODUCER)
    rc, out, before, after = run(home)
    back = home / "restored"
    back.mkdir()
    subprocess.run(["tar", "--zstd", "-xf", str(home / "slot.tar.zst"), "-C", str(back)], check=True)
    restored = (back / "work" / "b" / "repo" / "src" / "value.py").read_text()
    check(rc == 0 and after == [] and restored == "value = 42\n", f"{name} ({rc}, {out!r}, {after}, {restored!r})")


@case("a snapshot the producer's exclusions cut short (an untracked result_parser.py) is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    (repo / "result_parser.py").write_text("print('only copy')\n")
    snapshot(home, home / "slot.tar.zst", "t1", *PRODUCER)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after, f"{name} ({rc}, {out!r})")


@case("a snapshot the producer's exclusions cut short (a local branch result-x under .git/refs) is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1")
    git(repo, "switch", "-q", "-c", "result-x")
    (repo / "a.txt").write_text("on result-x\n")
    git(repo, "commit", "-q", "-am", "result-x")
    snapshot(home, home / "slot.tar.zst", "t1", *PRODUCER)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after, f"{name} ({rc}, {out!r})")


@case("a snapshot that leaves out only git-ignored build output still covers the task")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    (repo / ".gitignore").write_text("target/\nresult\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-q", "-m", "ignore")
    (repo / "target" / "debug").mkdir(parents=True)
    (repo / "target" / "debug" / "bin").write_text("build\n")
    (repo / "result").symlink_to("/nix/store")
    snapshot(home, home / "slot.tar.zst", "t1", *PRODUCER)
    rc, out, before, after = run(home)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


@case("a task changed after its snapshot is refused")
def _(name, home, remotes):
    remotes.mkdir()
    repo = task(home / "work", remotes / "a.git", "t1", push=False)
    snapshot(home, home / "slot.tar.zst", "t1")
    old = time.time() - 60
    os.utime(home / "slot.tar.zst", (old, old))
    (repo / "a.txt").write_text("after\n")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "snapshot" in out, f"{name} ({rc}, {out!r})")


@case("a snapshot of another task does not cover this one")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1", push=False)
    task(home / "work", remotes / "b.git", "t2")
    snapshot(home, home / "slot.tar.zst", "t2")
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and "work/t1" in out and "work/t2" not in out, f"{name} ({rc}, {out!r})")


@case("one blocked task keeps every task")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1")
    task(home / "work", remotes / "b.git", "t2", push=False)
    rc, out, before, after = run(home)
    check(rc == 1 and before == after and any(f.startswith("t1/") for f in after), f"{name} ({rc}, {out!r})")


@case("a running guest that is not frozen is refused")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1")
    rc, out, before, after = run(home, "populated 1\nfrozen 0\n")
    check(rc == 1 and before == after and "frozen" in out, f"{name} ({rc}, {out!r})")


@case("a stopped guest needs no freeze")
def _(name, home, remotes):
    remotes.mkdir()
    task(home / "work", remotes / "a.git", "t1")
    rc, out, before, after = run(home, None)
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r}, {after})")


@case("an empty work dir is already reset")
def _(name, home, remotes):
    rc, out, before, after = run(home, "populated 0\nfrozen 0\n")
    check(rc == 0 and after == [], f"{name} ({rc}, {out!r})")


sys.exit(1 if failures else 0)
