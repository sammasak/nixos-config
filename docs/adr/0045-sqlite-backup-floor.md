# 0045: A SQLite backup is held to its largest archive, which rotation keeps

## Context

`homelab.sqliteBackups.<name>` (modules/homelab/sqlite-backup.nix) runs modules/homelab/sqlite-backup.py nightly
into `/var/lib/<name>-backup` on the service's own disk, so it guards against a bad write or upgrade, not a dead disk.
It keeps the newest 7 archives. The floor that stops an emptied database from rotating the good archives away was
taken from the newest archive only, and covered the listed tables only. The regrade of the unit (#295, comment
7312476083, main 6f7d7807) named three paths that still rotate the last good copy away: an absent directory, a
directory emptied to zero files, and a database that shrinks by less than half each night (SB-1, SB-2).

## Decision

The tool copies the database with SQLite's online backup API, never a file copy of a live database, and checks it
has every `--tables` table. It then opens every kept `<name>-*.tar.gz` archive and refuses when:

- the copy's rows in the `--floor-tables` tables are under half the most any kept archive holds in them (`--tables` still names every required table and defaults the floor to all of them);
- a `--dir` is absent or not a directory, on the first run as on any other;
- a `--dir` holds under half the files the kept archive with the most of them holds under its name.

Then it archives the full database copy and each directory (refusing a symlink in one) as `<name>-<time>.tar.gz.partial`, restores
it into scratch and compares all table row counts and files with what went in. Only then does the archive get its final name
and the archives beyond the newest 7 go, except each archive that set a floor on this run: the one with the most rows
and, per directory, the one with the most files (the newest of equals). Those stay past the 7 until a newer archive
matches or exceeds them, so a floor is a high-water mark, not a 7-night window. A refusal or a mismatch exits non-zero and removes no archive; a symlink or
a mismatch leaves its `.partial`, which the next run deletes.

Bare `<name>-*.sqlite3` dumps from the scripts the tool replaced are neither a floor nor rotated: kept forever, they
would hold the floor to their rows. Deleting them on acer is the owner's.

The unit opens the database's directory read-write: SQLite cannot open a WAL database read-only once its service has
shut down cleanly. A unit running as root keeps `CAP_DAC_OVERRIDE` and `CAP_DAC_READ_SEARCH`, to read and open a service's
state owned by another user, and `CAP_CHOWN` with the `@chown` system calls: SQLite running as root hands a `-wal` or
`-shm` file it creates back to the database's owner, and without it a root-owned `-shm` would lock the service out of
its own database. Any other user keeps no capability. The system call filter is `@system-service` without
`@privileged` and `@resources` (root's `@chown` added back), failing with EPERM.

## Consequence

A shrink to under half of what any kept archive holds, in rows or in a directory's files, fails the unit every night
until the owner moves the `<name>-*` archives out of the backup directory; the message names the archive that set
the floor. Because the archive that set a floor is never rotated, no sequence of nightly shrinks, however small each,
brings the data under half its largest backed-up size without that step: a slow drain is refused once it crosses
half, and the largest copy is still there. A legitimate shrink, a restore of an older and smaller database, or a
renamed directory needs the same step, and nightly backups pause until it is done.

Up to 7 archives plus one per floor are kept, so the backup directory can hold a few more archives than 7.

Each run reads every kept archive: a few decompressions of the database a night. A kept archive that cannot be read
refuses the run and names that archive to move out.

A service that has not yet created a declared directory fails its backup until it does.

A service may set `floorTables` when a required table is expected to expire or be pruned. Those rows remain in the full
database backup and restore comparison, but do not set the shrink floor. `floorTables` must be a subset of `tables`.
