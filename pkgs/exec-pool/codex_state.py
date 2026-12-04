#!/usr/bin/env python3
"""Export or restore a bounded Codex 0.162.1 session state at a fixed guest path.

This is the runtime helper intended for the execution pool; native admission remains gated.
Export is an offline snapshot operation. The caller must stop Codex and every
other writer before copying and keep them stopped for the copy. The required
writers-stopped input is the caller's declaration; it does not prove quiescence
or that a WAL suffix was not already lost. Pool admission remains gated until
the runner establishes this offline boundary and native state completeness.
The bundle contains conversation state and must be protected like a transcript.
"""

import argparse
import compression.zstd
import contextlib
import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import struct
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path, PurePosixPath

MAX_BYTES = 32 << 20
MAX_FILES = 4096
MAX_ENTRIES = MAX_FILES * 5 + 2
CODEX_VERSION = "0.162.1"
DB_NAMES = (
    "state_5.sqlite", "thread_history_1.sqlite", "goals_1.sqlite",
    "queue_1.sqlite", "memories_1.sqlite", "memories_v2_1.sqlite",
)
REQUIRED_DBS = frozenset(("state_5.sqlite", "thread_history_1.sqlite"))
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ROLLOUT = re.compile(
    rf"rollout-[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}T[0-9]{{2}}-[0-9]{{2}}-[0-9]{{2}}-"
    rf"(?P<thread>{UUID})(?:_(?P<rollout>{UUID}))?\.jsonl(?:\.zst)?\Z"
)
FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW


class StateError(Exception):
    pass


def bounded_database(path, *, uri=False):
    """Bound work and individual SQL values even when a small file has hostile schema expressions."""
    db = sqlite3.connect(path, uri=uri)
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES)
    db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_BYTES)
    remaining = 4 << 20

    def progress():
        nonlocal remaining
        remaining -= 1000
        return remaining <= 0

    db.set_progress_handler(progress, 1000)
    return db


def canonical_id(value):
    try:
        parsed = str(uuid.UUID(value))
    except (ValueError, AttributeError) as error:
        raise StateError("invalid native thread id") from error
    if value != parsed:
        raise StateError("native thread id must be canonical")
    return parsed


def checked_path(path):
    if not isinstance(path, str) or len(path.encode()) > 512:
        return False
    parts = path.split("/")
    if len(parts) == 1:
        return parts[0] in DB_NAMES
    if len(parts) == 2 and parts[0] == "archived_sessions":
        return bool(ROLLOUT.fullmatch(parts[1]))
    if len(parts) != 5 or parts[0] != "sessions":
        return False
    return (all(re.fullmatch(r"[0-9]{4}" if i == 1 else r"[0-9]{2}", parts[i])
                for i in range(1, 4)) and bool(ROLLOUT.fullmatch(parts[4])))


def open_directory(path):
    """Open every component without following symlinks."""
    if not os.path.isabs(path) or os.path.normpath(path) != path:
        raise StateError("Codex home must be a normalized absolute path")
    fd = os.open("/", FLAGS | os.O_DIRECTORY)
    try:
        for part in PurePosixPath(path).parts[1:]:
            child = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except OSError as error:
        os.close(fd)
        raise StateError(f"unsafe directory {path}: {error}") from error


def read_file(parent_fd, name, remaining):
    try:
        fd = os.open(name, FLAGS | os.O_NONBLOCK, dir_fd=parent_fd)
        with os.fdopen(fd, "rb") as source:
            mode = os.fstat(source.fileno())
            if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1:
                raise StateError(f"unsafe file: {name}")
            if mode.st_size > remaining:
                raise StateError("state exceeds byte limit")
            data = source.read(remaining + 1)
            if len(data) > remaining or len(data) != mode.st_size:
                raise StateError(f"file changed or exceeds limit: {name}")
            return data
    except OSError as error:
        raise StateError(f"cannot safely read {name}: {error}") from error


