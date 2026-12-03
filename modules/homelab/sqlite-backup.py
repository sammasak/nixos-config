"""A restore-checked tar.gz backup of a SQLite database and its directories: docs/adr/0045-sqlite-backup-floor.md"""
import argparse
import glob
import os
import sqlite3
import tarfile
import tempfile
import time

KEEP = 7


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


def floors(dest, name, member, floor_tables, bases, scratch):
    best = {"rows": (0, None), **{base: (0, None) for base in bases}}
    for path in archives(dest, name):
        try:
            with tarfile.open(path) as tar:
                files = [m.name for m in tar.getmembers() if m.isfile() or m.islnk()]
                tar.extract(member, f"{scratch}/kept", filter="data")
        except (tarfile.TarError, KeyError, OSError) as e:
            raise SystemExit(
                f"refusing: kept archive {path} is unreadable ({e!r}); every archive is kept. Move it out of {dest} "
                "and run again."
            ) from e
        counts = read_back(f"{scratch}/kept/{member}", [], what=path)
        os.remove(f"{scratch}/kept/{member}")
        seen = {"rows": sum(counts.get(t, 0) for t in floor_tables)}
        seen.update({base: sum(f.startswith(f"{base}/") for f in files) for base in bases})
        best.update({k: (n, path) for k, n in seen.items() if n > best[k][0]})
    return best


def files_under(root, prefix):
    return sorted(
        f"{prefix}/{os.path.relpath(os.path.join(d, f), root)}" for d, _, fs in os.walk(root) for f in fs
    )


def refuse(what, n, floor, dest, name):
    count, path = floor
    if n * 2 < count:
        raise SystemExit(
            f"refusing: {n} {what}, under half the {count} of {path}; every archive is kept. If the shrink is "
            f"intended, move the {name}-* archives out of {dest} and run again."
        )


def backup(name, tables, floor_tables, dirs, db, dest, scratch):
    member = os.path.basename(db)
    bases = [os.path.basename(d.rstrip("/")) for d in dirs]
    if len(set(bases + [member])) != len(bases) + 1:
        raise SystemExit(f"archive members collide: {member} {' '.join(bases)}")
    absent = [d for d in dirs if not os.path.isdir(d)]
    if absent:
        raise SystemExit(f"refusing: {' '.join(absent)} is not a directory; every archive is kept.")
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

    floor = floors(dest, name, member, floor_tables, bases, scratch)
    refuse(f"rows in {','.join(floor_tables)}", sum(before[t] for t in floor_tables), floor["rows"], dest, name)
    for d, base in zip(dirs, bases, strict=True):
        refuse(f"files in {d}", len(files_under(d, base)), floor[base], dest, name)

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
    held = {path for _, path in floor.values()}
    retained = kept[:KEEP] + [k for k in kept[KEEP:] if k in held]
    for old in set(kept) - set(retained):
        os.remove(old)
    print("retained:", *retained, sep="\n")


def main():
    parser = argparse.ArgumentParser(prog="sqlite-backup", description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--tables", required=True, type=lambda s: [t for t in s.split(",") if t] or parser.error("--tables names no table"))
    parser.add_argument("--floor-tables", type=lambda s: [t for t in s.split(",") if t])
    parser.add_argument("--dir", action="append", default=[], dest="dirs")
    parser.add_argument("db")
    parser.add_argument("dest")
    args = parser.parse_args()
    if args.floor_tables is not None:
        if not args.floor_tables:
            parser.error("--floor-tables names no table")
        unknown = set(args.floor_tables) - set(args.tables)
        if unknown:
            parser.error(f"--floor-tables names tables absent from --tables: {','.join(sorted(unknown))}")
    with tempfile.TemporaryDirectory() as scratch:
        backup(
            args.name,
            args.tables,
            args.tables if args.floor_tables is None else args.floor_tables,
            args.dirs,
            args.db,
            args.dest,
            scratch,
        )


if __name__ == "__main__":
    main()
