# 0045: A SQLite backup is held to the largest kept archive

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

- the copy's rows in the `--tables` tables are under half the most any kept archive holds in them;
- a `--dir` is absent or not a directory, on the first run as on any other;
- a `--dir` holds under half the files the kept archive with the most of them holds under its name.

Then it archives the copy and each directory (refusing a symlink in one) as `<name>-<time>.tar.gz.partial`, restores
it into scratch and compares tables, rows and files with what went in. Only then does the archive get its final name
and the archives beyond the newest 7 go. A refusal or a mismatch exits non-zero and removes no archive; a symlink or
a mismatch leaves its `.partial`, which the next run deletes.

Bare `<name>-*.sqlite3` dumps from the scripts the tool replaced are neither a floor nor rotated: kept forever, they
would hold the floor to their rows. Deleting them on acer is the owner's.

The unit opens the database's directory read-write: SQLite cannot open a WAL database read-only once its service has
shut down cleanly. A unit running as root keeps `CAP_DAC_OVERRIDE` and `CAP_DAC_READ_SEARCH` only, to read and open a
service's state owned by another user; any other user keeps no capability. The system call filter is
`@system-service` without `@privileged` and `@resources`, failing with EPERM: tarfile's ownership reset as root is
then a non-fatal error.

## Consequence

A shrink to under half of what any kept archive holds, in rows or in a directory's files, fails the unit every night
until the owner moves the `<name>-*` archives out of the backup directory; the message names the archive that set
the floor. A shrink of half or less a night is caught within 7 nights instead of rotating out every larger copy.

Each run reads every kept archive: up to 7 decompressions of the database a night.

A service that has not yet created a declared directory fails its backup until it does.
