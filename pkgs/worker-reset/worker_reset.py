#!/usr/bin/env python3
"""Give a worker slot a fresh task scratch area without losing work (#1688, worker-reset@SLOT).

worker-reset WORK SNAPSHOT EVENTS
    discard every task dir under WORK (the slot's ~/work) and exit 0, but only when each is safe to drop:
    its repo is clean, has no stash, linked worktree, submodule, nested repo, hidden file or commit outside
    origin's remote-tracking refs, its origin fetches and pushes to a forge URL, not a local path, and it holds
    nothing beside repo but task.json and HANDOFF.md; or SNAPSHOT (the slot's worker-snapshot archive) holds
    every path under work/ID, at its size, save ones git ignores and does not track (its build-dir exclusions)
    outside any .git dir and any nested repo's worktree, so a nested repo it left out, or any file of one, keeps
    the task, and nothing in the dir changed (ctime) after it was written. EVENTS is the guest's cgroup.events:
    the guest must be frozen or not running. Otherwise exit 1, naming each blocked dir, and discard nothing.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

BESIDE_REPO = {"repo", "task.json", "HANDOFF.md"}
FORGE = re.compile(r"(ssh|git|https?)://[^/]|(?!file:)[^/:]+:")


def git(repo: Path, *args: str, stdin: str = "", ok: tuple[int, ...] = (0,)) -> str | None:
    safe = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false"]
    p = subprocess.run(["git", "-C", str(repo), *safe, *args], input=stdin, capture_output=True, text=True,
                       check=False)
    return p.stdout if p.returncode in ok else None


def guest_busy(events: Path) -> str | None:
    try:
        fields = dict(line.split(" ", 1) for line in events.read_text().splitlines())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return f"{events} is unreadable"
    return None if fields.get("populated") == "0" or fields.get("frozen") == "1" else "the guest runs unfrozen"


def in_nested_repo(repo: Path, rel: str) -> bool:
    parent = (repo / rel).parent
    while parent != repo:
        if os.path.lexists(parent / ".git"):
            return True
        parent = parent.parent
    return False


def snapshotted(d: Path, snapshot: Path) -> bool:
    try:
        taken = snapshot.stat().st_mtime
        with tarfile.open(snapshot, "r:zst") as t:
            held = {m.name: m for m in t.getmembers()}
        missing = []
        for root, dirs, files in os.walk(d, onerror=raise_error):
            for n in [".", *dirs, *files]:
                path = os.path.normpath(os.path.join(root, n))
                st = os.lstat(path)
                m = held.get(f"work/{os.path.relpath(path, d.parent)}")
                if st.st_ctime > taken:
                    return False
                if m is None:
                    missing.append(os.path.relpath(path, d / "repo"))
                elif (m.isdir(), m.issym()) != (stat.S_ISDIR(st.st_mode), stat.S_ISLNK(st.st_mode)) or (
                        m.isfile() and m.size != st.st_size):
                    return False
    except (OSError, tarfile.TarError):
        return False
    if not missing:
        return True
    if any(p.split(os.sep)[0] in ("..", ".") or ".git" in p.split(os.sep) or in_nested_repo(d / "repo", p)
           for p in missing):
        return False
    ignored = git(d / "repo", "check-ignore", "-z", "--stdin", stdin="\0".join(missing) + "\0", ok=(0, 1))
    return ignored is not None and set(missing) <= set(ignored.split("\0"))


def raise_error(e: OSError) -> None:
    raise e


def nested_repo(repo: Path) -> bool | None:
    try:
        for root, dirs, files in os.walk(repo, onerror=raise_error):
            if Path(root) == repo:
                dirs[:] = [n for n in dirs if n != ".git"]
            elif ".git" in dirs or ".git" in files:
                return True
    except OSError:
        return None
    return False


def blocker(d: Path, snapshot: Path) -> str | None:
    if d.is_symlink() or not d.is_dir():
        return "not a task dir"
    if snapshotted(d, snapshot):
        return None
    extra = sorted(p.name for p in d.iterdir() if p.name not in BESIDE_REPO)
    status = git(d / "repo", "status", "--porcelain", "--untracked-files=all")
    stash = git(d / "repo", "stash", "list")
    ahead = git(d / "repo", "rev-list", "--all", "--not", "--remotes=origin")
    urls = git(d / "repo", "remote", "get-url", "--all", "origin")
    pushes = git(d / "repo", "remote", "get-url", "--push", "--all", "origin")
    trees = git(d / "repo", "worktree", "list", "--porcelain")
    subs = git(d / "repo", "submodule", "status", "--recursive")
    common = git(d / "repo", "rev-parse", "--path-format=absolute", "--git-common-dir")
    flags = git(d / "repo", "ls-files", "-v")
    if extra:
        return f"{', '.join(extra)} beside repo"
    if (status is None or stash is None or ahead is None or trees is None or subs is None or common is None
            or flags is None):
        return "no readable git repo"
    if urls is None or pushes is None:
        return "no origin remote"
    if status:
        return "uncommitted changes"
    if stash:
        return "a stash"
    if not all(FORGE.match(u) for u in (urls + pushes).split()):
        return "origin is a local path, not a forge"
    if trees.count("worktree ") > 1:
        return "a linked worktree"
    if subs:
        return "a submodule"
    if any(line[:1].islower() or line[:1] == "S" for line in flags.splitlines()):
        return "files hidden from git status (assume-unchanged or skip-worktree)"
    nested = nested_repo(d / "repo")
    if nested is None:
        return "an unreadable dir in repo"
    if nested:
        return "a nested git repo"
    if (Path(common.strip()) / "modules").exists():
        return "a submodule repo in .git/modules"
    return f"{len(ahead.split())} unpushed commit(s)" if ahead else None


def main() -> int:
    work, snapshot, events = (Path(a) for a in sys.argv[1:4])
    busy = guest_busy(events)
    if busy:
        print(f"worker-reset: {busy}: refused, nothing discarded", file=sys.stderr)
        return 1
    tasks = sorted(work.iterdir()) if work.is_dir() else []
    refused = [(d, why) for d in tasks if (why := blocker(d, snapshot))]
    for d, why in refused:
        print(f"worker-reset: work/{d.name}: {why}, and no snapshot holds it as it is: refused", file=sys.stderr)
    if refused:
        print("worker-reset: nothing discarded", file=sys.stderr)
        return 1
    for d in tasks:
        shutil.rmtree(d)
        print(f"worker-reset: discarded work/{d.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