def walk_rollouts(root_fd, root, files, budget):
    try:
        directory = os.open(root, FLAGS | os.O_DIRECTORY, dir_fd=root_fd)
    except FileNotFoundError:
        return
    except OSError as error:
        raise StateError(f"unsafe directory {root}: {error}") from error

    def visit(fd, parts):
        try:
            entries = os.scandir(fd)
        except OSError as error:
            raise StateError(f"cannot read directory: {error}") from error
        with entries:
            for entry in entries:
                budget[1] -= 1
                if budget[1] < 0:
                    raise StateError("too many state directory entries")
                name = entry.name
                if len(files) >= MAX_FILES:
                    raise StateError("too many state files")
                path = "/".join((*parts, name))
                if root == "sessions" and len(parts) < 4:
                    index = len(parts)
                    if not re.fullmatch(r"[0-9]{4}" if index == 1 else r"[0-9]{2}", name):
                        raise StateError(f"unexpected rollout directory: {path}")
                    try:
                        child = os.open(name, FLAGS | os.O_DIRECTORY, dir_fd=fd)
                    except OSError as error:
                        raise StateError(f"unsafe rollout directory: {path}: {error}") from error
                    try:
                        visit(child, (*parts, name))
                    finally:
                        os.close(child)
                else:
                    if not checked_path(path):
                        raise StateError(f"unexpected rollout file: {path}")
                    data = read_file(fd, name, budget[0])
                    budget[0] -= len(data)
                    files[path] = data

    try:
        visit(directory, (root,))
    finally:
        os.close(directory)


def validate_wal(wal, db):
    """Reject damaged WALs before SQLite can silently recover an older prefix.

    https://www.sqlite.org/fileformat2.html#wal_file_format
    Recycled or incomplete tails are conservatively retained for review.
    """
    if not wal:
        return
    if len(wal) < 32:
        raise StateError("truncated SQLite WAL header")
    magic, version, page_size, _, salt1, salt2, check1, check2 = struct.unpack_from(">8I", wal)
    if (magic not in (0x377f0682, 0x377f0683) or version != 3007000
            or not 512 <= page_size <= 65536 or page_size & (page_size - 1)):
        raise StateError("unsupported SQLite WAL header")
    db_page_size = int.from_bytes(db[16:18], "big")
    if db_page_size == 1:
        db_page_size = 65536
    if page_size != db_page_size or (len(wal) - 32) % (24 + page_size):
        raise StateError("incomplete SQLite WAL frame")
    order = "<2I" if magic == 0x377f0682 else ">2I"

    def checksum(data, initial):
        a, b = initial
        for x, y in struct.iter_unpack(order, data):
            a = (a + x + b) & 0xffffffff
            b = (b + y + a) & 0xffffffff
        return a, b

    current = checksum(memoryview(wal)[:24], (0, 0))
    if current != (check1, check2):
        raise StateError("invalid SQLite WAL header checksum")
    for offset in range(32, len(wal), 24 + page_size):
        page, _, frame_salt1, frame_salt2, check1, check2 = struct.unpack_from(">6I", wal, offset)
        if not 0 < page < 0xffffffff or (frame_salt1, frame_salt2) != (salt1, salt2):
            raise StateError("invalid or recycled SQLite WAL frame")
        current = checksum(memoryview(wal)[offset:offset + 8], current)
        current = checksum(memoryview(wal)[offset + 24:offset + 24 + page_size], current)
        if current != (check1, check2):
            raise StateError("invalid SQLite WAL frame checksum")


