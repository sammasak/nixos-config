"""Back up a SQLite database, with any directories beside it, as a restore-checked tar.gz archive.

`counts` prints the rows of every table. `backup` copies DB with SQLite's online backup API (never a file copy of a
live database) and refuses when the copy lacks a --tables table or holds under half the --tables rows of the newest
copy in DEST, a NAME-<time>.tar.gz or a bare NAME-<time>.sqlite3 (an emptied database must not rotate the good
archives away). It then archives the copy and each DIR (refusing a symlink in one), restores the archive into
scratch and compares tables, rows and files with what went in. Only then does DEST/NAME-<time>.tar.gz get its final
name and the tar.gz archives beyond the newest KEEP go. A refusal or a mismatch exits non-zero and removes no
archive; a symlink or a mismatch leaves its .partial, which the next run deletes.
"""
import argparse
import glob
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time

KEEP = 7
USAGE = """
       sqlite-backup counts DB
       sqlite-backup backup --name NAME --tables T[,T...] [--dir DIR]... DB DEST"""


def read_back(path, tables, what=None):
    what = what or path
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        check = con.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise SystemExit(f"integrity_check on {what}: {check}")
        names = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'"))
        missing = sorted(set(tables) - set(names))
        if missing:
            raise SystemExit(f"{what} has no table {', '.join(missing)}: not the expected database")
        return {t: con.execute('SELECT count(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0] for t in names}
    finally:
        con.close()


def archives(dest, name):
    return sorted(glob.glob(f"{dest}/{name}-*.tar.gz"), reverse=True)


def floor_rows(dest, name, member, tables, scratch):
    kept = sorted(archives(dest, name) + glob.glob(f"{dest}/{name}-*.sqlite3"), reverse=True)
    if not kept:
        return None, 0
    path = kept[0]
    os.makedirs(f"{scratch}/kept")
    if path.endswith(".tar.gz"):
        with tarfile.open(path) as tar:
            tar.extract(member, f"{scratch}/kept", filter="data")
    else:
        shutil.copy(path, f"{scratch}/kept/{member}")
    counts = read_back(f"{scratch}/kept/{member}", [], what=path)
    shutil.rmtree(f"{scratch}/kept")
    return path, sum(counts.get(t, 0) for t in tables)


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

    newest, floor = floor_rows(dest, name, member, tables, scratch)
    rows = sum(before[t] for t in tables)
    if rows * 2 < floor:
        raise SystemExit(
            f"refusing: {rows} rows in {','.join(tables)}, under half the {floor} of {newest}; every archive is "
            f"kept. If the shrink is intended, move the {name}-* archives out of {dest} and run again."
        )

    sent = []

    def note(info):
        if info.issym():
            raise SystemExit(f"{info.name} is a symlink: not archived")
        if info.isfile() or info.islnk():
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
    parser = argparse.ArgumentParser(prog="sqlite-backup", usage=USAGE, description=__doc__)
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
