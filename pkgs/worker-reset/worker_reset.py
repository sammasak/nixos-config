#!/usr/bin/env python3
"""Give a worker slot a fresh task scratch area without losing work (#1688, worker-reset@SLOT).

worker-reset WORK SNAPSHOT EVENTS LOCK: the rules are in docs/nspawn-workers.md, under worker-reset.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from collections.abc import Callable
from functools import cache
from pathlib import Path, PurePath
from typing import IO

BUILD_DIRS = ("target", ".devenv", ".direnv", "node_modules")
Entry = tuple[str, str]


def guest_busy(events: Path) -> str | None:
    try:
        fields = dict(line.split(" ", 1) for line in events.read_text().splitlines())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return f"{events} is unreadable"
    return None if fields.get("populated") == "0" or fields.get("frozen") == "1" else "the guest runs unfrozen"


def digest(f: IO[bytes] | None) -> str:
    h = hashlib.sha256()
    while f and (chunk := f.read(1 << 20)):
        h.update(chunk)
    return h.hexdigest()


def load(snapshot: Path) -> dict[str, Entry] | str:
    held: dict[str, Entry] = {}
    try:
        with tarfile.open(snapshot, "r|zst") as t:
            for m in t:
                held[m.name] = (("file", digest(t.extractfile(m))) if m.isreg() else held.get(m.linkname, ("", ""))
                                if m.islnk() else ("dir", "") if m.isdir() else ("link", m.linkname) if m.issym()
                                else ("other", ""))
    except FileNotFoundError:
        return "no snapshot"
    except Exception as e:
        return f"the snapshot is unreadable ({type(e).__name__})"
    return held


def entry(path: str) -> Entry:
    mode = os.lstat(path).st_mode
    if stat.S_ISREG(mode):
        with open(path, "rb") as f:
            return "file", digest(f)
    return ("dir", "") if stat.S_ISDIR(mode) else ("link", os.readlink(path)) if stat.S_ISLNK(mode) else ("other", "")


def raise_error(e: OSError) -> None:
    raise e


@cache
def git_dir(path: str) -> bool:
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        return False
    names = set(os.listdir(path))
    return (any(n.lower() == ".git" for n in names) or bool({"gitdir", "commondir"} & names)
            or "HEAD" in names and bool({"objects", "refs"} & names))


def lost(d: Path, missing: list[str]) -> str | None:
    if not missing:
        return None
    repo, gone = str(d / "repo"), set(missing)
    for p in missing:
        parts = PurePath(os.path.relpath(p, repo)).parts
        if parts[:1] == ("..",) or not set(BUILD_DIRS) & set(parts):
            return f"{os.path.relpath(p, d)} is not in the snapshot"
        if any(git_dir(os.path.join(repo, *parts[:i])) for i in range(1, len(parts) + 1)):
            return f"{os.path.relpath(p, d)} is not in the snapshot and lies in a git dir"
    tops = [os.path.relpath(p, repo) for p in missing if os.path.dirname(p) not in gone]
    git = subprocess.run(["git", "--literal-pathspecs", f"--git-dir={repo}/.git", f"--work-tree={repo}", "-C", repo,
                          "-c", "core.fsmonitor=false", "ls-files", "-z", "--", *tops], capture_output=True)
    if git.returncode:
        err = os.fsdecode(git.stderr).strip().splitlines() or [f"exit {git.returncode}"]
        return f"no readable git repo (git ls-files: {err[0]})"
    listed = os.fsdecode(git.stdout).split("\0")[0]
    return f"repo/{listed} is tracked and not in the snapshot" if listed else None


def gap(d: Path, held: dict[str, Entry]) -> str | None:
    missing = []
    try:
        for root, dirs, files in os.walk(d, onerror=raise_error):
            dirs.sort()
            for n in ([".", *dirs] if root == str(d) else dirs) + sorted(files):
                path = os.path.normpath(os.path.join(root, n))
                m = held.get(f"work/{os.path.relpath(path, d.parent)}")
                if m is None:
                    missing.append(path)
                elif m != entry(path):
                    return f"{os.path.relpath(path, d)} differs from the snapshot"
        return lost(d, missing)
    except OSError as e:
        return f"{os.path.relpath(e.filename, d) if e.filename else 'a path'} is unreadable ({e.strerror})"


def blocker(d: Path, held: dict[str, Entry] | str) -> str | None:
    if d.is_symlink() or not d.is_dir():
        return "not a task dir"
    return held if isinstance(held, str) else gap(d, held)


def writable(func: Callable[..., object], path: str, exc: BaseException) -> None:
    if func not in (os.unlink, os.rmdir):
        raise exc
    parent = os.path.dirname(path)
    os.chmod(parent, stat.S_IMODE(os.lstat(parent).st_mode) | stat.S_IWUSR)
    func(path)


def refuse(why: str) -> int:
    print(f"worker-reset: {why}: refused, nothing discarded", file=sys.stderr)
    return 1


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: worker-reset WORK SNAPSHOT EVENTS LOCK", file=sys.stderr)
        return 2
    work, snapshot, events, lock = (Path(a) for a in sys.argv[1:])
    try:
        fcntl.flock(os.open(lock, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        return refuse(f"{lock} is held by a snapshot or reset of this slot, or unreadable ({e.strerror})")
    if busy := guest_busy(events):
        return refuse(busy)
    try:
        tasks = sorted(work.iterdir()) if work.is_dir() else []
    except OSError as e:
        return refuse(f"{work} is unreadable ({e.strerror})")
    held = load(snapshot) if tasks else {}
    refused = [(d, why) for d in tasks if (why := blocker(d, held))]
    for d, why in refused:
        print(f"worker-reset: work/{d.name}: {why}: refused", file=sys.stderr)
    if refused:
        print("worker-reset: nothing discarded", file=sys.stderr)
        return 1
    failed = False
    for d in tasks:
        if busy := guest_busy(events):
            print(f"worker-reset: {busy} before work/{d.name} went: refused, nothing more discarded", file=sys.stderr)
            return 1
        try:
            shutil.rmtree(d, onexc=writable)
        except OSError as e:
            print(f"worker-reset: work/{d.name}: discard failed partway ({e.filename}: {e.strerror}): refused",
                  file=sys.stderr)
            failed = True
            continue
        print(f"worker-reset: discarded work/{d.name}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
