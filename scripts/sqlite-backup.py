"""Nightly backup of one SQLite database, and optionally one directory beside it, with a restore check.

usage: sqlite-backup counts DB TABLES
       sqlite-backup backup DB TABLES DEST NAME [FILES]

TABLES is a comma-separated list the database must hold. `counts` prints what `backup` compares: the rows of every
table. `backup` copies DB with SQLite's online backup API inside the read transaction its counts come from, refuses
(exit 1, every kept copy left in place) when the TABLES hold no row at all, restores the copy into scratch and
compares it with the source; only then does DEST/NAME-<stamp> get its final name and the oldest beyond KEEP go.
Without FILES the copy is NAME-<stamp>.sqlite3; with it, NAME-<stamp>.tar.gz holding the database as the source's
file name and FILES as its directory name, the restored file list compared with the archived one.
"""
import argparse
import glob
import os
import sqlite3
import tarfile
import tempfile
import time

KEEP = 7


def table_counts(con: sqlite3.Connection, what: str, required: list[str]) -> dict[str, int]:
    check = con.execute("PRAGMA integrity_check").fetchone()[0]
    if check != "ok":
        raise SystemExit(f"integrity_check on {what}: {check}")
    tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    missing = sorted(set(required) - set(tables))
    if missing:
        raise SystemExit(f"{what} has no table {', '.join(missing)}: not the expected database")
    return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}


def read_back(path: str, required: list[str]) -> dict[str, int]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return table_counts(con, path, required)
    finally:
        con.close()


def file_list(root: str) -> list[str]:
    return sorted(
        os.path.relpath(os.path.join(top, f), root) for top, _, files in os.walk(root) for f in files
    )


def copy_db(db: str, copy: str, required: list[str]) -> dict[str, int]:
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True, isolation_level=None)
    try:
        src.execute("BEGIN")
        before = table_counts(src, db, required)
        if not any(before[t] for t in required):
            raise SystemExit(f"{db}: {', '.join(required)} hold no row; refusing to rotate the kept copies")
        dst = sqlite3.connect(copy)
        src.backup(dst)
        # a WAL copy would leave -wal and -shm files beside each dump, which pruning never removes
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.close()
        src.execute("COMMIT")
    finally:
        src.close()
    return before


def backup(db: str, required: list[str], dest: str, name: str, files: str | None, scratch: str) -> None:
    for stale in glob.glob(f"{dest}/{name}-*.partial"):
        os.remove(stale)
    ext = "tar.gz" if files else "sqlite3"
    out = f"{dest}/{name}-{time.strftime('%Y%m%d-%H%M%S')}.{ext}"
    copy = f"{scratch}/{os.path.basename(db)}" if files else out + ".partial"
    before = copy_db(db, copy, required)
    sent = file_list(files) if files else []
    print("source:", before, f"files={len(sent)}")

    restore = f"{scratch}/restore"
    if files:
        sub = os.path.basename(files.rstrip("/"))
        with tarfile.open(out + ".partial", "w:gz") as tar:
            tar.add(copy, arcname=os.path.basename(db))
            if os.path.isdir(files):
                tar.add(files, arcname=sub, recursive=False)
            for f in sent:
                tar.add(os.path.join(files, f), arcname=f"{sub}/{f}", recursive=False)
        with tarfile.open(out + ".partial") as tar:
            tar.extractall(restore, filter="data")
        after = read_back(f"{restore}/{os.path.basename(db)}", required)
        got = file_list(f"{restore}/{sub}")
    else:
        dump = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
        back = sqlite3.connect(restore)
        dump.backup(back)
        back.close()
        dump.close()
        after = read_back(restore, required)
        got = []
    if (after, got) != (before, sent):
        raise SystemExit(f"restore differs: {after} {len(got)} files, expected {before} {len(sent)} files")
    print("restored:", after, f"files={len(got)}")

    os.rename(out + ".partial", out)
    print("done:", out, os.path.getsize(out), "bytes")
    kept = sorted(glob.glob(f"{dest}/{name}-*.{ext}"), reverse=True)
    for old in kept[KEEP:]:
        os.remove(old)
    print("retained:", *kept[:KEEP], sep="\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="sqlite-backup", usage=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    counts = sub.add_parser("counts")
    counts.add_argument("db")
    counts.add_argument("tables")
    run = sub.add_parser("backup")
    for arg in ("db", "tables", "dest", "name"):
        run.add_argument(arg)
    run.add_argument("files", nargs="?")
    args = parser.parse_args(argv)
    required = [t for t in args.tables.split(",") if t]
    if not required:
        parser.error("TABLES names no table")
    if args.command == "counts":
        print(read_back(args.db, required))
        return
    if "/" in args.name or not args.name:
        parser.error(f"NAME {args.name!r} must be a plain file-name prefix")
    with tempfile.TemporaryDirectory() as scratch:
        backup(args.db, required, args.dest, args.name, args.files, scratch)


if __name__ == "__main__":
    main()
