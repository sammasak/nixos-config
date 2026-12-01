"""Fixture tests for modules/homelab/sqlite-backup.py: usage: test-sqlite-backup.py SCRIPT"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest

SCRIPT = sys.argv.pop(1)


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

    def run_backup(self, tables="chat,user", dirs=True):
        return subprocess.run(
            [sys.executable, "-I", SCRIPT, "backup", "--name", "open-webui", "--tables", tables,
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

    def test_absent_directory(self):
        shutil.rmtree(self.uploads)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        with tarfile.open(f"{self.dest}/{self.archives()[0]}") as tar:
            self.assertEqual(tar.getnames(), ["webui.db"])

    def test_no_directory_option(self):
        r = self.run_backup(dirs=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        with tarfile.open(f"{self.dest}/{self.archives()[0]}") as tar:
            self.assertEqual(tar.getnames(), ["webui.db"])

    def test_floor_from_a_bare_sqlite3_dump(self):
        src, dump = sqlite3.connect(self.db), sqlite3.connect(f"{self.dest}/open-webui-20200101-000000.sqlite3")
        src.backup(dump)
        dump.execute("PRAGMA journal_mode=DELETE")
        dump.close()
        src.close()
        before = self.snapshot()
        self.fill(chats=0)
        r = self.run_backup()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("open-webui-20200101-000000.sqlite3", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_table_added_after_the_kept_archive(self):
        self.seed(1)
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE tag (id INTEGER PRIMARY KEY)")
        con.close()
        r = self.run_backup(tables="chat,user,tag")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 2)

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

    def test_counts(self):
        r = subprocess.run([sys.executable, "-I", SCRIPT, "counts", self.db], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "{'chat': 10, 'config': 1, 'user': 0}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
