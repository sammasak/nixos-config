#!/usr/bin/env python3
"""asus's rgb-off unit (hosts/asus-b460m/configuration.nix) as evaluated: its ExecStop, ignored on failure and bounded
by TimeoutStopSec=20, sets every device OpenRGB 1.0 detects on asus to 000000 in a mode that device's controller has,
selecting each by name. Its script, run against a stub openrgb, sets them all in one run; when one device is absent it
sets the others one by one; a missing device or a refused mode gets its own line and exit 1."""
import os
import pathlib
import re
import shlex
import subprocess
import tempfile

import gate_probe
from gate_probe import check, finish

# what OpenRGB 1.0 detected on asus (the rgb-off journal of 30 Nov), and per controller the modes that take a fixed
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

unit = gate_probe.section("rgb-off")["unit"]
lines = dict(l.split("=", 1) for l in unit.splitlines() if "=" in l and not l.startswith("["))
stop = lines.get("ExecStop", "")
check(stop.startswith("-"), f"a failed ExecStop does not fail the unit or the poweroff ({stop[:80]})")
check(lines.get("TimeoutStopSec") == "20", f"the stop is bounded at 20 s (TimeoutStopSec {lines.get('TimeoutStopSec')})")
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

# a stub openrgb as OpenRGB 1.0's CLI behaves: a -d matching no device aborts the run before it sets anything (exit 1);
# a mode a device lacks prints an error and the run goes on (exit 0)
STUB = r'''#!/usr/bin/env python3
import os, sys
present = [n for n in os.environ["STUB_DEVICES"].split("|") if n]
bad = os.environ.get("STUB_NO_MODE", "")
with open(os.environ["STUB_CALLS"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
a = sys.argv[1:]
sel = [(a[i + 1], a[i + 3]) for i, x in enumerate(a) if x == "-d"]
for s, _ in sel:
    if not any(s.lower() in n.lower() for n in present):
        print(f'Error: Cannot find device "{s}"')
        sys.exit(1)
for s, m in sel:
    for n in present:
        if s.lower() in n.lower() and n == bad:
            print(f"Error: Mode '{m}' not available for device '{n}'")
'''


def run(present, no_mode=""):
    with tempfile.TemporaryDirectory() as tmp:
        stub = pathlib.Path(tmp, "openrgb")
        stub.write_text(STUB)
        stub.chmod(0o755)
        calls = pathlib.Path(tmp, "calls")
        calls.touch()
        env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "STATE_DIRECTORY": tmp,
               "STUB_DEVICES": "|".join(present), "STUB_CALLS": str(calls), "STUB_NO_MODE": no_mode}
        p = subprocess.run(["bash", script, *args], env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, calls.read_text().splitlines()


def shown(ok, what, out):
    check(ok, what if ok else f"{what}\n{out}")


def said(out, name, what):
    return re.search(rf"^rgb-off: {re.escape(name)}: {what}", out, re.M) is not None


if shaped and os.path.exists(script):
    rc, out, calls = run(DETECTED_LIST)
    shown(rc == 0 and len(calls) == 1 and all(said(out, s, f"set mode {re.escape(m)}, color 000000") for s, m, _ in groups),
          f"all present: one openrgb run, a set line per device, exit 0 (exit {rc}, {len(calls)} runs)", out)

    rc, out, calls = run([n for n in DETECTED_LIST if n != "Corsair Commander Core"])
    rest = [(s, m) for s, m, _ in groups if s != "Corsair Commander Core"]
    shown(rc == 1 and len(calls) == 1 + len(groups)
          and said(out, "Corsair Commander Core", "not set, openrgb exited 1")
          and all(said(out, s, f"set mode {re.escape(m)}, color 000000") for s, m in rest),
          f"Commander Core absent: the others still set one by one, its failure logged, exit 1 (exit {rc}, {len(calls)} runs)", out)

    rc, out, _ = run(DETECTED_LIST, no_mode="Gigabyte GeForce RTX 3070 Gaming OC LHR V3")
    shown(rc == 1 and said(out, "Gigabyte GeForce RTX 3070 Gaming OC LHR V3", "mode Direct refused: Error: Mode")
          and said(out, "ASUS TUF GAMING B460M-PLUS", "set mode Static"),
          f"a refused mode is logged against its device, not as set, and exits 1 (exit {rc})", out)
else:
    check(False, f"ExecStop runs a script taking the device groups ({script})")

finish()
