#!/usr/bin/env python3
"""asus's rgb-off unit (hosts/asus-b460m/configuration.nix) as evaluated: its ExecStop, ignored on failure and bounded
by TimeoutStopSec=20, sets every device OpenRGB 1.0 detects on asus to 000000 in a mode that device's controller has,
selecting each by name. Its script, run against a stub openrgb, sets them all in one run; an absent device is dropped
and the rest run again (one more run per absent device); any other failure is not retried. Each device gets its own
line, set (the Commander Core's saying it reverts on exit), refused, not found or not set, and any failure exits 1."""
import os
import pathlib
import re
import shlex
import subprocess
import tempfile

import json
import sys

from gate_probe import check, finish

# the devices OpenRGB 1.0 detects on asus, and per controller the modes that take a fixed
# colour (ENESMBus Static and Direct; CorsairDRAM Custom, Direct only from protocol 4, so not counted on;
# GigabyteRGBFusionGPU Direct; CorsairCommanderCore Direct, its only mode)
DETECTED = {
    "Corsair Vengeance RGB Pro DDR4": {"custom"},
    "Gigabyte GeForce RTX 3070 Gaming OC LHR V3": {"direct"},
    "Corsair Commander Core": {"direct"},
    "ASUS TUF GAMING B460M-PLUS": {"static", "direct"},
}
DETECTED_LIST = ["Corsair Vengeance RGB Pro DDR4", "Corsair Vengeance RGB Pro DDR4",
                 "Gigabyte GeForce RTX 3070 Gaming OC LHR V3", "Corsair Commander Core", "ASUS TUF GAMING B460M-PLUS"]

P = json.loads(pathlib.Path(sys.argv[1]).read_text())
unit = P["unit"]
lines = dict(l.split("=", 1) for l in unit.splitlines() if "=" in l and not l.startswith("["))
stop = lines.get("ExecStop", "")
check(stop.startswith("-"), f"a failed ExecStop does not fail the unit or the poweroff ({stop[:80]})")
check(lines.get("TimeoutStopSec") == "20", f"the stop is bounded at 20 s (TimeoutStopSec {lines.get('TimeoutStopSec')})")
check(P["stop"] == stop, "the evaluated ExecStop is the unit's")
argv = shlex.split(stop.lstrip("-"))
script, args = argv[0], argv[1:]
groups = [args[i:i + 6] for i in range(0, len(args), 6)]
shaped = bool(groups) and all(len(g) == 6 and g[0] == "-d" and g[2] == "--mode" and g[4] == "--color" for g in groups)
check(shaped, f"ExecStop passes -d NAME --mode MODE --color RRGGBB groups ({args})")
groups = [(g[1], g[3], g[5]) for g in groups] if shaped else []
for name in DETECTED_LIST:
    hits = [(m, c) for sel, m, c in groups if len(sel) > 1 and sel.lower() in name.lower()]
    check(len(hits) == 1 and hits[0][0].lower() in DETECTED[name] and hits[0][1] == "000000",
          f"{name}: selected once by name, set to 000000 in a mode it has ({hits})")
for sel, _, _ in groups:
    check(any(sel.lower() in n.lower() for n in DETECTED_LIST), f"-d {sel!r} matches a device asus has")

# a stub openrgb as OpenRGB 1.0's CLI behaves: the first -d matching no device aborts the run before it sets anything
# (exit(-1), 255); a mode a device lacks prints an error and the run goes on (exit 0); STUB_CRASH another failure
STUB = r'''import os, sys
present = [n for n in os.environ["STUB_DEVICES"].split("|") if n]
bad = os.environ.get("STUB_NO_MODE", "")
with open(os.environ["STUB_CALLS"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
a = sys.argv[1:]
sel = [(a[i + 1], a[i + 3]) for i, x in enumerate(a) if x == "-d"]
for s, _ in sel:
    if not any(s.lower() in n.lower() for n in present):
        print(f'Error: Cannot find device "{s}"')
        sys.exit(255)
for s, m in sel:
    for n in present:
        if s.lower() in n.lower() and n == bad:
            print(f"Error: Mode '{m}' not available for device '{n}'")
if os.environ.get("STUB_CRASH"):
    sys.exit(134)
'''


