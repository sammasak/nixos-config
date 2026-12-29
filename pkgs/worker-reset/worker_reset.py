#!/usr/bin/env python3
"""Give a worker slot a fresh task scratch area without losing work (#1688, worker-reset@SLOT).

worker-reset WORK SNAPSHOT EVENTS LOCK: the rules are in docs/nspawn-workers.md, under worker-reset.
worker-reset --frozen EVENTS TASK PART SNAPSHOT COMMAND...: the snapshot's tar runs only on a frozen or stopped guest,
with TASK's repo/.git/HEAD in place and SNAPSHOT holding TASK or a task still in work/ and no task a reset discarded;
PART, synced, then replaces SNAPSHOT only after COMMAND succeeds with the guest still frozen or stopped, and the rename
is synced too; a refusal other than a running guest exits 3. Before its first discard the reset appends SNAPSHOT's
sha256, on its own line, to SNAPSHOT's sibling <slot>.discarded, which must exist, and syncs it; the gate refuses
to replace an archive while that file is missing, unreadable, holds a token that is no sha256 or lists the archive's.
The reset refuses a SNAPSHOT a rename replaced.
worker-reset --keep SNAPSHOT KEPT LOCK: under LOCK, renames SNAPSHOT to KEPT/<slot>-<sha256>.tar.zst only when
<slot>.discarded lists its sha256 and holds no other token, and refuses, changing nothing, in any other state, a
symlinked SNAPSHOT or KEPT included.
"""

from __future__ import annotations

import errno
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
Entry = tuple[str, str, int, tuple[tuple[str, bytes], ...]]
ALTERNATES = ("objects", "info", "alternates")
HEX = set("0123456789abcdef")
MARKER = ("repo", ".git", "HEAD")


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
                xattrs = tuple(sorted((k[13:], v.encode("utf-8", "surrogateescape")) for k, v in m.pax_headers.items()
                                      if k.startswith("SCHILY.xattr.user.")))
                kind = (("file", digest(t.extractfile(m))) if m.isreg() else ("dir", "") if m.isdir()
                        else ("link", m.linkname) if m.issym() else ("other", ""))
                held[m.name] = held.get(m.linkname, ("", "", 0, ())) if m.islnk() else (*kind, m.mode & 0o7777, xattrs)
    except FileNotFoundError:
        return "no snapshot"
    except Exception as e:
        return f"the snapshot is unreadable ({type(e).__name__})"
    return held


def user_xattrs(path: str) -> tuple[tuple[str, bytes], ...]:
    try:
        return tuple(sorted((n, os.getxattr(path, n, follow_symlinks=False))
                            for n in os.listxattr(path, follow_symlinks=False) if n.startswith("user.")))
    except OSError as e:
        if e.errno == errno.ENOTSUP:
            return ()
        raise


def entry(path: str) -> Entry:
    mode = os.lstat(path).st_mode
    xattrs = user_xattrs(path)
    if stat.S_ISREG(mode):
        with open(path, "rb") as f:
            return "file", digest(f), stat.S_IMODE(mode), xattrs
    link = os.readlink(path) if stat.S_ISLNK(mode) else ""
    return "dir" if stat.S_ISDIR(mode) else "link" if link else "other", link, stat.S_IMODE(mode), xattrs


def leak(link: str, d: Path, held: dict[str, Entry]) -> str | None:
    r = PurePath(os.path.realpath(link))
    if os.readlink(link).startswith("/proc"):
        return "leads through /proc"
    if not (r.is_relative_to(d.parent.parent) or r.is_relative_to("/nix/store")):
        return f"leads to {r}, outside the home and the store"
    if r.is_relative_to(d) and os.path.lexists(r) and f"work/{r.relative_to(d.parent)}" not in held:
        return f"leads to {r.relative_to(d)}, not in the snapshot"
    return None


def stored(p: str) -> bool:
    n = os.path.basename(p)
    if n.endswith((".pack", ".idx", ".rev")) and stat.S_ISREG(os.lstat(p).st_mode):
        with open(p, "rb") as f:
            return f.read(4) in (b"PACK", b"\xfftOc", b"RIDX")
    return (len(n) == 2 and HEX >= set(n) and stat.S_ISDIR(os.lstat(p).st_mode)
            and any(len(e) in (38, 62) and HEX >= set(e) for e in os.listdir(p)))


def raise_error(e: OSError) -> None:
    raise e


@cache
def git_dir(path: str) -> bool:
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        return False
    names = set(os.listdir(path))
    return (any(n.lower() == ".git" for n in names) or bool({"gitdir", "commondir", "packed-refs"} & names)
            or "HEAD" in names and bool({"objects", "refs"} & names)
            or "refs" in names and os.path.lexists(os.path.join(path, "refs", "heads")))


