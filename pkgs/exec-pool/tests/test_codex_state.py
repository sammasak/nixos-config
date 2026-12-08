#!/usr/bin/env python3
"""Adversarial tests for the Codex state helper; no Codex login required."""

import importlib.util
import compression.zstd
import contextlib
import hashlib
import io
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "codex_state.py"
spec = importlib.util.spec_from_file_location("codex_state", SCRIPT)
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)


@contextlib.contextmanager
def connect_db(path):
    db = sqlite3.connect(path)
    try:
        with db:
            yield db
    finally:
        db.close()


class CodexStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = pathlib.Path(self.temp.name) / "home"
        self.home.mkdir()
        self.thread = str(uuid.uuid4())
        self.rollout = self.home / "sessions" / "2026" / "11" / "28" / f"rollout-2026-11-28T13-00-00-{self.thread}.jsonl"
        self.rollout.parent.mkdir(parents=True)
        self.rollout.write_text(json.dumps({"type": "session_meta", "payload": {"id": self.thread}}) + "\n")
        with connect_db(self.home / "state_5.sqlite") as db:
            db.execute("create table threads (id text primary key, rollout_path text)")
            db.execute("insert into threads values (?, ?)", (self.thread, str(self.rollout)))
        with connect_db(self.home / "thread_history_1.sqlite") as db:
            db.execute("create table history (value text)")
            db.execute("insert into history values ('marker')")
        (self.home / "auth.json").write_text("SECRET-CREDENTIAL")
        (self.home / "logs_2.sqlite").write_text("PRIVATE-LOG")

    def export(self):
        return state.export(str(self.home), self.thread, writers_stopped=True)

    def empty_home(self):
        self.home.rename(self.home.with_name("source"))
        self.home.mkdir()

    def replace_bundle_database(self, bundle, name, database):
        """Replace one SQLite member and keep the archive manifest consistent."""
        with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as tar:
            files = {item.name: tar.extractfile(item).read() for item in tar}
        manifest = json.loads(files["manifest.json"])
        files[name] = database
        manifest["files"][name] = {
            "size": len(database), "sha256": hashlib.sha256(database).hexdigest(),
        }
        files["manifest.json"] = json.dumps(manifest, sort_keys=True).encode()
        target = io.BytesIO()
        with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for entry, data in files.items():
                item = tarfile.TarInfo(entry)
                item.size = len(data)
                item.mode = 0o600
                tar.addfile(item, io.BytesIO(data))
        return target.getvalue()

    def test_threads_view_is_rejected_on_export_and_restore(self):
        path = pathlib.Path(self.temp.name) / "state-view.sqlite"
        with connect_db(path) as db:
            db.execute(f"""create view threads as
                with recursive bounded(n) as (
                    select 1 union all select n + 1 from bounded where n < 100
                )
                select '{self.thread}' as id, '{self.rollout}' as rollout_path from bounded""")
        with connect_db(self.home / "state_5.sqlite") as db:
            db.execute("drop table threads")
        (self.home / "state_5.sqlite").write_bytes(path.read_bytes())
        with self.assertRaisesRegex(state.StateError, "threads must be an ordinary table"):
            self.export()

        (self.home / "state_5.sqlite").unlink()
        with connect_db(self.home / "state_5.sqlite") as db:
            db.execute("create table threads (id text primary key, rollout_path text)")
            db.execute("insert into threads values (?, ?)", (self.thread, str(self.rollout)))
        valid_bundle = self.export()
        self.empty_home()
        crafted = self.replace_bundle_database(valid_bundle, "state_5.sqlite", path.read_bytes())
        with self.assertRaisesRegex(state.StateError, "threads must be an ordinary table"):
            state.unpack(crafted, str(self.home), self.thread)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_export_bounds_indexed_thread_rows(self):
        with connect_db(self.home / "state_5.sqlite") as db:
            db.execute("drop table threads")
            db.execute("create table threads (id text, rollout_path text)")
            db.executemany("insert into threads values (?, ?)", [
                (self.thread, str(self.rollout)),
                (self.thread, str(self.rollout)),
                (self.thread, str(self.rollout)),
                (self.thread, str(self.rollout)),
            ])
        with mock.patch.object(state, "MAX_FILES", 3):
            with self.assertRaisesRegex(state.StateError, "too many indexed threads"):
                self.export()

    def test_export_applies_sqlite_length_limit_to_all_tables(self):
        path = self.home / "thread_history_1.sqlite"
        with connect_db(path) as db:
            db.execute(
                f"create table oversized (value integer check(length(zeroblob({state.MAX_BYTES + 1})) > 0))"
            )
            db.execute("pragma ignore_check_constraints=on")
            db.execute("insert into oversized values (1)")
        self.assertLess(path.stat().st_size, 65536)
        with self.assertRaisesRegex(state.StateError, "too big"):
            self.export()

    def test_configure_trusts_only_checkout_and_refuses_existing_or_linked_config(self):
        state.configure(str(self.home))
        config = self.home / "config.toml"
        self.assertEqual(config.read_text(), '[projects."/session/cur/work"]\ntrust_level = "trusted"\n')
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(config.stat().st_uid, self.home.stat().st_uid)
        with self.assertRaises(FileExistsError):
            state.configure(str(self.home))
        config.unlink()
        target = self.home / "untouched"
        target.write_text("preserve")
        config.symlink_to(target)
        with self.assertRaises(FileExistsError):
            state.configure(str(self.home))
        self.assertEqual(target.read_text(), "preserve")

    def test_configuration_is_rebuilt_after_state_restore(self):
        state.configure(str(self.home))
        bundle = self.export()
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        self.assertFalse((self.home / "config.toml").exists())
        state.configure(str(self.home))
        self.assertTrue((self.home / "config.toml").exists())

    def test_round_trip_retains_databases_and_rollouts_but_not_credentials(self):
        bundle = self.export()
        self.assertNotIn(b"SECRET-CREDENTIAL", bundle)
        self.assertNotIn(b"PRIVATE-LOG", bundle)
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        self.assertFalse((self.home / "auth.json").exists())
        self.assertFalse((self.home / "logs_2.sqlite").exists())
        self.assertEqual(json.loads(self.rollout.read_text())["payload"]["id"], self.thread)
        with connect_db(self.home / "thread_history_1.sqlite") as db:
            self.assertEqual(db.execute("select value from history").fetchone(), ("marker",))

    def test_logical_home_round_trip_keeps_guest_paths_and_destination_ownership(self):
        logical = "/session/cur/home/.codex"
        relative = self.rollout.relative_to(self.home).as_posix()
        with connect_db(self.home / "state_5.sqlite") as db:
            db.execute("update threads set rollout_path=?", (f"{logical}/{relative}",))
        bundle = state.export(str(self.home), self.thread, writers_stopped=True, logical_home=logical)
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread, logical_home=logical)
        with connect_db(self.home / "state_5.sqlite") as db:
            path = db.execute("select rollout_path from threads where id=?", (self.thread,)).fetchone()[0]
        self.assertEqual(path, f"{logical}/{relative}")
        root_stat = self.home.stat()
        self.assertEqual((self.home / "thread_history_1.sqlite").stat().st_uid, root_stat.st_uid)
        self.assertEqual((self.home / "thread_history_1.sqlite").stat().st_gid, root_stat.st_gid)

    def test_wrong_identity_or_path_is_refused_before_writing(self):
        bundle = self.export()
        self.empty_home()
        with self.assertRaises(state.StateError):
            state.unpack(bundle, str(self.home), str(uuid.uuid4()))
        other = self.home.with_name("other")
        other.mkdir()
        with self.assertRaises(state.StateError):
            state.unpack(bundle, str(other), self.thread)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(other.iterdir()), [])

    def test_missing_corrupt_or_linked_database_is_refused(self):
        db = self.home / "state_5.sqlite"
        db.unlink()
        with self.assertRaises(state.StateError):
            self.export()
        db.write_bytes(b"not a database")
        with self.assertRaises(state.StateError):
            self.export()
        db.unlink()
        db.symlink_to(self.home / "auth.json")
        with self.assertRaises(state.StateError):
            self.export()

    def test_missing_or_linked_rollout_is_refused(self):
        self.rollout.unlink()
        with self.assertRaises(state.StateError):
            self.export()
        self.rollout.symlink_to(self.home / "auth.json")
        with self.assertRaises(state.StateError):
            self.export()

    def test_tampered_duplicate_and_traversal_archive_are_refused(self):
        bundle = self.export()
        self.empty_home()
        tampered = bytearray(bundle)
        position = tampered.find(b"marker")
        self.assertGreater(position, 0)
        tampered[position] ^= 1
        with self.assertRaises(state.StateError):
            state.unpack(bytes(tampered), str(self.home), self.thread)
        for name in ("../escape", "manifest.json"):
            target = io.BytesIO()
            with tarfile.open(fileobj=target, mode="w") as tar:
                for entry in ("manifest.json", name):
                    info = tarfile.TarInfo(entry)
                    info.size = 2
                    tar.addfile(info, io.BytesIO(b"{}"))
            with self.assertRaises(state.StateError):
                state.unpack(target.getvalue(), str(self.home), self.thread)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_restore_rejects_sparse_entries_and_aggregate_expansion(self):
        target = io.BytesIO()
        manifest = json.dumps({}).encode()
        with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as tar:
            item = tarfile.TarInfo("manifest.json")
            item.size = len(manifest)
            tar.addfile(item, io.BytesIO(manifest))
            for name in ("state_5.sqlite", "thread_history_1.sqlite"):
                item = tarfile.TarInfo(name)
                item.size = 1
                item.pax_headers = {
                    "GNU.sparse.map": "0,1",
                    "GNU.sparse.size": "6000",
                    "GNU.sparse.realsize": "6000",
                }
                tar.addfile(item, io.BytesIO(b"x"))
        bundle = target.getvalue()
        self.assertLess(len(bundle), 11_000)
        self.empty_home()
        with mock.patch.object(state, "MAX_BYTES", 11_000):
            with self.assertRaisesRegex(state.StateError, "unsafe or duplicate archive entry"):
                state.unpack(bundle, str(self.home), self.thread)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_restore_precharges_declared_regular_entry_size(self):
        target = io.BytesIO()
        manifest = b"{}"
        with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as tar:
            item = tarfile.TarInfo("manifest.json")
            item.size = len(manifest)
            tar.addfile(item, io.BytesIO(manifest))
            item = tarfile.TarInfo("state_5.sqlite")
            tar.addfile(item, io.BytesIO())

        bundle = bytearray(target.getvalue())
        header_offset = 1024
        header = bytearray(bundle[header_offset:header_offset + 512])
        header[124:136] = f"{11_000:011o}".encode() + b"\0"
        header[148:156] = b"        "
        checksum = sum(header)
        header[148:156] = f"{checksum:06o}".encode() + b"\0 "
        bundle[header_offset:header_offset + 512] = header
        bundle = bytes(bundle)
        self.assertLess(len(bundle), 11_000)

        self.empty_home()
        with mock.patch.object(state, "MAX_BYTES", 11_000):
            with self.assertRaisesRegex(state.StateError, "archive exceeds expanded byte limit"):
                state.unpack(bundle, str(self.home), self.thread)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_rollout_walk_bounds_empty_directory_entries(self):
        sessions = self.home / "sessions"
        for month in ("01", "02", "03"):
            (sessions / "2026" / month / "01").mkdir(parents=True, exist_ok=True)
        with mock.patch.object(state, "MAX_ENTRIES", 4):
            with self.assertRaisesRegex(state.StateError, "too many state directory entries"):
                self.export()

    def test_export_rejects_truncated_or_checksum_corrupt_committed_wal(self):
        path = self.home / "thread_history_1.sqlite"
        db = sqlite3.connect(path)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("insert into history values ('committed wal frame')")
        db.commit()
        fixture = {suffix: pathlib.Path(str(path) + suffix).read_bytes()
                   for suffix in ("", "-wal", "-shm")}
        db.close()
        wal = fixture["-wal"]
        self.assertGreater(len(wal), 32 + 24)
        for malformed in (wal[:-1], wal[:-8] + bytes([wal[-8] ^ 1]) + wal[-7:]):
            for suffix, data in fixture.items():
                pathlib.Path(str(path) + suffix).write_bytes(data)
            pathlib.Path(str(path) + "-wal").write_bytes(malformed)
            with self.assertRaisesRegex(state.StateError, "WAL"):
                self.export()

    def test_restore_requires_empty_home_and_bundle_is_bounded(self):
        bundle = self.export()
        with self.assertRaises(state.StateError):
            state.unpack(bundle, str(self.home), self.thread)
        self.empty_home()
        with self.assertRaises(state.StateError):
            state.unpack(b"x" * (state.MAX_BYTES + 1), str(self.home), self.thread)

    def test_offline_export_requires_writers_stopped_declaration(self):
        for declaration in (False, None, "running"):
            with self.assertRaisesRegex(state.StateError, "writers-stopped"):
                state.export(str(self.home), self.thread, writers_stopped=declaration)
        with self.assertRaisesRegex(state.StateError, "writers-stopped"):
            state.export(str(self.home), self.thread)

    def test_export_cli_requires_writers_stopped_flag(self):
        command = [sys.executable, str(SCRIPT), "export", "--home", str(self.home),
                   "--thread-id", self.thread]
        missing = subprocess.run(command, capture_output=True)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b"writers-stopped", missing.stderr)
        accepted = subprocess.run(command + ["--writers-stopped"], capture_output=True)
        self.assertEqual(accepted.returncode, 0, accepted.stderr.decode())
        self.assertTrue(accepted.stdout)

    def test_sqlite_backup_applies_quiescent_wal_fixture(self):
        db = sqlite3.connect(self.home / "thread_history_1.sqlite")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("insert into history values ('wal-only')")
        db.commit()
        path = self.home / "thread_history_1.sqlite"
        fixture = {suffix: pathlib.Path(str(path) + suffix).read_bytes()
                   for suffix in ("", "-wal", "-shm")}
        db.close()
        for suffix, data in fixture.items():
            pathlib.Path(str(path) + suffix).write_bytes(data)
        bundle = self.export()
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        with connect_db(self.home / "thread_history_1.sqlite") as restored:
            self.assertEqual(restored.execute("select value from history order by rowid").fetchall(),
                             [("marker",), ("wal-only",)])

    def test_missing_wal_sidecar_and_rollback_journal_are_refused(self):
        path = self.home / "thread_history_1.sqlite"
        for suffix in ("-wal", "-shm"):
            sidecar = pathlib.Path(str(path) + suffix)
            sidecar.write_bytes(b"incomplete")
            with self.assertRaisesRegex(state.StateError, "sidecar pair"):
                self.export()
            sidecar.unlink()
        journal = pathlib.Path(str(path) + "-journal")
        journal.write_bytes(b"uncommitted journal")
        with self.assertRaisesRegex(state.StateError, "rollback journal"):
            self.export()

    def test_orphaned_sidecar_is_refused(self):
        (self.home / "goals_1.sqlite-wal").write_bytes(b"orphan")
        with self.assertRaisesRegex(state.StateError, "orphaned"):
            self.export()

    def test_parent_symlink_is_rejected(self):
        alias = self.home.parent / "alias"
        alias.symlink_to(self.home.parent, target_is_directory=True)
        with self.assertRaises(state.StateError):
            state.export(str(alias / "home"), self.thread, writers_stopped=True)
        with self.assertRaises(state.StateError):
            state.open_directory(str(alias / "home"))

    def test_archived_compressed_history_and_missing_base(self):
        base_id = str(uuid.uuid4())
        archived = self.home / "archived_sessions"
        archived.mkdir()
        base = archived / f"rollout-2026-11-28T12-00-00-{self.thread}_{base_id}.jsonl.zst"
        meta = {"type": "session_meta", "payload": {"id": self.thread}}
        base_data = (json.dumps(meta) + "\n" + json.dumps({"type": "turn_context"}) + "\n").encode()
        base.write_bytes(compression.zstd.compress(base_data))
        current = {"type": "session_meta", "payload": {"id": self.thread,
                   "history_base": {"thread_id": base_id, "end_ordinal_exclusive": 1,
                                    "end_byte_offset": len(base_data)}}}
        self.rollout.write_text(json.dumps(current) + "\n")
        bundle = self.export()
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        self.assertTrue(base.exists())
        base.unlink()
        with self.assertRaisesRegex(state.StateError, "history base is missing"):
            self.export()

    def test_history_base_bounds_and_record_boundaries_are_validated(self):
        base_id = str(uuid.uuid4())
        archived = self.home / "archived_sessions"
        archived.mkdir()
        base = archived / f"rollout-2026-11-28T12-00-00-{self.thread}_{base_id}.jsonl"
        base_data = (json.dumps({"type": "session_meta", "payload": {"id": self.thread}}) + "\n").encode()
        base.write_bytes(base_data)
        valid = {"thread_id": base_id, "end_ordinal_exclusive": 1,
                 "end_byte_offset": len(base_data)}
        for field, value in (("end_ordinal_exclusive", True), ("end_ordinal_exclusive", -1),
                             ("end_ordinal_exclusive", 1 << 64), ("end_byte_offset", False),
                             ("end_byte_offset", -1), ("end_byte_offset", len(base_data) + 1),
                             ("end_byte_offset", len(base_data) - 1)):
            position = dict(valid)
            position[field] = value
            current = {"type": "session_meta", "payload": {"id": self.thread,
                       "history_base": position}}
            self.rollout.write_text(json.dumps(current) + "\n")
            with self.assertRaises(state.StateError):
                self.export()

    def test_history_base_cycle_is_rejected(self):
        base_id = str(uuid.uuid4())
        archived = self.home / "archived_sessions"
        archived.mkdir()
        base = archived / f"rollout-2026-11-28T12-00-00-{self.thread}_{base_id}.jsonl"
        current_position = {"thread_id": base_id, "end_ordinal_exclusive": 1, "end_byte_offset": 1}
        base_position = {"thread_id": self.thread, "end_ordinal_exclusive": 1, "end_byte_offset": 1}
        for _ in range(4):
            current = {"type": "session_meta", "payload": {"id": self.thread,
                       "history_base": current_position}}
            current_data = (json.dumps(current) + "\n").encode()
            base_meta = {"type": "session_meta", "payload": {"id": self.thread,
                         "history_base": base_position}}
            base_data = (json.dumps(base_meta) + "\n").encode()
            current_position["end_byte_offset"] = len(base_data)
            base_position["end_byte_offset"] = len(current_data)
        self.rollout.write_bytes(current_data)
        base.write_bytes(base_data)
        with self.assertRaisesRegex(state.StateError, "cycle"):
            self.export()

    def write_top_level_meta(self, path, native_id, session_id=None):
        path.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": native_id, "source": "cli", "session_id": session_id or native_id,
        }}) + "\n")

    def write_subagent_meta(self, path, native_id, parent_id):
        path.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": native_id, "session_id": parent_id,
            "source": {"subagent": {"thread_spawn": {
                "parent_thread_id": parent_id, "depth": 1,
            }}},
        }}) + "\n")

    def test_read_ambiguity_expected_mismatch_missing_and_bad_metadata_fail(self):
        self.write_top_level_meta(self.rollout, self.thread)
        second = str(uuid.uuid4())
        second_path = self.rollout.parent / f"rollout-2026-11-28T13-01-00-{second}.jsonl"
        self.write_top_level_meta(second_path, second)
        with self.assertRaisesRegex(state.StateError, "ambiguous"):
            state.read_state(str(self.home))
        second_path.unlink()
        with self.assertRaisesRegex(state.StateError, "missing"):
            state.read_state(str(self.home), str(uuid.uuid4()))
        self.write_top_level_meta(second_path, second, str(uuid.uuid4()))
        with self.assertRaisesRegex(state.StateError, "mismatch"):
            state.read_state(str(self.home), self.thread)
        second_path.write_text("{broken\n")
        with self.assertRaises(state.StateError):
            state.read_state(str(self.home))

    def test_read_rejects_symlink_rollout(self):
        self.rollout.unlink()
        self.rollout.symlink_to(self.home / "auth.json")
        with self.assertRaises(state.StateError):
            state.read_state(str(self.home), live=True)

    def test_read_drops_partial_final_record_and_refuses_revisions(self):
        self.write_top_level_meta(self.rollout, self.thread)
        self.rollout.write_text(self.rollout.read_text() + json.dumps({"type": "event"}) + "\n{partial")
        child_id = str(uuid.uuid4())
        child_path = self.rollout.parent / f"rollout-2026-11-28T13-01-00-{child_id}.jsonl"
        child_meta = {"type": "session_meta", "payload": {
            "id": child_id, "session_id": self.thread,
            "source": {"subagent": {"thread_spawn": {
                "parent_thread_id": self.thread, "depth": 1,
            }}},
        }}
        child_path.write_text(json.dumps(child_meta) + "\n" + json.dumps({"type": "turn_complete"}) + "\n{active")
        native_id, transcript, children = state.read_state(str(self.home), self.thread)
        self.assertEqual(native_id, self.thread)
        self.assertTrue(transcript.endswith("\n"))
        self.assertNotIn("{partial", transcript)
        self.assertEqual(len(children), 1)
        self.assertIn('"turn_complete"', children[0])
        self.assertNotIn("{active", children[0])
        child_revision = self.rollout.parent / f"rollout-2026-11-28T13-02-00-{child_id}_{uuid.uuid4()}.jsonl"
        child_revision.write_text(json.dumps(child_meta) + "\n")
        with self.assertRaisesRegex(state.StateError, "subagent rollout.*ambiguous"):
            state.read_state(str(self.home), self.thread)
        child_revision.unlink()
        revision = self.rollout.parent / f"rollout-2026-11-28T13-02-00-{self.thread}_{uuid.uuid4()}.jsonl"
        self.write_top_level_meta(revision, self.thread)
        with self.assertRaisesRegex(state.StateError, "ambiguous"):
            state.read_state(str(self.home), self.thread)

    def test_read_rejects_unrelated_cli_root_with_expected_identity(self):
        self.write_top_level_meta(self.rollout, self.thread)
        other_id = str(uuid.uuid4())
        other = self.rollout.parent / f"rollout-2026-11-28T13-03-00-{other_id}.jsonl"
        self.write_top_level_meta(other, other_id)
        with self.assertRaisesRegex(state.StateError, "ambiguous"):
            state.read_state(str(self.home), self.thread)

    def test_read_rejects_unknown_session_source(self):
        self.write_top_level_meta(self.rollout, self.thread)
        other_id = str(uuid.uuid4())
        other = self.rollout.parent / f"rollout-2026-11-28T13-03-00-{other_id}.jsonl"
        other.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": other_id, "source": "unknown-harness-mode",
        }}) + "\n")
        with self.assertRaisesRegex(state.StateError, "unsupported session source"):
            state.read_state(str(self.home), self.thread)

    def test_read_follows_nested_subagent_parent_chain(self):
        self.write_top_level_meta(self.rollout, self.thread)
        child = str(uuid.uuid4())
        grandchild = str(uuid.uuid4())
        child_path = self.rollout.parent / f"rollout-2026-11-28T13-04-00-{child}.jsonl"
        grandchild_path = self.rollout.parent / f"rollout-2026-11-28T13-05-00-{grandchild}.jsonl"
        self.write_subagent_meta(child_path, child, self.thread)
        self.write_subagent_meta(grandchild_path, grandchild, child)
        native_id, _, children = state.read_state(str(self.home), self.thread)
        self.assertEqual(native_id, self.thread)
        self.assertEqual(len(children), 2)

    def test_read_rejects_subagent_cycle_and_missing_parent(self):
        self.write_top_level_meta(self.rollout, self.thread)
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        first_path = self.rollout.parent / f"rollout-2026-11-28T13-06-00-{first}.jsonl"
        second_path = self.rollout.parent / f"rollout-2026-11-28T13-07-00-{second}.jsonl"
        self.write_subagent_meta(first_path, first, second)
        self.write_subagent_meta(second_path, second, first)
        with self.assertRaisesRegex(state.StateError, "cycle"):
            state.read_state(str(self.home), self.thread)
        second_path.unlink()
        with self.assertRaisesRegex(state.StateError, "missing or disconnected"):
            state.read_state(str(self.home), self.thread)
        self.write_subagent_meta(first_path, first, self.thread)
        first_path.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": first, "source": {"subagent": {"thread_spawn": {"depth": 1}}},
        }}) + "\n")
        with self.assertRaisesRegex(state.StateError, "parent is missing"):
            state.read_state(str(self.home), self.thread)

    def test_a_live_read_takes_a_growing_file_to_its_size_at_open(self):
        self.write_top_level_meta(self.rollout, self.thread)
        with self.rollout.open("a") as rollout:
            rollout.write(json.dumps({"type": "turn_complete"}) + "\n")
        size = self.rollout.stat().st_size
        real = os.fstat

        def grown_since(fd):
            found = real(fd)
            fields = list(found)
            fields[6] = found.st_size - 5
            return os.stat_result(fields)

        parent = os.open(self.rollout.parent, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, parent)
        with mock.patch.object(state.os, "fstat", grown_since):
            data = state.read_file(parent, self.rollout.name, size, live=True)
            self.assertEqual(data, self.rollout.read_bytes()[:size - 5])
            with self.assertRaisesRegex(state.StateError, "file changed"):
                state.read_file(parent, self.rollout.name, size)

    def test_a_live_read_skips_a_moved_rollout_and_a_child_not_yet_begun(self):
        self.write_top_level_meta(self.rollout, self.thread)
        parent = os.open(self.rollout.parent, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, parent)
        self.assertIsNone(state.read_file(parent, "rollout-moved.jsonl", 1 << 20, live=True))
        with self.assertRaisesRegex(state.StateError, "cannot safely read"):
            state.read_file(parent, "rollout-moved.jsonl", 1 << 20)
        child = str(uuid.uuid4())
        beginning = self.rollout.parent / f"rollout-2026-11-28T13-08-00-{child}.jsonl"
        beginning.write_text('{"type": "session_meta", "payl')
        native_id, _, children = state.read_state(str(self.home), self.thread, live=True)
        self.assertEqual((native_id, children), (self.thread, []))
        with self.assertRaisesRegex(state.StateError, "no complete session metadata"):
            state.read_state(str(self.home), self.thread)
        self.write_subagent_meta(beginning, child, self.thread)
        _, _, children = state.read_state(str(self.home), self.thread, live=True)
        self.assertEqual(len(children), 1)

    def test_mismatched_thread_metadata_and_corrupt_rollout_fail(self):
        for data in (
            json.dumps({"type": "session_meta", "payload": {"id": str(uuid.uuid4())}}) + "\n",
            "{broken\n",
            self.rollout.read_text().rstrip("\n"),
        ):
            self.rollout.write_text(data)
            with self.assertRaises(state.StateError):
                self.export()


if __name__ == "__main__":
    unittest.main()
