#!/usr/bin/env python3
"""The platform records (pkgs/platform-record, nixos-config#467): every kind a writer here or pi-offload uses is one the
journal collector ships (modules/homelab/journal-collector.nix's platformKinds), the nixos:qa gate record carries its
lock wait, and the writer sends the line as given to the journal once as SYSLOG_IDENTIFIER platform-<kind>, refuses a
malformed kind, and never fails its caller when the journal refuses the line, except under
PLATFORM_RECORD_REQUIRE_JOURNAL=1. A stub systemd-cat on PATH stands in for the journal."""
import os
import pathlib
import re
import subprocess
import sys
import tempfile

from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent
WRITER = ROOT / "pkgs/platform-record/platform_record.py"
CALLERS = ["devenv.nix", "Justfile"]

# the callers' kinds: a shell call in devenv.nix or the Justfile, gate_defer.py's, and the Python writers in pkgs/
WRITE = re.compile(r"(?:platform_record\.py|getExe (?:record|platformRecord)\}|\$recorder)\"? ([a-z-]+)")
writers = {k for c in CALLERS for k in WRITE.findall((ROOT / c).read_text())}
check({"gate", "gate-step", "instructions", "coverage"} <= writers, f"devenv.nix's and the Justfile's calls are read ({sorted(writers)})")
check('[record, "gate-step",' in (ROOT / "scripts/gate_defer.py").read_text(), "gate_defer.py writes gate-step records")
py_kinds = {k for f in sorted((ROOT / "pkgs").glob("*/*.py"))
            for k in re.findall(r'(?:record\((?:owner|None), |platform[-_]record(?:\.py)?", )"([a-z-]+)"', f.read_text())}
collector = re.search(r"platformKinds = \[(.*?)\];", (ROOT / "modules/homelab/journal-collector.nix").read_text(), re.S)
shipped = set(re.findall(r'"([a-z-]+)"', collector[1])) if collector else set()
outside = {(ROOT / "scripts/fixtures/pi-offload-record.txt").read_text().split()[0]}
check({"gate", "gate-step", "deploy"} <= py_kinds and writers | py_kinds | outside <= shipped,
      f"every kind a writer here or pi-offload uses is in the journal collector's platformKinds, which ships nothing "
      f"else as a record (missing: {sorted((writers | py_kinds | outside) - shipped)}, python writers {sorted(py_kinds)})")

# the gate record carries its wait for the heavy-work lock apart from its run time (devenv.nix's heavyLane exports it);
# unknown, never 0, when no lane of ours measured it (NIXOS_QA_LOCKED set by a caller, or no lock file)
qa_gate = [line for line in (ROOT / "devenv.nix").read_text().splitlines()
           if "${lib.getExe record} gate gate=nixos-qa " in line]
check(len(qa_gate) == 1 and 'wait_seconds="\'\'${HEAVY_LOCK_WAIT_SECONDS:-unknown}"' in qa_gate[0],
      f"the nixos:qa gate record has wait_seconds from HEAVY_LOCK_WAIT_SECONDS, unknown by default ({qa_gate})")

STUB = """#!/bin/sh
[ -n "$JOURNAL_FAIL" ] && exit 1
printf '%s\\t' "$@" >> "$JOURNAL_LOG"
printf '\\t' >> "$JOURNAL_LOG"
cat >> "$JOURNAL_LOG"
"""


def record(tmp, bin_dir, *argv, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLATFORM_RECORD")}
    env.update(PATH=str(bin_dir), JOURNAL_LOG=str(tmp / "journal"), **extra)
    out = subprocess.run([sys.executable, str(WRITER), *argv], env=env, capture_output=True, text=True)
    return out.returncode, out.stderr


def journal(tmp):
    """(argv, line) of each systemd-cat call the stub saw."""
    p = tmp / "journal"
    calls = p.read_text().splitlines() if p.exists() else []
    return [(tuple(c.split("\t\t", 1)[0].split("\t")), c.split("\t\t", 1)[1]) for c in calls]


with tempfile.TemporaryDirectory() as t:
    tmp, bins = pathlib.Path(t), pathlib.Path(t) / "bin"
    bins.mkdir()
    (bins / "systemd-cat").write_text(STUB)
    (bins / "systemd-cat").chmod(0o755)
    (bins / "cat").symlink_to(next(pathlib.Path(d) / "cat" for d in os.environ["PATH"].split(":")
                                   if (pathlib.Path(d) / "cat").exists()))
    offload = (ROOT / "scripts/fixtures/pi-offload-record.txt").read_text().split()
    rc, err = record(tmp, bins, "deploy", "node=acer-swift", "result=ok", "seconds=12")
    rc2, _ = record(tmp, bins, *offload)
    check(rc == rc2 == 0 and err == "" and journal(tmp) == [
              (("--identifier=platform-deploy", "--level-prefix=false"), "node=acer-swift result=ok seconds=12"),
              (("--identifier=platform-offload", "--level-prefix=false"), " ".join(offload[1:]))],
          f"a record goes to the journal once, as platform-<kind> with no level prefix, the line the fields as given, "
          f"and exits 0; so does pi-offload's ({rc}, {rc2}, {err.strip()}, {journal(tmp)})")
    rcs = [record(tmp, bins, *argv)[0] for argv in ([], ["Deploy", "x=1"], ["deploy x", "y=1"], ["-n", "x=1"])]
    check(rcs == [2, 2, 2, 2] and len(journal(tmp)) == 2, f"no kind, or one not lower-case letters and dashes, exits 2 "
          f"and records nothing ({rcs})")
    for why, extra, bin_dir, want in (("a journal that refuses it", {"JOURNAL_FAIL": "1"}, bins, 0),
                                      ("no systemd-cat at all", {}, tmp, 0),
                                      ("a refused record under PLATFORM_RECORD_REQUIRE_JOURNAL=1 (deploy-due)",
                                       {"JOURNAL_FAIL": "1", "PLATFORM_RECORD_REQUIRE_JOURNAL": "1"}, bins, 1),
                                      ("no systemd-cat under PLATFORM_RECORD_REQUIRE_JOURNAL=1",
                                       {"PLATFORM_RECORD_REQUIRE_JOURNAL": "1"}, tmp, 1)):
        rc, err = record(tmp, bin_dir, "gate", "result=fail", **extra)
        check(rc == want and "the journal did not take the gate record" in err,
              f"{why}: the caller exits {want} and is told ({rc}, {err.strip()})")

finish()