def lost(d: Path, missing: list[str]) -> str | None:
    gone, tops = set(missing), dict[str, list[str]]()
    for p in missing:
        root = (str(top) if (top := d.joinpath(*PurePath(os.path.relpath(p, d)).parts[:1])) not in (d, Path(p))
                and (top.name == "repo" or stat.S_ISDIR(os.lstat(top).st_mode) and os.path.lexists(top / ".git"))
                else "")
        chain = [str(c) for c in (PurePath(p), *PurePath(p).parents) if root and c.is_relative_to(root) and c != top]
        if not any(os.path.basename(c) in BUILD_DIRS and stat.S_ISDIR(os.lstat(c).st_mode) for c in chain):
            return f"{os.path.relpath(p, d)} is not in the snapshot"
        if any(git_dir(c) for c in chain):
            return f"{os.path.relpath(p, d)} is not in the snapshot and lies in a git dir"
        if stored(p):
            return f"{os.path.relpath(p, d)} is not in the snapshot and holds git objects"
        tops.setdefault(root, []).extend([os.path.relpath(p, root)] * (os.path.dirname(p) not in gone))
    for root, paths in sorted(tops.items()):
        try:
            git = subprocess.run(["git", "--literal-pathspecs", f"--git-dir={root}/.git", f"--work-tree={root}", "-C",
                                  root, "-c", "core.fsmonitor=false", "ls-files", "-z", "--cached", "--others",
                                  "--exclude-standard", "--", *paths], capture_output=True)
        except OSError as e:
            return f"git ls-files could not run ({e.strerror})"
        if git.returncode:
            err = os.fsdecode(git.stderr).strip().splitlines() or [f"exit {git.returncode}"]
            return f"no readable git repo in {os.path.relpath(root, d)} (git ls-files: {err[0]})"
        if listed := os.fsdecode(git.stdout).split("\0")[0]:
            return f"{os.path.relpath(root, d)}/{listed} is tracked or not ignored, and not in the snapshot"
    return None


def gap(d: Path, held: dict[str, Entry]) -> str | None:
    missing = []
    try:
        for root, dirs, files in os.walk(d, onerror=raise_error):
            dirs.sort()
            st = os.lstat(root)
            if st.st_uid != os.geteuid() and not (os.access(root, os.W_OK | os.X_OK) and not st.st_mode & stat.S_ISVTX):
                return f"{os.path.relpath(root, d)} belongs to uid {st.st_uid} and the reset cannot empty it"
            for n in ([".", *dirs] if root == str(d) else dirs) + sorted(files):
                path = os.path.normpath(os.path.join(root, n))
                if PurePath(path).parts[-3:] == ALTERNATES:
                    return f"{os.path.relpath(path, d)} lends git objects from elsewhere"
                m = held.get(f"work/{os.path.relpath(path, d.parent)}")
                if m is None:
                    missing.append(path)
                elif m != entry(path):
                    return f"{os.path.relpath(path, d)} differs from the snapshot"
                elif m[0] == "link" and (why := leak(path, d, held)):
                    return f"{os.path.relpath(path, d)} {why}"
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


def marker(task: Path) -> Path | None:
    chain = [task.joinpath(*MARKER[:i]) for i in range(len(MARKER) + 1)]
    try:
        modes = [os.lstat(p).st_mode for p in chain]
    except (FileNotFoundError, NotADirectoryError):
        return None
    return chain[-1] if all(map(stat.S_ISDIR, modes[:-1])) and stat.S_ISREG(modes[-1]) else None


def present(task: Path) -> bool:
    try:
        return marker(task) is not None
    except OSError:
        return False


def unmark(task: Path) -> None:
    if head := marker(task):
        try:
            head.unlink()
        except PermissionError as e:
            writable(os.unlink, str(head), e)


def refuse(why: str, code: int = 3) -> int:
    print(f"worker-reset: {why}: refused, nothing discarded", file=sys.stderr)
    return code


def tombstone(snapshot: Path) -> Path:
    return snapshot.with_name(snapshot.name.removesuffix(".tar.zst") + ".discarded")


def bury(snapshot: Path) -> str | None:
    tomb = tombstone(snapshot)
    try:
        with open(snapshot, "rb") as f:
            if os.fstat(f.fileno()).st_nlink == 0:
                return f"{snapshot} was replaced while this reset checked it: start the reset again"
            line = f"\n{digest(f)}\n".encode()
        with os.fdopen(os.open(tomb, os.O_WRONLY | os.O_APPEND), "ab") as t:
            t.write(line)
            t.flush()
            os.fsync(t.fileno())
    except OSError as e:
        return f"{e.filename or tomb} could not record the discard ({e.strerror})"
    return None


def replaces(task: Path, snapshot: Path) -> str | None:
    try:
        with tarfile.open(snapshot, "r|zst") as t:
            prior = next((p[1] for m in t if len(p := PurePath(m.name).parts) > 1 and p[0] == "work"), task.name)
    except FileNotFoundError:
        return None
    except Exception as e:
        return f"{snapshot} is unreadable ({type(e).__name__}): move or remove it first"
    tomb = tombstone(snapshot)
    try:
        records = tomb.read_bytes().split()
        with open(snapshot, "rb") as f:
            buried = bool(records) and digest(f).encode() in records
    except OSError as e:
        return f"{e.filename or tomb} is unreadable ({e.strerror}): systemd-tmpfiles --create restores it"
    if any(len(r) != 64 or not HEX >= set(r.decode("latin-1")) for r in records):
        return f"{tomb} holds a record that is no sha256: repair it by hand"
    if buried:
        return f"{snapshot} holds a task a reset discarded ({tomb} lists it): move it off the slot first"
    if present(task.parent / prior):
        return None
    return f"{snapshot} holds work/{prior}, which is no longer in work/: move or remove it first"


