#!/usr/bin/env python3
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import prom_textfile

FAILED = False


def check(name: str, got: object, want: object) -> None:
    global FAILED
    if got != want:
        FAILED = True
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def attempt(f: Callable[[], object]) -> object:
    try:
        return f()
    except Exception as e:
        return f"raised {type(e).__name__}"


check("a label escapes backslash, quote and newline, in that order",
      prom_textfile.label('a\\b"c\nd'), 'a\\\\b\\"c\\nd')
check("a plain label is unchanged", prom_textfile.label("dev1:p2"), "dev1:p2")
os.umask(0o077)
with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    out = root / "x.prom"
    prom_textfile.write(str(out), "a 1\n")
    check("the text is written as given", out.read_bytes(), b"a 1\n")
    check("the file is 0644 whatever the umask", oct(out.stat().st_mode & 0o777), "0o644")
    prom_textfile.write(str(out), "é 2\n")
    check("a second write replaces the first, as UTF-8", out.read_bytes(), "é 2\n".encode())
    other = root / "other"
    other.mkdir()
    with mock.patch.object(tempfile, "tempdir", str(other)), mock.patch.object(os, "replace", wraps=os.replace) as spy:
        prom_textfile.write(str(out), "é 2\n")
    other.rmdir()
    check("the temp file sits beside the target, not in TMPDIR, so the rename stays on one filesystem",
          [(os.path.dirname(a[0]), a[1]) for a, _ in spy.call_args_list], [(str(root), str(out))])
    prom_textfile.write(str(root / "private"), "p\n", mode=0o600)
    check("a given mode is the file's mode", oct((root / "private").stat().st_mode & 0o777), "0o600")
    os.chdir(root)
    prom_textfile.write("rel.prom", "r 1\n")
    check("a relative path is written beside the working directory", (root / "rel.prom").read_text(), "r 1\n")
    blocked = root / "blocked.prom"
    blocked.mkdir()
    check("a write over a directory raises", attempt(lambda: prom_textfile.write(str(blocked), "x")),
          "raised IsADirectoryError")
    check("a failed text raises", attempt(lambda: prom_textfile.write(str(out), "\ud800")), "raised UnicodeEncodeError")
    check("the failed text left the old file", out.read_bytes(), "é 2\n".encode())
    check("no temp file left behind", sorted(p.name for p in root.iterdir()),
          ["blocked.prom", "private", "rel.prom", "x.prom"])
sys.exit(1 if FAILED else 0)
