#!/usr/bin/env python3
"""sqlite-backup against fixture databases only: refusal of an empty source, rotation, archive and restore."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest

SCRIPT = sys.argv[1]
sys.argv = [sys.argv[0]]


def run(*args):
    return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True)


class SqliteBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.dest = self.root / "dest"
        self.dest.mkdir()
        self.db = self.root / "data" / "app.db"
        self.db.parent.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def make_db(self, rows, wal=True):
        con = sqlite3.connect(self.db)
        if wal:
            con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE chat (id INTEGER)")
        con.execute('CREATE TABLE "user" (id INTEGER)')
        con.execute("CREATE TABLE extra (id INTEGER)")
        con.executemany("INSERT INTO chat VALUES (?)", [(i,) for i in range(rows)])
        con.execute("INSERT INTO extra VALUES (1)")
        con.commit()
        con.close()

    def kept(self, ext="sqlite3"):
        return sorted(p.name for p in self.dest.glob(f"app-*.{ext}"))

    def seed(self, n, ext="sqlite3"):
        for i in range(n):
            (self.dest / f"app-2020010{i}-000000.{ext}").write_bytes(b"good")
        return self.kept(ext)

    def test_empty_source_refused_and_every_kept_copy_stays(self):
        self.make_db(rows=0)
        before = self.seed(7)
        result = run("backup", str(self.db), "chat,user", str(self.dest), "app")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("refusing to rotate", result.stderr)
        self.assertEqual(self.kept(), before)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), before)

    def test_empty_source_with_files_refused(self):
        self.make_db(rows=0)
        before = self.seed(7, "tar.gz")
        result = run("backup", str(self.db), "chat,user", str(self.dest), "app", str(self.db.parent / "uploads"))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), before)

    def test_rotation_keeps_the_newest_seven(self):
        self.make_db(rows=3)
        seeded = self.seed(8)
        (self.dest / "app-20200101-000000.sqlite3.partial").write_bytes(b"stale")
        (self.dest / "other-20200101-000000.sqlite3").write_bytes(b"other job")
        result = run("backup", str(self.db), "chat,user", str(self.dest), "app")
        self.assertEqual(result.returncode, 0, result.stderr)
        kept = self.kept()
        self.assertEqual(len(kept), 7)
        self.assertEqual(kept[:6], seeded[2:])
        new = self.dest / kept[-1]
        self.assertNotIn(new.name, seeded)
        con = sqlite3.connect(f"file:{new}?mode=ro", uri=True)
        self.assertEqual(con.execute("SELECT count(*) FROM chat").fetchone()[0], 3)
        self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        con.close()
        self.assertEqual(
            sorted(p.name for p in self.dest.iterdir()), sorted([*kept, "other-20200101-000000.sqlite3"]))

    def test_archive_holds_the_database_and_the_listed_files(self):
        self.make_db(rows=2)
        uploads = self.db.parent / "uploads"
        (uploads / "sub").mkdir(parents=True)
        (uploads / "a.txt").write_text("a")
        (uploads / "sub" / "b.txt").write_text("b")
        result = run("backup", str(self.db), "chat,user", str(self.dest), "app", str(uploads))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("files=2", result.stdout)
        [archive] = self.kept("tar.gz")
        with tarfile.open(self.dest / archive) as tar:
            names = set(tar.getnames())
        self.assertEqual(names, {"app.db", "uploads", "uploads/a.txt", "uploads/sub/b.txt"})

    def test_archive_without_the_files_directory(self):
        self.make_db(rows=1, wal=False)
        result = run("backup", str(self.db), "chat", str(self.dest), "app", str(self.db.parent / "uploads"))
        self.assertEqual(result.returncode, 0, result.stderr)
        [archive] = self.kept("tar.gz")
        with tarfile.open(self.dest / archive) as tar:
            self.assertEqual(tar.getnames(), ["app.db"])

    def test_missing_table_refused(self):
        self.make_db(rows=1)
        before = self.seed(3)
        result = run("backup", str(self.db), "chat,ledger", str(self.dest), "app")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no table ledger", result.stderr)
        self.assertEqual(self.kept(), before)

    def test_counts(self):
        self.make_db(rows=4)
        result = run("counts", str(self.db), "chat")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "{'chat': 4, 'extra': 1, 'user': 0}")

    def test_odd_arguments_rejected(self):
        self.make_db(rows=1)
        for args in (
            ["backup", str(self.db), ",", str(self.dest), "app"],
            ["backup", str(self.db), "chat", str(self.dest), "../app"],
            ["backup", str(self.db), "chat", str(self.dest), ""],
            ["backup", str(self.db), "chat"],
            ["nothing"],
        ):
            with self.subTest(args=args):
                self.assertEqual(run(*args).returncode, 2)
        self.assertEqual(os.listdir(self.dest), [])


if __name__ == "__main__":
    unittest.main()