def fsync(path: Path, flags: int = os.O_RDONLY) -> None:
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def frozen(events: Path, task: Path, part: Path, snapshot: Path, command: list[str]) -> int:
    if why := guest_busy(events):
        print(f"worker-reset: {why}: {command[0]} does not run", file=sys.stderr)
        return 1
    if why := (None if present(task) else f"{task.joinpath(*MARKER)} is gone") or replaces(task, snapshot):
        print(f"worker-reset: {why}: {command[0]} does not run", file=sys.stderr)
        return 3
    if code := subprocess.run(command, check=False).returncode:
        print(f"worker-reset: {command[0]} failed ({code}): {snapshot} is kept", file=sys.stderr)
        return 1
    if why := guest_busy(events):
        part.unlink(missing_ok=True)
        print(f"worker-reset: {why} once {command[0]} ended: {part} dropped, {snapshot} is kept", file=sys.stderr)
        return 1
    try:
        fsync(part)
        os.replace(part, snapshot)
        fsync(snapshot.parent, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as e:
        print(f"worker-reset: {part} did not become {snapshot} ({e.strerror})", file=sys.stderr)
        return 1
    return 0


def keep(snapshot: Path, kept: Path, lock: Path) -> int:
    def no(why: str) -> int:
        print(f"worker-reset: {why}: refused, nothing moved", file=sys.stderr)
        return 1
    try:
        fcntl.flock(os.open(lock, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        return no(f"{lock} is held by a snapshot or reset of this slot, or unreadable ({e.strerror})")
    tomb = tombstone(snapshot)
    try:
        records = tomb.read_bytes().split()
        with open(os.open(snapshot, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
            sha = digest(f)
    except OSError as e:
        return no(f"{e.filename or tomb} is unreadable or a symlink ({e.strerror})")
    if any(len(r) != 64 or not HEX >= set(r.decode("latin-1")) for r in records):
        return no(f"{tomb} holds a record that is no sha256: repair it by hand")
    if sha.encode() not in records:
        return no(f"{tomb} does not list {snapshot} ({sha}), so no reset discarded its task")
    try:
        into = os.open(kept, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        return no(f"{kept} is no directory, a symlink or unreadable ({e.strerror})")
    name = f"{snapshot.name.removesuffix('.tar.zst')}-{sha}.tar.zst"
    if name in os.listdir(into):
        return no(f"{kept / name} is already there")
    try:
        os.rename(snapshot, name, dst_dir_fd=into)
        os.fsync(into)
        fsync(snapshot.parent, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as e:
        return no(f"{snapshot} did not become {kept / name} ({e.strerror})")
    print(f"worker-reset: kept {snapshot} as {kept / name}")
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--keep"] and len(sys.argv) == 5:
        return keep(*(Path(a) for a in sys.argv[2:]))
    if sys.argv[1:2] == ["--frozen"] and len(sys.argv) > 6:
        events, task, part, snapshot = (Path(a) for a in sys.argv[2:6])
        return frozen(events, task, part, snapshot, sys.argv[6:])
    if len(sys.argv) != 5:
        print("usage: worker-reset WORK SNAPSHOT EVENTS LOCK | --frozen EVENTS TASK PART SNAPSHOT COMMAND... | "
              "--keep SNAPSHOT KEPT LOCK", file=sys.stderr)
        return 2
    work, snapshot, events, lock = (Path(a) for a in sys.argv[1:])
    try:
        fcntl.flock(os.open(lock, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        return refuse(f"{lock} is held by a snapshot or reset of this slot, or unreadable ({e.strerror})")
    try:
        if os.stat(snapshot).st_nlink == 0:
            return refuse(f"{snapshot} was replaced before this reset took the lock: start the reset again")
    except OSError:
        pass
    if busy := guest_busy(events):
        return refuse(busy, 1)
    if work.is_symlink():
        return refuse(f"{work} is a symlink")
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
        return 3
    failed = buried = False
    for d in tasks:
        if busy := guest_busy(events):
            print(f"worker-reset: {busy} before work/{d.name} went: refused, nothing more discarded", file=sys.stderr)
            return 1
        if not buried and (why := bury(snapshot)):
            return refuse(why)
        buried = True
        try:
            unmark(d)
            shutil.rmtree(d, onexc=writable)
        except OSError as e:
            print(f"worker-reset: work/{d.name}: discard failed partway ({e.filename}: {e.strerror}): refused, the "
                  "snapshot is its only full copy", file=sys.stderr)
            failed = True
            continue
        print(f"worker-reset: discarded work/{d.name}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