def snapshot_db(root_fd, name, budget):
    """Back up a private bounded copy of the cleanly stopped database and sidecars."""
    try:
        db = read_file(root_fd, name, budget[0])
    except StateError as error:
        if isinstance(error.__cause__, FileNotFoundError) and name not in REQUIRED_DBS:
            for suffix in ("-wal", "-shm", "-journal"):
                try:
                    os.stat(name + suffix, dir_fd=root_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError as cause:
                    raise StateError(f"cannot check orphaned sidecar {name}: {cause}") from cause
                raise StateError(f"orphaned database sidecar: {name}{suffix}")
            return None
        raise
    budget[0] -= len(db)
    try:
        os.stat(name + "-journal", dir_fd=root_fd, follow_symlinks=False)
    except FileNotFoundError:
        pass
    except OSError as error:
        raise StateError(f"cannot check rollback journal {name}: {error}") from error
    else:
        raise StateError(f"rollback journal requires recovery: {name}")
    try:
        wal = read_file(root_fd, name + "-wal", budget[0])
    except StateError as error:
        if not isinstance(error.__cause__, FileNotFoundError):
            raise
        wal = None
    if wal is not None:
        budget[0] -= len(wal)
    try:
        shm = read_file(root_fd, name + "-shm", budget[0])
    except StateError as error:
        if not isinstance(error.__cause__, FileNotFoundError):
            raise
        shm = None
    if shm is not None:
        budget[0] -= len(shm)
    if (wal is None) != (shm is None):
        raise StateError(f"incomplete SQLite WAL sidecar pair: {name}")
    if wal is not None:
        validate_wal(wal, db)
    try:
        with tempfile.TemporaryDirectory(prefix="codex-state-") as directory:
            path = Path(directory) / name
            path.write_bytes(db)
            if wal is not None:
                (Path(directory) / (name + "-wal")).write_bytes(wal)
            with contextlib.closing(bounded_database(f"file:{path}?mode=rw", uri=True)) as source:
                if source.execute("PRAGMA quick_check").fetchmany(2) != [("ok",)]:
                    raise StateError(f"corrupt database: {name}")
                pages = source.execute("PRAGMA page_count").fetchone()[0]
                page_size = source.execute("PRAGMA page_size").fetchone()[0]
                if pages * page_size > MAX_BYTES:
                    raise StateError(f"database exceeds byte limit: {name}")
                copy = Path(directory) / "snapshot.sqlite"
                with contextlib.closing(bounded_database(copy)) as target:
                    source.backup(target)
                    target.execute("PRAGMA journal_mode=DELETE")
                result = copy.read_bytes()
    except (sqlite3.Error, OSError) as error:
        raise StateError(f"cannot snapshot database {name}: {error}") from error
    if len(result) > MAX_BYTES:
        raise StateError("database exceeds byte limit")
    return result


def inspect_rollouts(files):
    """Check each rollout and the history-base references Codex can follow."""
    rollouts = {}
    remaining = MAX_BYTES
    for name, raw in files.items():
        if "/" not in name:
            continue
        match = ROLLOUT.fullmatch(name.rsplit("/", 1)[-1])
        if match is None:
            raise StateError("invalid rollout filename")
        rollout_id = match.group("rollout") or match.group("thread")
        if rollout_id in rollouts:
            raise StateError("duplicate rollout identity")
        try:
            if name.endswith(".zst"):
                with compression.zstd.ZstdFile(io.BytesIO(raw)) as reader:
                    data = reader.read(remaining + 1)
            else:
                data = raw
            remaining -= len(data)
            if remaining < 0 or not data.endswith(b"\n"):
                raise StateError("rollout is oversized or incomplete")
            lines = iter(io.BytesIO(data))
            meta = json.loads(next(lines))
            payload = meta["payload"]
            if meta["type"] != "session_meta" or payload["id"] != match.group("thread"):
                raise StateError("rollout identity does not match its filename")
            for line in lines:
                json.loads(line)
            base = payload.get("history_base")
            if base is not None:
                if not isinstance(base, dict) or set(base) != {
                    "thread_id", "end_ordinal_exclusive", "end_byte_offset"
                }:
                    raise StateError("invalid history base position")
                base_id = canonical_id(base["thread_id"])
                ordinal = base["end_ordinal_exclusive"]
                offset = base["end_byte_offset"]
                if (type(ordinal) is not int or not 0 < ordinal < (1 << 64)
                        or type(offset) is not int or not 0 < offset < (1 << 64)):
                    raise StateError("invalid history base bounds")
                base = (base_id, ordinal, offset)
            rollouts[rollout_id] = (name, match.group("thread"), base, data)
        except (ValueError, TypeError, KeyError, IndexError, StopIteration, OSError, EOFError,
                compression.zstd.ZstdError) as error:
            raise StateError(f"invalid rollout {name}: {error}") from error
    for _, _, base, _ in rollouts.values():
        if base is not None:
            base_id, _, offset = base
            if base_id not in rollouts:
                raise StateError("a rollout's history base is missing")
            base_data = rollouts[base_id][3]
            if offset > len(base_data) or not base_data[:offset].endswith(b"\n"):
                raise StateError("history base cutoff is outside a record boundary")
    for start in rollouts:
        seen = set()
        current = start
        while rollouts[current][2] is not None:
            base_id = rollouts[current][2][0]
            if base_id in seen or base_id == start:
                raise StateError("history base cycle detected")
            seen.add(current)
            current = base_id
    return rollouts


def identify(home, expected_thread_id=None):
    """Identify one top-level CLI session from bounded rollout metadata only."""
    expected = canonical_id(expected_thread_id) if expected_thread_id is not None else None
    home = os.fspath(home)
    root = open_directory(home)
    files = {}
    budget = [MAX_BYTES, MAX_ENTRIES]
    try:
        for name in ("sessions", "archived_sessions"):
            walk_rollouts(root, name, files, budget)
    finally:
        os.close(root)

    roots = []
    expanded = 0
    for name, raw in files.items():
        try:
            if name.endswith(".zst"):
                with compression.zstd.ZstdFile(io.BytesIO(raw)) as reader:
                    data = reader.read(MAX_BYTES - expanded + 1)
            else:
                data = raw
            expanded += len(data)
            if expanded > MAX_BYTES:
                raise StateError("decompressed rollout metadata exceeds byte limit")
            first, separator, _ = data.partition(b"\n")
            if not separator:
                raise StateError(f"rollout has no stable session metadata record: {name}")
            meta = json.loads(first)
            payload = meta["payload"]
            filename = ROLLOUT.fullmatch(name.rsplit("/", 1)[-1])
            if filename is None or meta["type"] != "session_meta":
                raise StateError(f"invalid session metadata: {name}")
            native_id = canonical_id(payload["id"])
            if native_id != filename.group("thread"):
                raise StateError(f"session metadata identity does not match filename: {name}")
            source = payload.get("source")
            if source == "cli":
                session_id = canonical_id(payload.get("session_id"))
                if native_id != session_id:
                    raise StateError(f"top-level session id mismatch: {name}")
                roots.append(native_id)
        except StateError:
            raise
        except (ValueError, TypeError, KeyError, IndexError, OSError, EOFError,
                compression.zstd.ZstdError) as error:
            raise StateError(f"invalid session metadata {name}: {error}") from error

    root_ids = set(roots)
    if expected is not None:
        if expected not in root_ids:
            raise StateError("expected native session is missing or ambiguous")
        return expected
    if len(root_ids) != 1:
        raise StateError("native session is missing or ambiguous")
    return next(iter(root_ids))


def read_state(home, expected_thread_id=None):
    """Read one top-level transcript and its subagent transcripts from bounded rollouts."""
    expected = canonical_id(expected_thread_id) if expected_thread_id is not None else None
    home = os.fspath(home)
    root = open_directory(home)
    files = {}
    budget = [MAX_BYTES, MAX_ENTRIES]
    try:
        for name in ("sessions", "archived_sessions"):
            walk_rollouts(root, name, files, budget)
    finally:
        os.close(root)

    roots = []
    children = []
    decoded = 0
    for name, raw in files.items():
        try:
            if name.endswith(".zst"):
                with compression.zstd.ZstdFile(io.BytesIO(raw)) as reader:
                    data = reader.read(MAX_BYTES - decoded + 1)
            else:
                data = raw
            decoded += len(data)
            if decoded > MAX_BYTES:
                raise StateError("decompressed rollout exceeds byte limit")
            first, separator, _ = data.partition(b"\n")
            if not separator:
                raise StateError(f"rollout has no complete session metadata record: {name}")
            meta = json.loads(first)
            payload = meta["payload"]
            filename = ROLLOUT.fullmatch(name.rsplit("/", 1)[-1])
            if filename is None or meta["type"] != "session_meta":
                raise StateError(f"invalid session metadata: {name}")
            native_id = canonical_id(payload["id"])
            if native_id != filename.group("thread"):
                raise StateError(f"session metadata identity does not match filename: {name}")
            source = payload.get("source")
            if source == "cli":
                session_id = canonical_id(payload.get("session_id"))
                if session_id != native_id:
                    raise StateError(f"top-level session id mismatch: {name}")
                roots.append((native_id, data, name))
            elif isinstance(source, dict):
                if set(source) != {"subagent"}:
                    raise StateError(f"unsupported non-root session source: {name}")
                child_source = source["subagent"]
                parent_id = None
                if isinstance(child_source, dict) and "thread_spawn" in child_source:
                    spawn = child_source["thread_spawn"]
                    if not isinstance(spawn, dict):
                        raise StateError(f"invalid subagent source: {name}")
                    if "parent_thread_id" not in spawn:
                        raise StateError(f"subagent parent is missing: {name}")
                    parent_id = canonical_id(spawn.get("parent_thread_id"))
                children.append((native_id, parent_id, data, name))
            else:
                raise StateError(f"unsupported session source: {name}")
        except StateError:
            raise
        except (ValueError, TypeError, KeyError, IndexError, UnicodeDecodeError, OSError,
                EOFError, compression.zstd.ZstdError) as error:
            raise StateError(f"invalid rollout {name}: {error}") from error

    root_ids = {native_id for native_id, _, _ in roots}
    if expected is not None and expected not in root_ids:
        raise StateError("expected native session is missing")
    if len(root_ids) != 1 or (expected is not None and root_ids != {expected}):
        raise StateError("native session is missing or ambiguous")
    native_id = next(iter(root_ids))
    root_candidates = [item for item in roots if item[0] == native_id]
    if len(root_candidates) != 1:
        raise StateError("native rollout is missing or ambiguous")
    _, root_data, _ = root_candidates[0]

    def complete_transcript(data, name):
        complete_end = len(data) if data.endswith(b"\n") else data.rfind(b"\n") + 1
        transcript_bytes = data[:complete_end]
        try:
            for line in transcript_bytes.splitlines():
                json.loads(line)
            return transcript_bytes.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise StateError(f"invalid complete rollout record in {name}: {error}") from error

    if any(child_id == native_id for child_id, _, _, _ in children):
        raise StateError("subagent identity matches top-level session")
    if len({item[0] for item in children}) != len(children):
        raise StateError("subagent rollout is missing or ambiguous")
    children_by_id = {child_id: (parent_id, data, name)
                      for child_id, parent_id, data, name in children}
    for child_id, (parent_id, _, name) in children_by_id.items():
        if parent_id is None:
            raise StateError(f"subagent parent is missing: {name}")
        seen = set()
        current = child_id
        while current != native_id:
            if current in seen:
                raise StateError(f"subagent parent cycle detected: {name}")
            seen.add(current)
            parent = children_by_id.get(current)
            if parent is None:
                raise StateError(f"subagent parent is missing or disconnected: {name}")
            current = parent[0]
            if current is None:
                raise StateError(f"subagent parent is missing: {name}")
    child_transcripts = [complete_transcript(data, name)
                         for _, _, data, name in children]
    transcript = complete_transcript(root_data, root_candidates[0][2])
    return native_id, transcript, child_transcripts


def read_transcript(home, expected_thread_id=None):
    """Compatibility tuple API for callers that need only the top-level transcript."""
    native_id, transcript, _ = read_state(home, expected_thread_id)
    return native_id, transcript


def inspect_thread(files, thread_id, home):
    """Require all indexed threads and the requested native ID to have their rollouts."""
    rollouts = inspect_rollouts(files)
    try:
        with contextlib.closing(bounded_database(":memory:")) as db:
            db.deserialize(files["state_5.sqlite"])
            if db.execute("PRAGMA quick_check").fetchmany(2) != [("ok",)]:
                raise StateError("corrupt state database")
            table = db.execute("PRAGMA main.table_list('threads')").fetchone()
            if table is None or table[2] != "table":
                raise StateError("threads must be an ordinary table")
            found = False
            for count, (native_id, path) in enumerate(db.execute("SELECT id, rollout_path FROM threads"), 1):
                if count > MAX_FILES:
                    raise StateError("too many indexed threads")
                found = found or native_id == thread_id
                canonical_id(native_id)
                if not isinstance(path, str) or len(path) > len(home) + 513:
                    raise StateError("native rollout path is missing or oversized")
                try:
                    relative = PurePosixPath(path).relative_to(PurePosixPath(home)).as_posix()
                except ValueError as error:
                    raise StateError("native rollout is outside the fixed Codex home") from error
                if not checked_path(relative):
                    raise StateError("unsafe native rollout path")
                actual = relative if relative in files else relative + ".zst"
                if not any(name == actual and owner == native_id for name, owner, _, _ in rollouts.values()):
                    raise StateError("native rollout is missing or belongs to another thread")
    except (sqlite3.Error, KeyError) as error:
        raise StateError(f"cannot verify native session mapping: {error}") from error
    if not found:
        raise StateError("native thread is missing from state database")


def export(home, thread_id, *, writers_stopped=False, logical_home=None):
    if writers_stopped is not True:
        raise StateError("offline export requires --writers-stopped declaration")
    thread_id = canonical_id(thread_id)
    home = os.fspath(home)
    logical_home = os.fspath(logical_home if logical_home is not None else home)
    if not os.path.isabs(logical_home) or os.path.normpath(logical_home) != logical_home:
        raise StateError("logical Codex home must be a normalized absolute path")
    root = open_directory(home)
    files = {}
    budget = [MAX_BYTES, MAX_ENTRIES]
    try:
        for name in DB_NAMES:
            data = snapshot_db(root, name, budget)
            if data is not None:
                files[name] = data
        for name in ("sessions", "archived_sessions"):
            walk_rollouts(root, name, files, budget)
    finally:
        os.close(root)
    inspect_thread(files, thread_id, logical_home)
    manifest = {"version": 1, "codex_version": CODEX_VERSION, "home": logical_home,
                "thread_id": thread_id, "files": {
                    name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                    for name, data in sorted(files.items())}}
    target = io.BytesIO()
    with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data in [("manifest.json", json.dumps(manifest, sort_keys=True).encode()),
                           *sorted(files.items())]:
            item = tarfile.TarInfo(name)
            item.size = len(data)
            item.mode = 0o600
            tar.addfile(item, io.BytesIO(data))
    bundle = target.getvalue()
    if len(bundle) > MAX_BYTES:
        raise StateError("bundle exceeds byte limit")
    return bundle


def unpack(bundle, home, expected_thread_id, *, logical_home=None):
    """Validate the entire archive before restoring it into a new empty directory."""
    if len(bundle) > MAX_BYTES:
        raise StateError("bundle exceeds byte limit")
    home = os.fspath(home)
    logical_home = os.fspath(logical_home if logical_home is not None else home)
    if not os.path.isabs(logical_home) or os.path.normpath(logical_home) != logical_home:
        raise StateError("logical Codex home must be a normalized absolute path")
    files = {}
    remaining = MAX_BYTES
    try:
        with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as tar:
            for item in tar:
                if (len(files) >= MAX_FILES + 1 or not item.isfile() or item.issparse()
                        or item.name in files):
                    raise StateError("unsafe or duplicate archive entry")
                if item.size < 0 or item.size > remaining:
                    raise StateError("archive exceeds expanded byte limit")
                remaining -= item.size
                if item.name != "manifest.json" and not checked_path(item.name):
                    raise StateError(f"unsafe archive path: {item.name}")
                reader = tar.extractfile(item)
                if reader is None:
                    raise StateError("unreadable archive entry")
                files[item.name] = reader.read(item.size + 1)
                if len(files[item.name]) != item.size:
                    raise StateError("truncated archive entry")
    except (tarfile.TarError, OSError) as error:
        raise StateError(f"invalid bundle: {error}") from error
    try:
        manifest = json.loads(files.pop("manifest.json"))
        if (set(manifest) != {"version", "codex_version", "home", "thread_id", "files"}
                or manifest["version"] != 1 or manifest["codex_version"] != CODEX_VERSION
                or manifest["home"] != logical_home
                or manifest["thread_id"] != canonical_id(expected_thread_id)
                or set(manifest["files"]) != set(files)):
            raise StateError("bundle identity or manifest mismatch")
        if not REQUIRED_DBS.issubset(files):
            raise StateError("required databases are missing")
        for name, data in files.items():
            if manifest["files"][name] != {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}:
                raise StateError(f"invalid file digest: {name}")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise StateError(f"invalid manifest: {error}") from error
    inspect_thread(files, expected_thread_id, logical_home)
    for name in DB_NAMES:
        if name in files:
            try:
                with contextlib.closing(bounded_database(":memory:")) as db:
                    db.deserialize(files[name])
                    if db.execute("PRAGMA quick_check").fetchmany(2) != [("ok",)]:
                        raise StateError(f"corrupt database: {name}")
            except sqlite3.Error as error:
                raise StateError(f"corrupt database {name}: {error}") from error
    root = open_directory(os.fspath(home))
    try:
        if os.listdir(root):
            raise StateError("restore destination must be an empty, real directory")
        root_stat = os.fstat(root)
        for name, data in files.items():
            parts = name.split("/")
            parent = os.dup(root)
            try:
                for part in parts[:-1]:
                    try:
                        os.mkdir(part, 0o700, dir_fd=parent)
                    except FileExistsError:
                        pass
                    child = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=parent)
                    os.fchown(child, root_stat.st_uid, root_stat.st_gid)
                    os.close(parent)
                    parent = child
                fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=parent)
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                    os.fchown(out.fileno(), root_stat.st_uid, root_stat.st_gid)
            finally:
                os.close(parent)
    except OSError as error:
        raise StateError(f"restore failed: {error}") from error
    finally:
        os.close(root)


