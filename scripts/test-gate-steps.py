"""nixos-qa's `side_by_side` (steps run at once, each printed whole and recorded, the gate failing on any one of them),
taken from devenv.nix as written and run without Nix, with the step outcomes nixos:qa defines before it (stepOutcomes)."""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap

from gate_probe import check, finish

ROOT = pathlib.Path(__file__).resolve().parent.parent


src = (ROOT / "devenv.nix").read_text()


def function(name):
    m = re.search(r"\n( *)" + name + r"\(\) \{\n.*?\n\1\}\n", src, re.S)
    if not m:
        sys.exit(f"FAIL (scripts/test-gate-steps.py): {name}() not found in devenv.nix")
    return textwrap.dedent(m.group(0)).replace("''${", "${")


SIDE = function("side_by_side")
# nixos:qa defines the step outcomes side_by_side records through (step_result, step_done) before any step
outcomes = re.search(r"\n  stepOutcomes = ''\n(.*?)\n  '';\n", src, re.S)
if not outcomes:
    sys.exit("FAIL (scripts/test-gate-steps.py): stepOutcomes not found in devenv.nix")
OUTCOMES = textwrap.dedent(outcomes.group(1)).replace("''${", "${") + "\n"
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    rec, times = t / "records", t / "times"
    stub = t / "record"
    stub.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
    steps = []
    for name, body in (("slow-ok", "sleep 1; echo slow output"), ("fails", "echo the failing output; echo on stderr >&2; exit 3"),
                       ("fast-ok", "echo fast output"), ("killed", "echo before the kill; kill -9 $PPID")):
        f = t / name
        f.write_text(f"#!/usr/bin/env bash\n{body}\n")
        f.chmod(0o755)
        steps += [name, str(f)]
    stub.chmod(0o755)
    script = OUTCOMES + SIDE.replace("${lib.getExe record}", str(stub))
    left = re.findall(r"\$\{lib\.[^}]*\}", script)
    if left:
        sys.exit(f"FAIL (scripts/test-gate-steps.py): side_by_side has Nix interpolations the test does not stub: {left}")
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script + '\nsha=abc mode=manual\nside_by_side "$@"', "qa", *steps],
                       capture_output=True, text=True, env=dict(os.environ, NIXOS_QA_TIMES=str(times)))
    out = r.stdout
    check(r.returncode != 0 and "failed side by side: fails killed" in r.stderr,
          f"seeded: one failing step fails the run and is named ({r.returncode}, {r.stderr.strip()!r})")
    check("== fails: fail\nthe failing output\non stderr" in out, f"its own output is printed whole, stderr included ({out!r})")
    check(out.index("== slow-ok") < out.index("== fails") < out.index("== fast-ok") and "slow output" in out and "fast output" in out,
          "every step's output is printed, in the given order, after all ended")
    lines = times.read_text().splitlines()
    check([l.split()[1] for l in lines] == ["slow-ok", "fails", "fast-ok", "killed"] and all(l.endswith(" s") for l in lines),
          f"each step's seconds go to NIXOS_QA_TIMES ({lines})")
    recs = rec.read_text().splitlines()
    check(len(recs) == 4 and "step=fails" in recs[1] and "result=fail" in recs[1] and "result=pass" in recs[0] and "sha=abc" in recs[2],
          f"each step is recorded with its result ({recs})")
    check("no result written (killed?)" in out and "before the kill" in out and "step=killed seconds=0 result=fail" in recs[3] and "each step's log in" in out,
          f"seeded: a step whose subshell died before writing its result still has its log printed and counts as failed ({recs[3]!r})")
    # all three ran at once: the slow one did not hold back the others' start
    check(int(lines[0].split()[3]) >= 1 and int(lines[2].split()[3]) <= 1, f"the steps ran side by side ({lines})")

finish()
