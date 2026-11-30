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

    def run_backup(self, *extra):
        return subprocess.run(
            [sys.executable, "-I", SCRIPT, "backup", "--name", "open-webui", "--tables", "chat,user",
             "--dir", self.uploads, *extra, self.db, self.dest],
            capture_output=True, text=True,
        )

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
            tar.extract("webui.db", f"{self.root}/check", filter="data")
        con = sqlite3.connect(f"{self.root}/check/webui.db")
        self.assertEqual(con.execute("SELECT count(*) FROM chat").fetchone()[0], 5)
        con.close()
        self.assertEqual([n for n in os.listdir(self.dest) if not n.endswith(".tar.gz")], [])

    def test_first_backup_of_an_empty_database_passes(self):
        self.fill(chats=0)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.archives()), 1)

    def test_without_directory(self):
        shutil.rmtree(self.uploads)
        r = self.run_backup()
        self.assertEqual(r.returncode, 0, r.stderr)
        with tarfile.open(f"{self.dest}/{self.archives()[0]}") as tar:
            self.assertEqual(tar.getnames(), ["webui.db"])

    def test_counts(self):
        r = subprocess.run([sys.executable, "-I", SCRIPT, "counts", self.db], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "{'chat': 10, 'config': 1, 'user': 0}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