def configure(home):
    """Trust only the pool's authorized checkout; reconstruct this local policy after restoring state."""
    root = open_directory(os.fspath(home))
    try:
        owner = os.fstat(root)
        fd = os.open("config.toml", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=root)
        with os.fdopen(fd, "wb") as out:
            out.write(b'[projects."/session/cur/work"]\ntrust_level = "trusted"\n')
            os.fchown(out.fileno(), owner.st_uid, owner.st_gid)
            out.flush()
            os.fsync(out.fileno())
    finally:
        os.close(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("identify", "read", "export", "restore", "configure"))
    parser.add_argument("--home", required=True)
    parser.add_argument("--logical-home")
    parser.add_argument("--thread-id")
    parser.add_argument("--writers-stopped", action="store_true",
                        help="declare Codex home offline and all writers stopped (export only)")
    args = parser.parse_args()
    try:
        if args.action == "configure":
            if args.writers_stopped or args.thread_id is not None:
                raise StateError("configure accepts only a native home")
            configure(args.home)
        elif args.action == "identify":
            if args.writers_stopped:
                raise StateError("--writers-stopped applies only to export")
            print(identify(args.home, args.thread_id))
        elif args.action == "read":
            if args.writers_stopped:
                raise StateError("--writers-stopped applies only to export")
            native_id, transcript, children = read_state(args.home, args.thread_id)
            result = json.dumps({"native_session": native_id, "transcript": transcript,
                                 "children": children},
                                separators=(",", ":"))
            if len(result.encode()) > (64 << 20):
                raise StateError("read result exceeds output byte limit")
            print(result)
        elif args.action == "export":
            if args.thread_id is None:
                raise StateError("--thread-id is required for export")
            sys.stdout.buffer.write(export(args.home, args.thread_id, writers_stopped=args.writers_stopped,
                                           logical_home=args.logical_home))
        else:
            if args.writers_stopped:
                raise StateError("--writers-stopped applies only to export")
            if args.thread_id is None:
                raise StateError("--thread-id is required for restore")
            bundle = sys.stdin.buffer.read(MAX_BYTES + 1)
            unpack(bundle, args.home, args.thread_id, logical_home=args.logical_home)
    except (StateError, OSError) as error:
        print(f"codex-state: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
