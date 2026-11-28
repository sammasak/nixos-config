#!/usr/bin/env python3
"""Adversarial tests for the Codex checkpoint prototype; no Codex login required."""

import importlib.util
import compression.zstd
import io
import json
import os
import pathlib
import sqlite3
import tarfile
import tempfile
import unittest
import uuid

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "codex_state.py"
spec = importlib.util.spec_from_file_location("codex_state", SCRIPT)
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)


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
        with sqlite3.connect(self.home / "state_5.sqlite") as db:
            db.execute("create table threads (id text primary key, rollout_path text)")
            db.execute("insert into threads values (?, ?)", (self.thread, str(self.rollout)))
        with sqlite3.connect(self.home / "thread_history_1.sqlite") as db:
            db.execute("create table history (value text)")
            db.execute("insert into history values ('marker')")
        (self.home / "auth.json").write_text("SECRET-CREDENTIAL")
        (self.home / "logs_2.sqlite").write_text("PRIVATE-LOG")

    def export(self):
        return state.export(str(self.home), self.thread, clean_stop=True)

    def empty_home(self):
        self.home.rename(self.home.with_name("source"))
        self.home.mkdir()

    def test_round_trip_retains_databases_and_rollouts_but_not_credentials(self):
        bundle = self.export()
        self.assertNotIn(b"SECRET-CREDENTIAL", bundle)
        self.assertNotIn(b"PRIVATE-LOG", bundle)
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        self.assertFalse((self.home / "auth.json").exists())
        self.assertFalse((self.home / "logs_2.sqlite").exists())
        self.assertEqual(json.loads(self.rollout.read_text())["payload"]["id"], self.thread)
        with sqlite3.connect(self.home / "thread_history_1.sqlite") as db:
            self.assertEqual(db.execute("select value from history").fetchone(), ("marker",))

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

    def test_restore_requires_empty_home_and_bundle_is_bounded(self):
        bundle = self.export()
        with self.assertRaises(state.StateError):
            state.unpack(bundle, str(self.home), self.thread)
        self.empty_home()
        with self.assertRaises(state.StateError):
            state.unpack(b"x" * (state.MAX_BYTES + 1), str(self.home), self.thread)

    def test_unknown_or_unclean_stop_cannot_export(self):
        for attestation in (False, None, "crashed"):
            with self.assertRaisesRegex(state.StateError, "clean stop"):
                state.export(str(self.home), self.thread, clean_stop=attestation)
        with self.assertRaisesRegex(state.StateError, "clean stop"):
            state.export(str(self.home), self.thread)

    def test_sqlite_backup_applies_quiescent_wal_fixture(self):
        db = sqlite3.connect(self.home / "thread_history_1.sqlite")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("insert into history values ('wal-only')")
        db.commit()
        # Capture a consistent synthetic WAL fixture with no active transaction;
        # close its only writer before exporting. This tests SQLite backup, not
        # whether a crashed or concurrently written real home is recoverable.
        path = self.home / "thread_history_1.sqlite"
        fixture = {suffix: pathlib.Path(str(path) + suffix).read_bytes()
                   for suffix in ("", "-wal", "-shm")}
        db.close()
        for suffix, data in fixture.items():
            pathlib.Path(str(path) + suffix).write_bytes(data)
        bundle = self.export()
        self.empty_home()
        state.unpack(bundle, str(self.home), self.thread)
        with sqlite3.connect(self.home / "thread_history_1.sqlite") as restored:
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
            state.export(str(alias / "home"), self.thread, clean_stop=True)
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