def run(present, no_mode="", crash="", argv=None):
    with tempfile.TemporaryDirectory() as tmp:
        stub = pathlib.Path(tmp, "openrgb")
        stub.write_text(f"#!{sys.executable}\n" + STUB)
        stub.chmod(0o755)
        calls = pathlib.Path(tmp, "calls")
        calls.touch()
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "STATE_DIRECTORY": tmp,
               "STUB_DEVICES": "|".join(present), "STUB_CALLS": str(calls), "STUB_NO_MODE": no_mode, "STUB_CRASH": crash}
        p = subprocess.run(["bash", script, *(args if argv is None else argv)], env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, calls.read_text().splitlines()


def shown(ok, what, out):
    check(ok, what if ok else f"{what}\n{out}")


def said(out, name, what):
    return re.search(rf"^rgb-off: {re.escape(name)}: {what}", out, re.M) is not None


GPU, CC = "Gigabyte GeForce RTX 3070 Gaming OC LHR V3", "Corsair Commander Core"
NOTE = ", until openrgb exits: back to its hardware effect then"
if shaped and os.path.exists(script):
    def all_set(out, skip=()):
        return all(said(out, s, f"set mode {re.escape(m)}, color 000000" + (re.escape(NOTE) if s == CC else "") + "$")
                   for s, m, _ in groups if s not in skip)

    rc, out, calls = run(DETECTED_LIST)
    shown(rc == 0 and len(calls) == 1 and all_set(out),
          f"all present: one openrgb run, a set line per device (the Commander Core's saying it reverts on exit), exit 0 "
          f"(exit {rc}, {len(calls)} runs)", out)

    rc, out, calls = run([n for n in DETECTED_LIST if n != CC])
    shown(rc == 1 and len(calls) == 2 and said(out, CC, "not found, openrgb exited 255") and all_set(out, {CC}),
          f"Commander Core absent: dropped, the others set in a second run, its absence logged, exit 1 "
          f"(exit {rc}, {len(calls)} runs)", out)

    rc, out, calls = run([n for n in DETECTED_LIST if n not in (CC, GPU)])
    shown(rc == 1 and len(calls) == 3 and said(out, CC, "not found") and said(out, GPU, "not found")
          and all_set(out, {CC, GPU}),
          f"two absent: one more run for each, never one run per device (exit {rc}, {len(calls)} runs)", out)

    rc, out, _ = run(DETECTED_LIST, no_mode=GPU)
    shown(rc == 1 and said(out, GPU, "mode Direct refused: Error: Mode") and all_set(out, {GPU}),
          f"a refused mode is logged against its device, not as set, and exits 1 (exit {rc})", out)

    rc, out, calls = run([n for n in DETECTED_LIST if n != CC], no_mode=GPU)
    shown(rc == 1 and len(calls) == 2 and said(out, GPU, "mode Direct refused") and said(out, CC, "not found")
          and all_set(out, {CC, GPU}),
          f"a refused mode after an absent device's rerun is still logged against its device (exit {rc})", out)

    rc, out, calls = run(DETECTED_LIST, crash="1")
    shown(rc == 1 and len(calls) == 1 and all(said(out, s, "not set, openrgb exited 134$") for s, _, _ in groups),
          f"any other openrgb failure is not retried: each device logged not set, exit 1 (exit {rc}, {len(calls)} runs)", out)

    rc, out, calls = run(DETECTED_LIST, argv=args[:-1])
    shown(rc == 2 and calls == [] and "arguments are not -d NAME --mode MODE --color RRGGBB groups" in out,
          f"arguments not in groups of six: refused before openrgb runs, exit 2 (exit {rc})", out)
else:
    check(False, f"ExecStop runs a script taking the device groups ({script})")

finish()
