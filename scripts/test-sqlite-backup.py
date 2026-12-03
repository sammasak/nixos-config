"""Fixture tests for modules/homelab/sqlite-backup.py: usage: test-sqlite-backup.py SCRIPT TABLES FLOOR_TABLES"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

SCRIPT = sys.argv.pop(1)
GATEWAY_TABLES = sys.argv.pop(1).split(",")
GATEWAY_FLOOR_TABLES = sys.argv.pop(1).split(",")
DROP_ON_RESTORE = """
import os, runpy, sys, tarfile
extractall = tarfile.TarFile.extractall
def drop(self, path, *args, **kwargs):
    extractall(self, path, *args, **kwargs)
    os.remove(os.path.join(path, "uploads", "a.txt"))
tarfile.TarFile.extractall = drop
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class SqliteBackup(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.db = f"{self.root}/data/webui.db"
        self.uploads = f"{self.root}/data/uploads"
        self.dest = f"{self.root}/backup"
        os.makedirs(f"{self.uploads}/sub")
        os.makedirs(self.dest)
        for name in ("a.txt", "sub/b.txt"):
            with open(f"{self.uploads}/{name}", "w") as f:
                f.write(name)
        self.fill(chats=10)

    def fill(self, chats, tables=("chat", "user")):
        if os.path.exists(self.db):
            os.remove(self.db)
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA journal_mode=WAL")
        for t in tables:
            con.execute(f'CREATE TABLE "{t}" (id INTEGER PRIMARY KEY)')
        con.execute("CREATE TABLE config (id INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO config VALUES (1)")
        if "chat" in tables:
            con.executemany("INSERT INTO chat VALUES (?)", [(i,) for i in range(chats)])
        con.commit()
        con.close()

    def run_backup(self, tables="chat,user", floor_tables=None, dirs=True, wrap=()):
        return subprocess.run(
            [sys.executable, "-I", *wrap, SCRIPT, "--name", "open-webui", "--tables", tables,
             *(["--floor-tables", floor_tables] if floor_tables is not None else []),
             *(["--dir", self.uploads] if dirs else []), self.db, self.dest],
            capture_output=True, text=True,
        )

    def chats_in(self, archive):
        with tarfile.open(f"{self.dest}/{archive}") as tar:
            tar.extract("webui.db", f"{self.root}/check", filter="data")
        con = sqlite3.connect(f"{self.root}/check/webui.db")
        try:
            return con.execute("SELECT count(*) FROM chat").fetchone()[0]
        finally:
            con.close()
            shutil.rmtree(f"{self.root}/check")

    def count_in(self, archive, table):
        with tarfile.open(f"{self.dest}/{archive}") as tar:
            tar.extract("webui.db", f"{self.root}/check", filter="data")
        con = sqlite3.connect(f"{self.root}/check/webui.db")
        try:
            return con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        finally:
            con.close()
            shutil.rmtree(f"{self.root}/check")

    def archives(self):
        return sorted(n for n in os.listdir(self.dest) if n.endswith(".tar.gz"))

    def seed(self, count):
        first = self.run_backup()
        self.assertEqual(first.returncode, 0, first.stderr)
        made = f"{self.dest}/{self.archives()[0]}"
        for i in range(count):
            shutil.copy(made, f"{self.dest}/open-webui-20200101-00000{i}.tar.gz")
        os.remove(made)
        return self.snapshot()

    def snapshot(self):
        out = {}
        for n in sorted(os.listdir(self.dest)):
            with open(f"{self.dest}/{n}", "rb") as f:
                out[n] = f.read()
        return out

    def test_empty_database_rotates_nothing(self):
        before = self.seed(7)
        self.fill(chats=0)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_shrunk_below_half_rotates_nothing(self):
        before = self.seed(7)
        self.fill(chats=4)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_missing_table_is_refused(self):
        before = self.seed(1)
        self.fill(chats=10, tables=("chat",))
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no table user", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_rotation_keeps_newest_seven(self):
        self.seed(8)
        self.fill(chats=5)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        names = self.archives()
        self.assertEqual(len(names), 7)
        self.assertNotIn("open-webui-20200101-000000.tar.gz", names)
        self.assertNotIn("open-webui-20200101-000001.tar.gz", names)
        with tarfile.open(f"{self.dest}/{names[-1]}") as tar:
            self.assertEqual(
                sorted(tar.getnames()), ["uploads", "uploads/a.txt", "uploads/sub", "uploads/sub/b.txt", "webui.db"]
            )
        self.assertEqual(self.chats_in(names[-1]), 5)
        self.assertEqual([n for n in os.listdir(self.dest) if not n.endswith(".tar.gz")], [])

    def test_first_backup_of_an_empty_database_passes(self):
        self.fill(chats=0)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 1)

    def test_absent_directory_is_refused(self):
        before = self.seed(7)
        shutil.rmtree(self.uploads)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"refusing: {self.uploads} is not a directory", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_absent_directory_on_the_first_run_is_refused(self):
        shutil.rmtree(self.uploads)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(self.dest), [])

    def test_emptied_directory_rotates_nothing(self):
        before = self.seed(7)
        shutil.rmtree(self.uploads)
        os.makedirs(self.uploads)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"refusing: 0 files in {self.uploads}, under half the 2", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_directory_at_half_its_files_passes(self):
        self.seed(1)
        os.remove(f"{self.uploads}/sub/b.txt")
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 2)

    def test_slow_shrink_is_held_to_the_largest_kept_archive(self):
        self.seed(1)
        largest = self.archives()[0]
        for chats in (6, 5):
            time.sleep(1)
            self.fill(chats=chats)
            r = self.run_backup()
            self.assertEqual(r.returncode, 0, r.stderr)
        before = self.snapshot()
        time.sleep(1)
        self.fill(chats=4)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"under half the 10 of {self.dest}/{largest}", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_a_slow_drain_keeps_the_largest_archive_and_is_refused(self):
        for i, chats in enumerate((10, 9, 9, 8, 8, 7, 7, 6, 6)):
            self.fill(chats=chats)
            r = self.run_backup()
            self.assertEqual(r.returncode, 0, r.stderr)
            made = [n for n in self.archives() if not n.startswith("open-webui-2020")]
            os.rename(f"{self.dest}/{made[0]}", f"{self.dest}/open-webui-20200101-0000{i:02}.tar.gz")
        names = self.archives()
        self.assertEqual(names[0], "open-webui-20200101-000000.tar.gz")
        self.assertEqual(len(names), 8)
        self.assertNotIn("open-webui-20200101-000001.tar.gz", names)
        self.assertEqual(self.chats_in(names[0]), 10)
        before = self.snapshot()
        self.fill(chats=4)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"under half the 10 of {self.dest}/open-webui-20200101-000000.tar.gz", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_unreadable_kept_archive_is_named(self):
        self.seed(2)
        with open(f"{self.dest}/open-webui-20200101-000009.tar.gz", "wb") as f:
            f.write(b"not a tar")
        before = self.snapshot()
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"refusing: kept archive {self.dest}/open-webui-20200101-000009.tar.gz is unreadable", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_restore_mismatch_keeps_every_archive(self):
        before = self.seed(7)
        r = self.run_backup(wrap=("-c", DROP_ON_RESTORE))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("restore differs", r.stderr)
        partial = sorted(set(os.listdir(self.dest)) - set(before))
        self.assertEqual(len(partial), 1)
        self.assertTrue(partial[0].endswith(".tar.gz.partial"))
        self.assertEqual({n: b for n, b in self.snapshot().items() if n in before}, before)

    def test_no_directory_option(self):
        r = self.run_backup(dirs=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        with tarfile.open(f"{self.dest}/{self.archives()[0]}") as tar:
            self.assertEqual(tar.getnames(), ["webui.db"])

    def test_table_added_after_the_kept_archive(self):
        self.seed(1)
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE tag (id INTEGER PRIMARY KEY)")
        con.close()
        r = self.run_backup(tables="chat,user,tag")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 2)

    def test_gateway_cache_expiry_passes_but_ledger_loss_is_refused(self):
        self.assertIn("ledger", GATEWAY_FLOOR_TABLES)
        self.assertIn("signatures", GATEWAY_TABLES)
        self.fill(chats=0, tables=tuple(GATEWAY_TABLES))
        con = sqlite3.connect(self.db)
        for table in GATEWAY_TABLES:
            count = 10 if table in GATEWAY_FLOOR_TABLES else 12
            con.executemany(f'INSERT INTO "{table}" VALUES (?)', [(i,) for i in range(count)])
        con.commit()
        con.close()
        tables = ",".join(GATEWAY_TABLES)
        floors = ",".join(GATEWAY_FLOOR_TABLES)
        r = self.run_backup(tables=tables, floor_tables=floors)
        self.assertEqual(r.returncode, 0, r.stderr)

        con = sqlite3.connect(self.db)
        con.execute('DELETE FROM "signatures"')
        con.commit()
        con.close()
        time.sleep(1)
        r = self.run_backup(tables=tables, floor_tables=floors)
        self.assertEqual(r.returncode, 0, r.stderr)
        newest = self.archives()[-1]
        self.assertEqual(self.count_in(newest, "ledger"), 10)
        self.assertEqual(self.count_in(newest, "signatures"), 0)
        before = self.snapshot()

        con = sqlite3.connect(self.db)
        con.execute('DELETE FROM "ledger" WHERE id > 3')
        con.commit()
        con.close()
        r = self.run_backup(tables=tables, floor_tables=floors)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("under half the 10", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_floor_tables_must_be_nonempty_subset_of_tables(self):
        empty = self.run_backup(floor_tables="")
        self.assertNotEqual(empty.returncode, 0)
        self.assertIn("--floor-tables names no table", empty.stderr)

        unknown = self.run_backup(floor_tables="missing")
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn("tables absent from --tables: missing", unknown.stderr)

    def test_hard_link_is_archived(self):
        os.link(f"{self.uploads}/a.txt", f"{self.uploads}/c.txt")
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 1)

    def test_symlink_is_refused(self):
        os.symlink("/etc/hostname", f"{self.uploads}/link")
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("uploads/link is a symlink", r.stderr)
        self.assertEqual(self.archives(), [])

    def test_uncheckpointed_wal_frames_are_copied(self):
        live = sqlite3.connect(self.db)
        self.addCleanup(live.close)
        live.execute("PRAGMA wal_autocheckpoint=0")
        live.executemany("INSERT INTO chat VALUES (?)", [(i,) for i in range(100, 110)])
        live.commit()
        self.assertGreater(os.path.getsize(self.db + "-wal"), 0)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.chats_in(self.archives()[0]), 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
