"""Back up a SQLite database, with any directories beside it, as a restore-checked tar.gz archive.

usage: sqlite-backup counts DB
       sqlite-backup backup --name NAME --tables T[,T...] [--dir DIR]... DB DEST

`counts` prints the rows of every table. `backup` copies DB with SQLite's online backup API (never a file copy of a
live database), refuses when the copy lacks a --tables table or holds under half the --tables rows of the newest
archive in DEST (an emptied database must not rotate the good archives away), archives the copy and each DIR,
restores the archive into scratch and compares tables, rows and files with what went in. Only then does
DEST/NAME-<time>.tar.gz get its final name and the oldest archives beyond the newest KEEP go. A refusal or a
mismatch exits non-zero and removes nothing.
"""
import argparse
import glob
import os
import sqlite3
import tarfile
import tempfile
import time

KEEP = 7


def read_back(path, tables):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        check = con.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise SystemExit(f"integrity_check on {path}: {check}")
        names = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        missing = sorted(set(tables) - set(names))
        if missing:
            raise SystemExit(f"{path} has no table {', '.join(missing)}: not the expected database")
        return {t: con.execute('SELECT count(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0] for t in names}
    finally:
        con.close()


def archives(dest, name):
    return sorted(glob.glob(f"{dest}/{name}-*.tar.gz"), reverse=True)


def files_under(root, prefix):
    return sorted(
        f"{prefix}/{os.path.relpath(os.path.join(d, f), root)}" for d, _, fs in os.walk(root) for f in fs
    )


def backup(name, tables, dirs, db, dest, scratch):
    member = os.path.basename(db)
    bases = [os.path.basename(d.rstrip("/")) for d in dirs]
    if len(set(bases + [member])) != len(bases) + 1:
        raise SystemExit(f"archive members collide: {member} {' '.join(bases)}")
    for stale in glob.glob(f"{dest}/*.partial"):
        os.remove(stale)

    copy = f"{scratch}/copy/{member}"
    os.makedirs(os.path.dirname(copy))
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    dst.execute("PRAGMA journal_mode=DELETE")
    dst.close()
    src.close()
    before = read_back(copy, tables)
    print("source:", before)

    kept = archives(dest, name)
    if kept:
        with tarfile.open(kept[0]) as tar:
            tar.extract(member, f"{scratch}/kept", filter="data")
        floor = sum(read_back(f"{scratch}/kept/{member}", tables)[t] for t in tables)
        rows = sum(before[t] for t in tables)
        if rows * 2 < floor:
            raise SystemExit(
                f"refusing: {rows} rows in {','.join(tables)}, under half the {floor} of {kept[0]}; "
                "every archive is kept"
            )

    sent = []

    def note(info):
        if info.isfile():
            sent.append(info.name)
        return info

    out = f"{dest}/{name}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tarfile.open(out + ".partial", "w:gz") as tar:
        tar.add(copy, arcname=member)
        for d, base in zip(dirs, bases, strict=True):
            if os.path.isdir(d):
                tar.add(d, arcname=base, filter=note)

    restore = f"{scratch}/restore"
    with tarfile.open(out + ".partial") as tar:
        tar.extractall(restore, filter="data")
    after = read_back(f"{restore}/{member}", tables)
    got = sorted(f for base in bases for f in files_under(f"{restore}/{base}", base))
    if (after, got) != (before, sorted(sent)):
        raise SystemExit(f"restore differs: {after} {len(got)} files, expected {before} {len(sent)} files")
    print("restored:", after, f"files={len(got)}")

    os.rename(out + ".partial", out)
    print("done:", out, os.path.getsize(out), "bytes")
    kept = archives(dest, name)
    for old in kept[KEEP:]:
        os.remove(old)
    print("retained:", *kept[:KEEP], sep="\n")


def main():
    parser = argparse.ArgumentParser(prog="sqlite-backup", usage=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("counts").add_argument("db")
    run = sub.add_parser("backup")
    run.add_argument("--name", required=True)
    run.add_argument("--tables", required=True, type=lambda s: [t for t in s.split(",") if t])
    run.add_argument("--dir", action="append", default=[], dest="dirs")
    run.add_argument("db")
    run.add_argument("dest")
    args = parser.parse_args()
    if args.command == "counts":
        print(read_back(args.db, []))
        return
    if not args.tables:
        parser.error("--tables names no table")
    with tempfile.TemporaryDirectory() as scratch:
        backup(args.name, args.tables, args.dirs, args.db, args.dest, scratch)


if __name__ == "__main__":
    main()
