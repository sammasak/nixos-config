#!/usr/bin/env python3
"""Give a worker slot a fresh task scratch area without losing work (#1688, worker-reset@SLOT).

worker-reset WORK SNAPSHOT EVENTS
    discard every task dir under WORK (the slot's ~/work) and exit 0, but only when each is safe to drop:
    its repo is clean, has no stash, linked worktree, submodule, nested repo, hidden file or commit outside
    origin's remote-tracking refs, its origin fetches and pushes to a forge URL, not a local path, and it holds
    nothing beside repo but task.json and HANDOFF.md; or SNAPSHOT (the slot's worker-snapshot archive) holds every
    path of work/ID that git does not ignore, and none changed (ctime) after it was written. EVENTS is the guest's
    cgroup.events: the guest must be frozen or not running. Otherwise exit 1, naming each blocked dir, and discard
    nothing.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

BESIDE_REPO = {"repo", "task.json", "HANDOFF.md"}
FORGE = re.compile(r"(ssh|git|https?)://[^/]|(?!file:)[^/:]+:")


def git(repo: Path, *args: str) -> str | None:
    safe = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false"]
    p = subprocess.run(["git", "-C", str(repo), *safe, *args], capture_output=True, text=True, check=False)
    return p.stdout if p.returncode == 0 else None


def guest_busy(events: Path) -> str | None:
    try:
        fields = dict(line.split(" ", 1) for line in events.read_text().splitlines())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return f"{events} is unreadable"
    return None if fields.get("populated") == "0" or fields.get("frozen") == "1" else "the guest runs unfrozen"


def ignored(repo: Path) -> list[str] | None:
    out = git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    return None if out is None else [f"{repo}/{p}".rstrip("/") for p in out.split("\0") if p]


def snapshotted(d: Path, snapshot: Path) -> bool:
    try:
        taken = snapshot.stat().st_mtime
        with tarfile.open(snapshot, "r:zst") as t:
            held = {n.removeprefix("./").rstrip("/") for n in t.getnames()}
        skip = ignored(d / "repo")
        if f"work/{d.name}" not in held or skip is None:
            return False
        for root, dirs, files in os.walk(d, onerror=raise_error):
            for n in [*dirs, *files]:
                path = os.path.join(root, n)
                if any(path == i or path.startswith(i + "/") for i in skip):
                    continue
                if os.lstat(path).st_ctime > taken or f"work/{os.path.relpath(path, d.parent)}" not in held:
                    return False
        return os.lstat(d).st_ctime <= taken
    except (OSError, tarfile.TarError):
        return False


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
