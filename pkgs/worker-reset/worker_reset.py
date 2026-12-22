#!/usr/bin/env python3
"""Give a worker slot a fresh task scratch area without losing work (#1688, worker-reset@SLOT).

worker-reset WORK SNAPSHOT EVENTS: the rules are in docs/nspawn-workers.md, under worker-reset.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path, PurePath

BESIDE_REPO = {"repo", "task.json", "HANDOFF.md"}
BUILD_DIRS = ("target", ".devenv", ".direnv", "node_modules", "result*")
FORGE = re.compile(r"(ssh|git|https?)://[^/]|(?!file:)[^/:]+:")
SAFE = ("core.fsmonitor=false", "core.untrackedCache=false", "core.trustctime=true", "core.checkStat=default")


class GitFailed(Exception):
    pass


def git(repo: Path, *args: str, stdin: bytes = b"", ok: tuple[int, ...] = (0,), why: str = "no readable git repo"
        ) -> str:
    safe = [a for kv in SAFE for a in ("-c", kv)]
    p = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *safe, *args], input=stdin, capture_output=True,
                       check=False)
    if p.returncode not in ok:
        err = os.fsdecode(p.stderr).strip().splitlines() or [f"exit {p.returncode}"]
        raise GitFailed(f"{why} (git {args[0]}: {err[0]})")
    return os.fsdecode(p.stdout)


def guest_busy(events: Path) -> str | None:
    try:
        fields = dict(line.split(" ", 1) for line in events.read_text().splitlines())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return f"{events} is unreadable"
    return None if fields.get("populated") == "0" or fields.get("frozen") == "1" else "the guest runs unfrozen"


def raise_error(e: OSError) -> None:
    raise e


def build_dir(rel: str) -> bool:
    return any(fnmatch.fnmatchcase(part, pat) for part in PurePath(rel).parts for pat in BUILD_DIRS)


def git_dirs(repo: Path) -> set[str]:
    found = {".git"}
    for root, dirs, files in os.walk(repo, onerror=raise_error):
        rel, names = os.path.relpath(root, repo), {*dirs, *files}
        if rel != "." and ".git" in names or rel != ".git" and "HEAD" in names and {"objects", "refs"} <= {*dirs}:
            found.add(rel)
    return found


def lost(repo: Path, missing: list[str]) -> str | None:
    if not missing:
        return None
    roots = git_dirs(repo)
    for p in missing:
        if PurePath(p).parts[:1] == ("..",) or any(PurePath(p).is_relative_to(r) for r in roots) or not build_dir(p):
            return f"{p} is not in the snapshot"
    asked = [f"./{p}" for p in missing]
    try:
        out = git(repo, "check-ignore", "-z", "--stdin", stdin=b"".join(os.fsencode(p) + b"\0" for p in asked),
                  ok=(0, 1))
    except GitFailed as e:
        return str(e)
    left = sorted(set(asked) - set(out.split("\0")))
    return f"{left[0][2:]} is not in the snapshot and git does not ignore it" if left else None


def snapshot_gap(d: Path, snapshot: Path) -> str | None:
    try:
        taken = snapshot.stat().st_mtime_ns
        with tarfile.open(snapshot, "r:zst") as t:
            held = {m.name: m for m in t.getmembers()}
    except FileNotFoundError:
        return "no snapshot"
    except Exception as e:
        return f"the snapshot is unreadable ({type(e).__name__})"
    missing = []
    try:
        for root, dirs, files in os.walk(d, onerror=raise_error):
            dirs.sort()
            for n in [".", *dirs, *sorted(files)]:
                path = os.path.normpath(os.path.join(root, n))
                st = os.lstat(path)
                m = held.get(f"work/{os.path.relpath(path, d.parent)}")
                if st.st_ctime_ns >= taken:
                    return f"{os.path.relpath(path, d)} changed after the snapshot"
                if m is None:
                    missing.append(os.path.relpath(path, d / "repo"))
                elif (m.isdir(), m.issym()) != (stat.S_ISDIR(st.st_mode), stat.S_ISLNK(st.st_mode)) or (
                        m.isfile() and m.size != st.st_size):
                    return f"{os.path.relpath(path, d)} differs from the snapshot"
        return lost(d / "repo", missing)
    except OSError:
        return "a path in the task dir is unreadable"


def done(task: Path) -> bool:
    try:
        state = json.loads(task.read_bytes())
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(state, dict) and state.get("state") == "done"


def unpushed(repo: Path) -> str | None:
    if git(repo, "status", "--porcelain", "--untracked-files=all"):
        return "uncommitted changes"
    if git(repo, "stash", "list"):
        return "a stash"
    urls = [git(repo, "remote", "get-url", *p, "--all", "origin", why="no origin remote") for p in ([], ["--push"])]
    if not all(FORGE.match(u) for u in "".join(urls).split()):
        return "origin is a local path, not a forge"
    if git(repo, "worktree", "list", "--porcelain").count("worktree ") > 1:
        return "a linked worktree"
    if git(repo, "submodule", "status", "--recursive"):
        return "a submodule"
    if any(line[:1].islower() or line[:1] == "S" for line in git(repo, "ls-files", "-v").splitlines()):
        return "files hidden from git status (assume-unchanged or skip-worktree)"
    listed = git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory").split("\0")
    if kept := [p for p in listed if p and not build_dir(p)]:
        return f"ignored files outside the build dirs: {', '.join(kept)}"
    ahead = git(repo, "rev-list", "--all", "--not", "--remotes=origin")
    return f"{len(ahead.split())} unpushed commit(s)" if ahead else None


def unclean(d: Path) -> str | None:
    try:
        extra = sorted(p.name for p in d.iterdir() if p.name not in BESIDE_REPO)
    except OSError:
        return "unreadable task dir"
    if extra:
        return f"{', '.join(extra)} beside repo"
    if not done(d / "task.json"):
        return "task not done"
    try:
        why = unpushed(d / "repo")
    except GitFailed as e:
        return str(e)
    if why:
        return why
    try:
        return "a nested git repo" if git_dirs(d / "repo") - {".git"} else None
    except OSError:
        return "an unreadable dir in repo"


def blocker(d: Path, snapshot: Path) -> str | None:
    if d.is_symlink() or not d.is_dir():
        return "not a task dir"
    gap = snapshot_gap(d, snapshot)
    if gap is None:
        return None
    why = unclean(d)
    return None if why is None else f"{why}, and no snapshot holds it: {gap}"


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: worker-reset WORK SNAPSHOT EVENTS", file=sys.stderr)
        return 2
    work, snapshot, events = (Path(a) for a in sys.argv[1:])
    busy = guest_busy(events)
    if busy:
        print(f"worker-reset: {busy}: refused, nothing discarded", file=sys.stderr)
        return 1
    tasks = sorted(work.iterdir()) if work.is_dir() else []
    refused = [(d, why) for d in tasks if (why := blocker(d, snapshot))]
    for d, why in refused:
        print(f"worker-reset: work/{d.name}: {why}: refused", file=sys.stderr)
    if refused:
        print("worker-reset: nothing discarded", file=sys.stderr)
        return 1
    for d in tasks:
        if busy := guest_busy(events):
            print(f"worker-reset: {busy} before work/{d.name} went: refused, nothing more discarded", file=sys.stderr)
            return 1
        shutil.rmtree(d)
        print(f"worker-reset: discarded work/{d.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
