"""The gate's two step decisions (#502), taken from devenv.nix as written and run without Nix: nixos-flake-check's
`decide` (which check is built, left as unchanged since main, or left to its own host's gate) and nixos-qa's
`side_by_side` (steps run at once, each printed whole and recorded, the gate failing on any one of them; a scheduled
run collects the red ones and goes on), with the step outcomes nixos:qa defines before it (stepOutcomes)."""
import http.server
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import time

from gate_probe import check, finish

import gate_defer

ROOT = pathlib.Path(__file__).resolve().parent.parent


src = (ROOT / "devenv.nix").read_text()


def function(name):
    m = re.search(r"\n( *)" + name + r"\(\) \{\n.*?\n\1\}\n", src, re.S)
    if not m:
        sys.exit(f"FAIL (scripts/test-gate-steps.py): {name}() not found in devenv.nix")
    return textwrap.dedent(m.group(0)).replace("''${", "${")


# the heavy pattern is defined once, as gateHeavy, and interpolated into the flake check and the gpu test's GATE_HEAVY
gate_heavy = re.search(r'\n *gateHeavy = "([^"]*)";\n', src)
heavy = re.search(r"\n *heavy='\$\{gateHeavy\}'\n", src)
if not gate_heavy or not heavy:
    sys.exit("FAIL (scripts/test-gate-steps.py): gateHeavy, or the flake check's heavy='${gateHeavy}', not found in devenv.nix")
check("GATE_HEAVY='${gateHeavy}'" in src and "-cuda" not in src.replace(gate_heavy.group(0), ""),
      "the heavy pattern has one definition (gateHeavy): the flake check and ollama-gpu-test's GATE_HEAVY both read it")
KINDS = json.dumps(json.loads((ROOT / "scripts/flake-output-kinds.json").read_text()), separators=(",", ":"))
sam_block = re.search(r"\n *samExpected = builtins.toJSON \{\n(.*?)\n *\};\n", src, re.S)
if not sam_block:
    sys.exit("FAIL (scripts/test-gate-steps.py): samExpected not found in devenv.nix")
SAM = json.dumps({m[1]: re.findall(r'"([^"]+)"', m[2]) for m in re.finditer(r"(\S+) = \[(.*?)\];", sam_block.group(1), re.S)}, separators=(",", ":"))
SAM_NONE = "{}"
EXPECTED = json.loads(SAM)


def sam_for(mode):
    """The fixture's expected sam.checks: acer's real entry, and for the two seeds a host that is no nixosConfigurations
    host, and one with no deploy pair ('lone')."""
    if not mode.startswith("pair"):
        return SAM_NONE
    return json.dumps({"acer-swift": EXPECTED["acer-swift"], **({"ghost": ["x"]} if mode == "pairnohost" else {}),
                       **({"lone": ["x"]} if mode == "pairnopair" else {})}, separators=(",", ":"))


DECIDE = f"heavy='{gate_heavy.group(1)}'\n" + function("decide")


def decide(here, check_name, todo, inputs="", cudahost="0"):
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", DECIDE + '\ndecide "$@"', "decide", here, check_name, todo, inputs, cudahost],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else f"rc={r.returncode} {r.stderr.strip()}"


# what a dry-run of asus's deploy checks lists on acer: the CUDA Ollama is plain ollama-0.x by name, its inputs say CUDA
todo = "/nix/store/aaa-ollama-0.40.3.drv\n/nix/store/bbb-unit-ollama.service.drv"
cuda = "/nix/store/ccc-cuda13.4-cuda_cudart-13.4.92.drv\n/nix/store/ddd-nvidia-x11-595.104.02.drv\n/nix/store/eee-cmake.drv"
cpu = "/nix/store/fff-cmake.drv\n/nix/store/ggg-go-1.25.drv"
cases = [
    ("a check that compiles nothing is built (a substitution or a no-op)", ("acer-swift", "deploy-activate-asus-b460m", "", ""), "build"),
    ("seeded: asus's deploy-activate check on acer, built against CUDA, is deferred", ("acer-swift", "deploy-activate-asus-b460m", todo, cuda), "foreign"),
    ("seeded: asus's deploy-schema check on acer pulls the same closure and is deferred too", ("acer-swift", "deploy-schema-asus-b460m", todo, cuda), "foreign"),
    ("and on msi", ("msi-ms7758", "deploy-schema-asus-b460m", todo, cuda), "foreign"),
    ("both on asus itself are built", ("asus-b460m", "deploy-schema-asus-b460m", todo, cuda), "build"),
    ("lenovo's own check, the hostname longer than the node name, is its own", ("lenovo-21CB001PMX", "deploy-activate-lenovo", todo, cuda), "build"),
    ("seeded: a check of no node built against CUDA fails the step on a host without CUDA, not silently deferred", ("msi-ms7758", "gpu-telemetry-exporter", todo, cuda), "nodeless"),
    ("the same on a host whose own system has CUDA is built", ("asus-b460m", "gpu-telemetry-exporter", todo, cuda, "1"), "build"),
    ("another host's Ollama built without CUDA (acer's CPU build) is built here", ("msi-ms7758", "deploy-activate-acer-swift", todo, cpu), "build"),
    ("a CUDA name in what is built, not in its inputs, does not count: inputs decide", ("acer-swift", "deploy-activate-msi-ms7758", "/nix/store/u-cuda-docs.drv", cpu), "build"),
    ("the pattern is anchored: barracuda is not CUDA", ("acer-swift", "deploy-activate-msi-ms7758", todo, "/nix/store/h-barracuda-1.0.drv"), "build"),
]
for what, args, want in cases:
    got = decide(*args)
    check(got == want, f"decide: {what}: {want} (got {got})")

# the flake check leaves host <name>'s toplevel to deploy-activate-<name>: that node is built from that configuration
deploy = (ROOT / "flake-modules/deploy.nix").read_text()
check("host = config.flake.nixosConfigurations.${name};" in deploy and "activateFor.${host.pkgs.stdenv.hostPlatform.system}.nixos host;" in deploy
      and "lib.mapAttrs mkNode config.configurations.nixos" in deploy,
      "deploy.nix builds node <name> from nixosConfigurations.<name>, whose toplevel the flake check evaluates only inside it")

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
    rec.write_text("")
    r = subprocess.run(["bash", "-euo", "pipefail", "-c", script + '\nsha=abc mode=scheduled\nside_by_side "$@"\nsteps_end',
                        "qa", *steps], capture_output=True, text=True, env=dict(os.environ, NIXOS_QA_TIMES=str(times)))
    recs = rec.read_text().splitlines()
    check(r.returncode == 1 and "failed side by side" not in r.stderr and "2 red step(s): fails killed" in r.stderr and len(recs) == 4,
          f"seeded: a scheduled run records every step side by side and ends red naming both red ones ({r.returncode}, {r.stderr.strip()!r})")

# nixos-flake-check's own body on a fake flake, acer-swift: asus's deploy-schema check would compile against CUDA
fc = re.search(r"\n  flakeCheck =\s+gate\s+\"nixos-flake-check\".*?''\n(.*?)\n *'';\n", src, re.S)
check(fc is not None, "flakeCheck found in devenv.nix")


def eval_jobs(t, names, errors=(), missing=(), rc=0, truncated=False):
    """nix-eval-jobs 2.35 on the fake flake, `--flake .#checks --select SEL`: one JSON line per check of every system but
    those SEL's skip list names (1.5 s of wallMs), an error line for each check in errors, none for those in missing (a
    killed worker), and with truncated a cut-off last line; its argv goes to <t>/jobs and each check it printed a drvPath
    for to <t>/jobs-evaluated"""
    (t / "nix-eval-jobs").write_text("#!/usr/bin/env python3\nimport json, re, sys\na = sys.argv[1:]\n"
                                     f"open({str(t / 'jobs')!r}, 'a').write(json.dumps(a) + '\\n')\n"
                                     "sel = a[a.index('--select') + 1]\n"
                                     "skip = re.findall(r'\"([^\"]+)\"', sel.split('skip = [', 1)[1].split(']', 1)[0])\n"
                                     f"names = {names!r}\n"
                                     "for s in names['checks']:\n"
                                     "    for n in names['checks.' + s]:\n"
                                     f"        if s + '.' + n in skip or n in {list(missing)!r}: continue\n"
                                     f"        if n in {list(errors)!r}: print(json.dumps({{'attr': s + '.' + n, 'attrPath': [s, n], 'error': 'error: seeded'}})); continue\n"
                                     f"        open({str(t / 'jobs-evaluated')!r}, 'a').write('checks.' + s + '.' + n + '\\n')\n"
                                     "        print(json.dumps({'attr': s + '.' + n, 'attrPath': [s, n], 'drvPath': '/nix/store/x-checks.' + s + '.' + n + '.drv',\n"
                                     "                          'stats': {'allocBytes': 1, 'wallMs': 1500}}))\n"
                                     + ("print('{\"attr\": \"x86_64-linux.cut\", \"drvP', end='')\n" if truncated else "")
                                     + f"sys.exit({rc})\n")
    (t / "nix-eval-jobs").chmod(0o755)


names = {"nixosConfigurations": [], "formatter": [], "packages": [], "checks": ["x86_64-linux"],
         "checks.x86_64-linux": ["deploy-schema-asus-b460m", "plain"]}
# a node's two deploy checks are evaluated in one process, every other check in the one nix-eval-jobs run, and a host's
# toplevel only inside its deploy checks: "lone" has no node
pair_names = {"nixosConfigurations": ["acer-swift", "pi", "lone"], "formatter": [], "packages": [],
              "checks": ["x86_64-linux", "aarch64-linux"],
              "checks.x86_64-linux": ["deploy-activate-acer-swift", "deploy-schema-acer-swift", "plain"],
              "checks.aarch64-linux": ["deploy-activate-pi", "deploy-schema-pi"]}
# the dry-run text is Nix 2.34's own: "these N derivations" or "this derivation will be built:", and "don't know how to
# build these paths:" for a missing drv, with exit status 0
dryruns = {
    "defer": "these 2 derivations will be built:\\n  /nix/store/a-ollama-0.40.3.drv\\n  /nix/store/b-etc.drv",
    "single": "this derivation will be built:\\n  /nix/store/a-ollama-0.40.3.drv",
    "unknown": "don't know how to build these paths:\\n  /nix/store/0-missing.drv",
    "fails": None,
    # the same check on its own node (uname asus-b460m): built there, and recorded as built for the head; under
    # NIXOS_FLAKE_CHECK_DRY nothing is built, so it is recorded as dry
    "owner": "these 2 derivations will be built:\\n  /nix/store/a-ollama-0.40.3.drv\\n  /nix/store/b-etc.drv",
    "ownerdry": "these 2 derivations will be built:\\n  /nix/store/a-ollama-0.40.3.drv\\n  /nix/store/b-etc.drv",
    "pair": "",
    "pairfail": "",
    "pairsamgone": "",
    "pairsamextra": "",
    "pairnohost": "",
    "pairnopair": "",
    # deploy-rs no longer naming its wrapper activatable-<system>: the toplevel is left out, and the flake check says so
    "pairbare": "",
}
for mode, dryrun in dryruns.items():
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        calls, rec, deferred = t / "calls", t / "records", t / "deferred"
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, re, sys\n"
                               f"SAMMODE = {mode!r}\n"
                               f"ACERSAM = {EXPECTED['acer-swift']!r}\n"
                               "a = sys.argv[1:]\n"
                               f"open({str(calls)!r}, 'a').write(' '.join(a).replace('\\n', ' ') + '\\n')\n"
                               f"names = {pair_names if mode.startswith('pair') else names!r}\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               "if a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif attr == 'legacyPackages': print('{}')\n"
                               + ("elif '--expr' in a and 'getFlake' in a[a.index('--expr') + 1]: print('error: seeded', file=sys.stderr); sys.exit(1)\n" if mode == "pairfail" else "") +
                               "elif '--expr' in a and 'getFlake' in a[a.index('--expr') + 1]: e = a[a.index('--expr') + 1]; print(json.dumps({'pair': ['/nix/store/x-checks.' + re.search(r'f[.]checks[.]([^;]+);', e)[1] + '.' + n + '.drv' for n in re.findall(r'\"([^\"]+)\"', e)], 'sam': {} if 'acer-swift' not in e or SAMMODE == 'pairsamgone' else {**{n: '/nix/store/x-sam-' + n + '.drv' for n in ACERSAM}, **({'surplus': '/nix/store/x-sam-surplus.drv'} if SAMMODE == 'pairsamextra' else {})}}))\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps([]))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
                               "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/x-' + attr[:-8] + '.drv', end='')\n"
                               + ("elif '--dry-run' in a and 'asus' in a[-1]: print('error: path is not valid', file=sys.stderr); sys.exit(1)\n" if dryrun is None else
                                  f"elif '--dry-run' in a and 'asus' in a[-1]: print({dryrun!r}.replace('\\\\n', '\\n'), file=sys.stderr)\n"))
        # this guest's own system has no CUDA (-qR /run/current-system); the to-build derivations' inputs do
        # deploy-rs's chain: the check references activatable-<system>, which references the system and its activate-rs
        (t / "nix-store").write_text('#!/usr/bin/env bash\ncase "$1 $2" in "-qR "*deploy-activate-pi*) exit 0 ;; "-qR "*deploy-activate*)\n'
                                     '  echo /nix/store/y-nixos-system-acer-swift-26.11.drv; exit 0 ;; esac\n'
                                     + ('' if mode == "pairbare" else 'case "$1 $2 $3" in "-q --references "*deploy-activate-acer*)\n'
                                     '  echo /nix/store/a-activatable-nixos-system-acer-swift-26.11.drv; exit 0 ;;\n'
                                     '"-q --references "*-activatable-*) echo /nix/store/y-nixos-system-acer-swift-26.11-activate-rs.drv\n'
                                     '  echo /nix/store/y-nixos-system-acer-swift-26.11.drv; exit 0 ;; esac\n')
                                     + '[ "$2" = -qR ] && exit 0\necho /nix/store/c-cuda13.4-cuda_cudart-13.4.drv\n')
        eval_jobs(t, pair_names if mode.startswith("pair") else names)
        (t / "uname").write_text(f"#!/usr/bin/env bash\necho {'asus-b460m' if mode.startswith('owner') else 'acer-swift'}\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", sam_for(mode)).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_DEFERRED": str(deferred),
                                "NIXOS_QA_TOPLEVELS": str(t / "toplevels"), "NIXOS_QA_HEAD": "0123abc", **({"NIXOS_FLAKE_CHECK_DRY": "1"} if mode == "ownerdry" else {})})
        built = [c for c in calls.read_text().splitlines() if c.startswith("build ") and "--dry-run" not in c]
        check(not any("--max-jobs" in c for c in calls.read_text().splitlines()), f"{mode}: no substitute attempt with --max-jobs 0")
        if mode in ("defer", "single"):
            check(r.returncode == 0 and not any("asus" in c for c in built) and any("plain" in c for c in built),
                  f"flake check on acer: asus's deploy-schema check is not compiled, the plain one is built ({r.returncode}, {built})")
            check("deferred checks.x86_64-linux.deploy-schema-asus-b460m to asus-b460m" in r.stderr and "cuda13.4-cuda_cudart" in r.stderr
                  and "not built here, deferred to their own host's gate: asus-b460m:checks.x86_64-linux.deploy-schema-asus-b460m" in r.stderr,
                  f"the deferral is printed with its reason and in the end summary ({r.stderr[-400:]!r})")
            plain = [l for l in rec.read_text().splitlines() if "check=checks.x86_64-linux.plain " in l]
            check(len(plain) == 1 and "result=present" in plain[0] and "compiled=0" in plain[0] and "fetched=0" in plain[0]
                  and "owner=acer-swift" in plain[0] and "eval_seconds=" in plain[0] and "head=0123abc" in plain[0],
                  f"{mode}: a check with nothing to build or fetch is recorded present, with its eval seconds ({plain})")
            check(deferred.read_text().split() == ["asus-b460m:checks.x86_64-linux.deploy-schema-asus-b460m"]
                  and "result=deferred" in rec.read_text() and "owner=asus-b460m" in rec.read_text() and "seconds=0" in rec.read_text()
                  and "head=0123abc" in rec.read_text() and "drv=/nix/store/x-checks.x86_64-linux.deploy-schema-asus-b460m.drv" in rec.read_text(),
                  f"{mode}: the deferral reaches nixos-qa's list as owner:check, and a deferred gate-step record for the head and drv")
        elif mode == "owner":
            check(r.returncode == 0 and any("asus" in c for c in built) and not deferred.exists(),
                  f"on asus its own deploy-schema check is built, not deferred ({r.returncode}, {built})")
            check("result=built" in rec.read_text() and "owner=asus-b460m" in rec.read_text() and "head=0123abc" in rec.read_text()
                  and "check=checks.x86_64-linux.deploy-schema-asus-b460m" in rec.read_text() and "drv=/nix/store/x-" in rec.read_text(),
                  f"the owning host records its own deploy check as built for the head and drv ({rec.read_text()!r})")
        elif mode == "pair":
            lines = calls.read_text().splitlines()
            applied = [l for l in lines if "drvPath) [" in l]
            alone = [l for l in lines if l.startswith("eval --raw") and l.endswith(".drvPath")]
            check(r.returncode == 0 and len(applied) == 2
                  and any("f.checks.x86_64-linux;" in l and '"deploy-activate-acer-swift" "deploy-schema-acer-swift"' in l for l in applied)
                  and any("f.checks.aarch64-linux;" in l and "deploy-schema-pi" in l for l in applied) and not any("deploy-" in l for l in alone),
                  f"each node's deploy-activate and deploy-schema checks are evaluated in one process, on either system ({r.returncode}, {applied}, {r.stderr[-300:]!r})")
            jobs = [json.loads(l) for l in (t / "jobs").read_text().splitlines()] if (t / "jobs").exists() else []
            via = (t / "jobs-evaluated").read_text().splitlines() if (t / "jobs-evaluated").exists() else []
            check(len(jobs) == 1 and jobs[0][:2] == ["--flake", ".#checks"] and via == ["checks.x86_64-linux.plain"]
                  and not any("checks." in l for l in alone),
                  f"every check but the deploy pairs, of every system, goes through one nix-eval-jobs run, none alone ({jobs}, {via}, {alone})")
            j = jobs[0] if jobs else []
            check(" ".join(j[4:]).startswith("--workers 2 --max-memory-size 2048 --gc-roots-dir /"),
                  f"the run's budget is 2 workers x 2048 MiB, its drvs held by GC roots ({j[4:]})")
            # the --select expression itself, under real Nix, on a stand-in for the flake's checks
            sel = j[j.index("--select") + 1] if "--select" in j else "x"
            kept = subprocess.run(["nix-instantiate", "--eval", "--strict", "--json", "--expr",
                                   f'builtins.mapAttrs (_: builtins.attrNames) (({sel}) {{ x86_64-linux = {{ deploy-activate-acer-swift = 1; '
                                   'deploy-schema-acer-swift = 1; plain = 1; }; aarch64-linux = { deploy-activate-pi = 1; deploy-schema-pi = 1; '
                                   'deploy-schema-acer-swift = 1; }; })'], capture_output=True, text=True)
            check(kept.returncode == 0 and json.loads(kept.stdout) == {"x86_64-linux": ["plain", "recurseForDerivations"],
                                                                      "aarch64-linux": ["deploy-schema-acer-swift", "recurseForDerivations"]},
                  f"real nix: the select drops each system's own deploy pairs alone and recurses into every system ({kept.stdout or kept.stderr!r})")
            listed = {f"checks.{s}.{n}" for s in pair_names["checks"] for n in pair_names[f"checks.{s}"]}
            paired = [f"checks.{m[1]}.{n}" for l in applied if (m := re.search(r"f[.]checks[.]([^;]+);", l))
                      for n in re.findall(r'"(deploy-[^"]+)"', l)]
            evaluated = via + paired + [w[2:-8] for l in alone for w in l.split() if w.startswith(".#checks.")]
            check(sorted(evaluated) == sorted(listed),
                  f"the checks evaluated are the checks listed, as on main, each once ({sorted(evaluated)}, {sorted(listed)})")
            check(not any("nixosConfigurations.acer-swift." in l for l in alone)
                  and any("nixosConfigurations.lone.config.system.build.toplevel" in l for l in alone),
                  f"a host whose deploy-activate check holds a NixOS system is not evaluated alone again; one without a node is ({alone})")
            check("nixosConfigurations.acer-swift.config.system.build.toplevel: inside checks.x86_64-linux.deploy-activate-acer-swift, whose derivation holds a NixOS system" in r.stderr,
                  f"the toplevel left to its deploy check says so ({r.stderr[-600:]!r})")
            tops = (t / "toplevels").read_text().splitlines()
            check(sorted(tops) == ["acer-swift /nix/store/y-nixos-system-acer-swift-26.11.drv",
                                   "lone /nix/store/x-nixosConfigurations.lone.config.system.build.toplevel.drv",
                                   "pi /nix/store/x-nixosConfigurations.pi.config.system.build.toplevel.drv"],
                  f"every host's toplevel reaches NIXOS_QA_TOPLEVELS, acer's the system its activatable wraps ({tops})")
            check(any("nixosConfigurations.pi.config.system.build.toplevel" in l for l in alone)
                  and "checks.aarch64-linux.deploy-activate-pi holds no NixOS system: nixosConfigurations.pi evaluated on its own" in r.stderr,
                  f"seeded: a deploy-activate check whose closure holds no NixOS system leaves its host evaluated on its own ({alone})")
            recs = rec.read_text().splitlines()
            check(all(any(f"check=checks.x86_64-linux.{c}-acer-swift " in l and f"drv=/nix/store/x-checks.x86_64-linux.{c}-acer-swift.drv" in l for l in recs)
                      for c in ("deploy-activate", "deploy-schema")),
                  f"both checks of the pair are recorded, each with its own drv ({recs})")
            check(any("check=sam.acer-swift.edge-inside-names " in l and "owner=acer-swift " in l and "drv=/nix/store/x-sam-edge-inside-names.drv" in l for l in recs)
                  and not any("sam.pi." in l for l in recs),
                  f"a host's sam.checks come from its pair's process and are recorded as sam.<host>.<name> on this system only ({recs})")
            check(any("check=checks.x86_64-linux.deploy-activate-acer-swift " in l and "eval_with=checks.x86_64-linux.deploy-schema-acer-swift " in l for l in recs)
                  and any("check=checks.x86_64-linux.deploy-schema-acer-swift " in l and "eval_seconds=0 eval_with=checks.x86_64-linux.deploy-activate-acer-swift " in l for l in recs)
                  and any("check=checks.x86_64-linux.plain " in l and "eval_seconds=2 eval_with=nix-eval-jobs " in l for l in recs),
                  f"each record of the pair names the other in eval_with, the second's eval_seconds 0; one from the run names it, its wallMs its seconds ({recs})")
        elif mode == "pairbare":
            tops = (t / "toplevels").read_text().splitlines()
            check(r.returncode == 0 and not any(l.startswith("acer-swift ") for l in tops)
                  and "no one system inside checks.x86_64-linux.deploy-activate-acer-swift's activatable: seventh-host-test evaluates acer-swift's toplevel again" in r.stderr,
                  f"seeded: a deploy check with no activatable leaves its host out of NIXOS_QA_TOPLEVELS, said ({r.returncode}, {tops}, {r.stderr[-400:]!r})")
        elif mode == "pairsamgone":
            built = [c for c in built if "deploy-" in c]
            check(r.returncode != 0 and not built and f"acer-swift's sam.checks are [] but the gate expects [{' '.join(EXPECTED['acer-swift'])}]" in r.stderr,
                  f"seeded: a host whose expected sam.checks entry is gone fails the step by name before anything is built ({r.returncode}, {built}, {r.stderr[-300:]!r})")
        elif mode == "pairsamextra":
            built = [c for c in built if "deploy-" in c]
            check(r.returncode != 0 and not built and f"acer-swift's sam.checks are [{' '.join(EXPECTED['acer-swift'])} surplus] but the gate expects [{' '.join(EXPECTED['acer-swift'])}]" in r.stderr,
                  f"seeded: a host declaring a check outside its expected list fails the step by name before anything is built ({r.returncode}, {built}, {r.stderr[-300:]!r})")
        elif mode == "pairnohost":
            check(r.returncode != 0 and "samExpected names ghost, which is not a nixosConfigurations host" in r.stderr and not [c for c in built if "deploy-" in c],
                  f"seeded: a samExpected key that is no nixosConfigurations host fails the step by name ({r.returncode}, {r.stderr[-300:]!r})")
        elif mode == "pairnopair":
            check(r.returncode != 0 and "lone expects sam.checks but has no deploy pair" in r.stderr and not [c for c in built if "deploy-" in c],
                  f"seeded: a host expecting sam.checks with no deploy pair fails the step by name ({r.returncode}, {r.stderr[-300:]!r})")
        elif mode == "pairfail":
            built = [c for c in built if "deploy-" in c]
            check(r.returncode != 0 and not built and "error: seeded" in r.stderr,
                  f"seeded: a failed pair evaluation fails the step before any deploy check is built ({r.returncode}, {built}, {r.stderr[-300:]!r})")
        elif mode == "ownerdry":
            check(r.returncode == 0 and "result=dry" in rec.read_text() and "result=built" not in rec.read_text(),
                  f"seeded: under NIXOS_FLAKE_CHECK_DRY the owner records dry, never built ({rec.read_text()!r})")
        else:
            check(r.returncode != 0 and "the dry-run of checks.x86_64-linux.deploy-schema-asus-b460m failed" in r.stderr and not built,
                  f"seeded: a dry-run that {'exits non-zero' if dryrun is None else 'cannot find the derivation'} fails the step, not read as nothing to build ({r.returncode}, {r.stderr[-200:]!r})")
            fails = [l for l in rec.read_text().splitlines() if "result=fail" in l]
            check(len(fails) == 1 and "check=checks.x86_64-linux.deploy-schema-asus-b460m " in fails[0] and "head=0123abc" in fails[0],
                  f"seeded: the failed dry-run's check gets one fail record ({fails})")

# and the step's own dry-run parsing on this nix's real output: a fresh derivation (instantiated, never built) must be the
# one line of "would compile", and a missing one must hit the step's failure test
awk = re.search(r"todo=\$\(awk '([^']*)' <<<\"\$dry\"\)", src)
check(awk is not None, "the step's dry-run awk is found")
# one parse: scripts/gate_defer.py (the gpu test's rule) reads the same dry-run texts as the flake check's awk
for mode, dryrun in dryruns.items():
    if dryrun is None or awk is None:
        continue
    text = dryrun.replace("\\n", "\n")
    by_awk = subprocess.run(["awk", awk.group(1)], input=text, capture_output=True, text=True, check=False).stdout.split()
    check(gate_defer.to_build(text) == by_awk, f"{mode}: gate_defer.to_build and the flake check's awk list the same derivations ({by_awk})")
if awk:
    import shutil, time
    nix = shutil.which("nix")
    if nix is None:
        check(False, "nix is on PATH for the real dry-run check")
    else:
        expr = f'derivation {{ name = "gate-steps-{time.time_ns()}"; system = builtins.currentSystem; builder = "/bin/sh"; args = [ "-c" "echo > $out" ]; }}'
        drv = subprocess.run(["nix-instantiate", "--expr", expr], capture_output=True, text=True, check=True).stdout.strip()
        dry = subprocess.run([nix, "build", "--dry-run", "--no-link", drv + "^*"], capture_output=True, text=True)
        todo = subprocess.run(["awk", awk.group(1)], input=dry.stdout + dry.stderr, capture_output=True, text=True).stdout.split()
        check(dry.returncode == 0 and todo == [drv], f"real nix: a derivation to build is the one parsed line ({todo}, {dry.stderr.strip()!r})")
        miss = subprocess.run([nix, "build", "--dry-run", "--no-link", "/nix/store/00000000000000000000000000000000-missing.drv^*"],
                              capture_output=True, text=True)
        check(miss.returncode != 0 or "know how to build" in miss.stderr,
              f"real nix: a missing derivation fails the dry-run or says it does not know how to build it ({miss.returncode}, {miss.stderr.strip()!r})")

# every check built here gets one gate-step record: compiled (built), only substituted (fetched), or a failed build
plain_runs = {
    "built": ("these 2 derivations will be built:\\n  /nix/store/p-plain.drv\\n  /nix/store/q-dep.drv", 0),
    "fetched": ("these 3 paths will be fetched (1.0 MiB download, 4.0 MiB unpacked):\\n  /nix/store/r-a\\n  /nix/store/s-b\\n  /nix/store/t-c", 0),
    "fail": ("this derivation will be built:\\n  /nix/store/p-plain.drv", 1),
    # its evaluation fails (a failed assertion): no build, and still one record that names the check
    "evalfail": ("", 0),
}
for mode, (dryrun, build_rc) in plain_runs.items():
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        rec = t / "records"
        plain_names = {"nixosConfigurations": [], "formatter": [], "packages": [], "checks": ["x86_64-linux"],
                       "checks.x86_64-linux": ["plain"]}
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               f"names = {plain_names!r}\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               "if a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif attr == 'legacyPackages': print('{}')\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps([]))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
                               + ("elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('error: Failed assertions', file=sys.stderr); sys.exit(1)\n" if mode == "evalfail" else "") +
                               "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/x-' + attr[:-8] + '.drv', end='')\n"
                               f"elif '--dry-run' in a: print({dryrun!r}.replace('\\\\n', '\\n'), file=sys.stderr)\n"
                               f"elif a[:1] == ['build']: sys.exit({build_rc})\n")
        # the evaluation that fails fails in the run too, and again in its own process
        eval_jobs(t, plain_names, errors=["plain"] if mode == "evalfail" else ())
        # no CUDA anywhere: nothing is deferred
        (t / "nix-store").write_text('#!/usr/bin/env bash\n[ "$2" = -qR ] && exit 0\necho /nix/store/c-gcc-13.drv\n')
        (t / "uname").write_text("#!/usr/bin/env bash\necho msi-ms7758\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_HEAD": "0123abc"})
        lines = rec.read_text().splitlines() if rec.exists() else []
        want = {"built": ("result=built", "compiled=2", "fetched=0"), "fetched": ("result=fetched", "compiled=0", "fetched=3"),
                "fail": ("result=fail", "compiled=1", "fetched=0"), "evalfail": ("result=fail", "head=0123abc")}[mode]
        check(len(lines) == 1 and all(w in lines[0] for w in want) and "check=checks.x86_64-linux.plain" in lines[0]
              and "owner=msi-ms7758" in lines[0] and "step=nixos-flake-check" in lines[0]
              and (r.returncode != 0) == mode.endswith("fail"),
              f"{mode}: one gate-step record for the plain check with {' '.join(want)}, and the step {'fails' if mode.endswith('fail') else 'passes'} ({r.returncode}, {lines})")

# a check the nix-eval-jobs run printed no drvPath for (an error line, a worker killed over its budget, a run that died)
# falls back to a nix eval of its own and the step goes on; only the others keep the run's drvPath and wallMs
fallbacks = {"error": dict(errors=["broken"]), "killed": dict(missing=["broken"]), "died": dict(missing=["broken", "plain"], rc=1),
             "truncated": dict(missing=["broken"], rc=137, truncated=True)}
for mode, how in fallbacks.items():
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        rec, calls = t / "records", t / "calls"
        two = {"nixosConfigurations": [], "formatter": [], "packages": [], "checks": ["x86_64-linux"],
               "checks.x86_64-linux": ["broken", "plain"]}
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               f"open({str(calls)!r}, 'a').write(' '.join(a) + '\\n')\n"
                               f"names = {two!r}\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               "if a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif attr == 'legacyPackages': print('{}')\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps([]))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
                               "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/own-' + attr[:-8] + '.drv', end='')\n"
                               "elif '--dry-run' in a: print('', file=sys.stderr)\n")
        eval_jobs(t, two, **how)
        (t / "nix-store").write_text("#!/usr/bin/env bash\nexit 0\n")
        (t / "uname").write_text("#!/usr/bin/env bash\necho acer-swift\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_HEAD": "0123abc", "NIXOS_QA_TIMES": str(t / "times")})
        recs = rec.read_text().splitlines() if rec.exists() else []
        alone = [w[2:-8] for l in calls.read_text().splitlines() if l.startswith("eval --raw") for w in l.split() if w.startswith(".#checks.")]
        own = ["checks.x86_64-linux.broken"] + (["checks.x86_64-linux.plain"] if mode == "died" else [])
        times = (t / "times").read_text() if (t / "times").exists() else ""
        check(r.returncode == 0 and sorted(alone) == own and not any("result=fail" in l for l in recs)
              and all(f"{c} not in the nix-eval-jobs run: eval in a process of its own" in times for c in own),
              f"seeded: nix-eval-jobs {mode}: {' '.join(own)} falls back to its own process, said, and the step passes ({r.returncode}, {alone}, {recs}, {r.stderr[-300:]!r})")
        check(all(any(f"check={c} " in l and f"drv=/nix/store/own-{c}.drv" in l and "eval_with= " in l for l in recs) for c in own)
              and (mode == "died" or any("check=checks.x86_64-linux.plain " in l and "eval_with=nix-eval-jobs " in l
                                         and "drv=/nix/store/x-checks.x86_64-linux.plain.drv" in l for l in recs)),
              f"{mode}: a fallen-back check is recorded with its own process's drv, the rest with the run's ({recs})")
        check(("nix-eval-jobs failed on checks.x86_64-linux.broken: it falls back" in r.stderr) == (mode == "error")
              and ("nix-eval-jobs exited " in r.stderr) == (mode in ("died", "truncated")),
              f"{mode}: the run's error line or exit status is printed ({r.stderr[-400:]!r})")

# a guard or evaluation before the per-output loop that fails still names what failed in its fail record, or
# RetroDueStepFailsRepeat names the step alone (#826)
for want, fail in {"vm-list": "any('? driver' in x for x in a)", "flake-output-kinds": "a[:2] == ['flake', 'show']",
                   "legacyPackages": "attr == 'legacyPackages'", "overlays": "attr == 'overlays'",
                   "templates": "attr == 'templates'", "output-list": "'builtins.attrNames' in a"}.items():
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        rec = t / "records"
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               f"if {fail}: print('error: seeded', file=sys.stderr); sys.exit(1)\n"
                               "elif a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps([]))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps([]))\n"
                               "elif attr in ('legacyPackages', 'overlays', 'templates'): print('{}')\n")
        (t / "nix-store").write_text("#!/usr/bin/env bash\nexit 0\n")
        (t / "uname").write_text(f"#!/usr/bin/env bash\necho {'lenovo-21CB001PMX' if want == 'vm-list' else 'acer-swift'}\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_HEAD": "0123abc"})
        lines = rec.read_text().splitlines() if rec.exists() else []
        check(r.returncode != 0 and len(lines) == 1 and f"check={want} " in lines[0] and "result=fail" in lines[0]
              and "step=nixos-flake-check" in lines[0],
              f"seeded: a failed {want} records check={want} ({r.returncode}, {lines}, {r.stderr[-200:]!r})")

for host, vm_checks in (("acer-swift", ["vm"]), ("lenovo-21CB001PMX", []), ("lenovo-21CB001PMX", ["vm"])):
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        calls = t / "calls"
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               f"open({str(calls)!r}, 'a').write(' '.join(a) + '\\n')\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               "if a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               f"elif any('? driver' in x for x in a): print(json.dumps({vm_checks!r}))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps([]))\n"
                               "elif attr in ('legacyPackages', 'overlays', 'templates'): print('{}')\n")
        (t / "nix-store").write_text("#!/usr/bin/env bash\nexit 0\n")
        (t / "uname").write_text(f"#!/usr/bin/env bash\necho {host}\n")
        (t / "record").write_text("#!/usr/bin/env bash\nexit 0\n")
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_HEAD": "0123abc"})
        listed_vms = "? driver" in calls.read_text() if calls.exists() else False
        lenovo = host.startswith("lenovo")
        label = f"{host} with {len(vm_checks)} VM check(s)"
        check(listed_vms == lenovo, f"{label}: the VM list is evaluated only on lenovo ({listed_vms})")
        if lenovo and vm_checks:
            check(r.returncode == 1 and "refused on lenovo: vm boot a QEMU VM" in r.stderr and "legacyPackages took" not in r.stderr,
                  f"{label}: the gate is refused before any later evaluation ({r.returncode}, {r.stderr[-300:]!r})")
        else:
            check(r.returncode == 0 and "refused on lenovo" not in r.stderr, f"{label}: the gate is not refused ({r.returncode}, {r.stderr[-300:]!r})")
            took = ["legacyPackages", "overlays", "templates"] + (["vm-list"] if lenovo else [])
            check(all(f"nixos-flake-check: {n} took " in r.stderr for n in took) and (lenovo or "vm-list took" not in r.stderr),
                  f"{label}: each silent evaluation prints a took line ({r.stderr[-400:]!r})")

# one listing failing while the rest succeed: `for s in $(names packages)` would drop its exit status and pass short
listing_names = {"nixosConfigurations": [], "formatter": ["x86_64-linux"], "packages": ["x86_64-linux"], "checks": ["x86_64-linux"],
                 "packages.x86_64-linux": ["p"], "checks.x86_64-linux": []}
for kind in ("packages", "packages.x86_64-linux", "checks", "checks.x86_64-linux", "nixosConfigurations", "formatter"):
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        rec = t / "records"
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               f"names = {listing_names!r}\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               f"if 'builtins.attrNames' in a and attr == {kind!r}: print('error: seeded', file=sys.stderr); sys.exit(1)\n"
                               "elif a[:2] == ['flake', 'show']: print(json.dumps({k: 0 for k in ['checks','deploy','formatter','legacyPackages','nixosConfigurations','overlays','packages','templates']}))\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps([]))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
                               "elif attr in ('legacyPackages', 'overlays', 'templates'): print('{}')\n"
                               "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/x-' + attr[:-8] + '.drv', end='')\n"
                               "elif '--dry-run' in a: print('', file=sys.stderr)\n")
        (t / "nix-store").write_text("#!/usr/bin/env bash\nexit 0\n")
        (t / "uname").write_text("#!/usr/bin/env bash\necho acer-swift\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        for f in ("nix", "nix-store", "uname", "record"):
            (t / f).chmod(0o755)
        body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
        body = body.replace("${lib.getExe record}", str(t / "record")).replace("${lib.getExe evalRecord}", "false").replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file").replace("${gateHeavy}", gate_heavy.group(1)).replace("${flakeKinds}", KINDS).replace("${samExpected}", SAM_NONE).replace("''$", "$")
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True, cwd=t,
                           env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}", "NIXOS_QA_HEAD": "0123abc"})
        lines = [l for l in (rec.read_text().splitlines() if rec.exists() else []) if "result=fail" in l]
        check(r.returncode != 0 and f"nixos-flake-check: listing {kind} failed" in r.stderr
              and len(lines) == 1 and "check=output-list " in lines[0],
              f"seeded: a failed listing of {kind} alone fails the step, named, with an output-list fail record ({r.returncode}, {lines}, {r.stderr[-200:]!r})")

# the deferral contract a gate step outside the flake check uses (scripts/gate_defer.py; scripts/test-ollama-gpu.py):
# the same owner:check line and head=/drv= record the flake check writes, which scripts/deferred-checks.py reads
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    rec, lst = t / "records", t / "deferred"
    (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
    (t / "record").chmod(0o755)
    saved = {k: os.environ.get(k) for k in ("PLATFORM_RECORD", "NIXOS_QA_DEFERRED", "NIXOS_QA_HEAD")}
    os.environ.update(PLATFORM_RECORD=str(t / "record"), NIXOS_QA_DEFERRED=str(lst), NIXOS_QA_HEAD="0123abc")
    gate_defer.record_deferral("ollama-gpu-test", "ollama-gpu-test/asus-ollama-gpu-check", "asus-b460m", "/nix/store/x-a.drv")
    gate_defer.record_owned("ollama-gpu-test", "ollama-gpu-test/asus-ollama-gpu-check", "asus-b460m", "/nix/store/x-a.drv")
    records = rec.read_text().splitlines()
    check(lst.read_text() == "asus-b460m:ollama-gpu-test/asus-ollama-gpu-check\n"
          and records == ["gate-step gate=nixos-qa step=ollama-gpu-test check=ollama-gpu-test/asus-ollama-gpu-check "
                          f"owner=asus-b460m seconds=0 result={r} head=0123abc drv=/nix/store/x-a.drv" for r in ("deferred", "built")],
          f"a step's deferral is owner:check with a head= and drv= record, and its owner's is result=built ({records})")
    try:
        gate_defer.record_deferral("ollama-gpu-test", "asus-ollama-gpu-check (no NVIDIA libs)", "asus-b460m", "/nix/store/x-b.drv")
        spaced = False
    except AssertionError:
        spaced = True
    check(spaced and "no NVIDIA" not in lst.read_text(), "seeded: a check name with spaces is refused, not written to the list")
    for k, v in saved.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


# Check tuning's table, the scheduled run's last step (checkTuningStep): after every other step, before steps_end, in
# nixos:qa alone; a failed reading is logged and recorded unread, and the gate's result stays its steps'
ct = re.search(r"\n  checkTuningStep = ''\n(.*?)\n  '';\n", src, re.DOTALL)
qa_body = re.search(r'\n  qa =\s+gate\s+"nixos-qa".*?\'\'\n(.*?)\n *\'\';\n', src, re.DOTALL)
push_body = re.search(r'\n  qaPush =\s+gate\s+"nixos-qa-push".*?\'\'\n(.*?)\n *\'\';\n', src, re.DOTALL)
check(ct is not None and qa_body is not None and push_body is not None, "checkTuningStep, nixos:qa and the push gate found in devenv.nix")
if ct and qa_body and push_body:
    tail = [l.strip() for l in qa_body.group(1).rstrip().splitlines()[-3:]]
    check(tail == ["${timed tests}", "${checkTuningStep}", "steps_end"],
          f"nixos:qa runs the check-tuning step after its other steps and before steps_end ({tail})")
    check(src.count("${checkTuningStep}") == 1 and "check-tuning" not in push_body.group(1),
          "the push gate does not run the check-tuning step; nixos:qa runs it once")
    CT = textwrap.dedent(ct.group(1)).replace("''${", "${")
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        rec, state = t / "records", t / "state"
        state.mkdir()
        stub = t / "record"
        stub.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{rec}"\n')
        stub.chmod(0o755)
        spool = t / "spool"
        spool_text = ("2026-11-27T03:20:00+00:00 gate-step gate=nixos-qa step=a-test seconds=120 result=pass sha=abc\n"
                      "2026-11-27T03:21:00+00:00 gate-step gate=nixos-qa step=a-test seconds=60 result=fail sha=abc\n")
        spool.write_text(spool_text)
        step = CT.replace("${lib.getExe record}", str(stub))
        left = re.findall(r"\$\{lib\.[^}]*\}", step)
        check(left == [], f"the check-tuning step has no Nix interpolation the test does not stub ({left})")

        def gate_tail(mode, steps="", **extra):
            """stepOutcomes, stub steps' outcomes (step_done), the check-tuning step and steps_end, run from the repo root
            as nixos:qa runs in its tree."""
            rec.write_text("")
            env = {k: v for k, v in os.environ.items() if k not in ("LOKI_ADDR", "NIXOS_QA_TIMES", "PLATFORM_RECORD_SPOOL")}
            env.update({"NIXOS_QA_TIMES": str(state / "nixos-qa-times"), "PLATFORM_RECORD_SPOOL": str(spool), **extra})
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", f"sha=abc mode={mode}\n{OUTCOMES}\n{steps}\n{step}\nsteps_end"],
                               cwd=ROOT, capture_output=True, text=True, env=env, check=False)
            return r, rec.read_text().splitlines()

        def step_rec(recs):
            got = [l for l in recs if "step=check-tuning" in l]
            return got[0] if len(got) == 1 else got

        r, recs = gate_tail("scheduled", "step_done a-test pass")
        table = state / "check-tuning.md"
        line = step_rec(recs)
        check(r.returncode == 0 and table.exists() and "| nixos-qa | a-test | - | 2 | 1.5 | 2.0 | - | 1 |" in table.read_text()
              and isinstance(line, str) and re.fullmatch(r"gate-step gate=nixos-qa step=check-tuning seconds=\d+ result=pass sha=abc", line),
              f"seeded: a scheduled run writes the table from the record spool beside NIXOS_QA_TIMES and records the step ({r.returncode}, {line}, {r.stderr.strip()!r})")
        check(re.search(r"^nixos-qa: check-tuning took \d+ s$", (state / "nixos-qa-times").read_text(), re.MULTILINE) is not None,
              "its seconds go to NIXOS_QA_TIMES as every step's do")
        before = table.read_text()
        for mode in ("manual", "push"):
            r, recs = gate_tail(mode, "step_done a-test pass")
            check(r.returncode == 0 and recs == [], f"a {mode} run runs no check-tuning step ({recs})")
        spool.unlink()
        r, recs = gate_tail("scheduled", "step_done a-test pass")
        line = step_rec(recs)
        unread = [l for l in r.stderr.splitlines() if "check-tuning unread" in l]
        check(r.returncode == 0 and isinstance(line, str) and "result=unread" in line and len(unread) == 1
              and "cannot read the records" in unread[0] and table.read_text() == before and not (state / "check-tuning.md.tmp").exists(),
              f"seeded: an unreadable record spool leaves a green gate green, logs one line, records unread and keeps the last table ({r.returncode}, {line}, {unread})")
        r, recs = gate_tail("scheduled", "step_done a-test fail")
        check(r.returncode == 1 and "1 red step(s): a-test" in r.stderr and "check-tuning" not in r.stderr.split("red step(s)")[1],
              f"a red step leaves the gate red, and an unread table is not one of its red steps ({r.returncode}, {r.stderr.strip()!r})")
        r, recs = gate_tail("scheduled", "step_done a-test pass", LOKI_ADDR="http://127.0.0.1:1")
        line = step_rec(recs)
        check(r.returncode == 0 and isinstance(line, str) and "result=unread" in line and "No such file" not in r.stderr
              and "cannot read the records" in r.stderr,
              f"with LOKI_ADDR set it reads Loki, not the spool, and an unreachable Loki is unread, not red ({r.returncode}, {r.stderr.strip()!r})")
        r, recs = gate_tail("scheduled", "step_done a-test pass", NIXOS_QA_TIMES="")
        check(r.returncode == 0 and "result=unread" in str(step_rec(recs)) and "no NIXOS_QA_TIMES" in r.stderr,
              f"with no NIXOS_QA_TIMES there is nowhere to write: unread, not red ({r.returncode}, {r.stderr.strip()!r})")

        # a Loki that answers each day-query just inside check-tuning's 60 s: the step's one deadline ends it, unread
        class Slow(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(15)
                body = b'{"data": {"result": []}}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        slow = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        slow.daemon_threads = True
        threading.Thread(target=slow.serve_forever, daemon=True).start()
        short = step.replace("tuning_deadline=90\n", "tuning_deadline=2\n")
        check(step.count("tuning_deadline=90\n") == 1, "the check-tuning step bounds its reading with one deadline, tuning_deadline=90")
        if short != step:
            saved_step, step = step, short
            began = time.monotonic()
            r, recs = gate_tail("scheduled", "step_done a-test pass", LOKI_ADDR=f"http://127.0.0.1:{slow.server_address[1]}")
            took = time.monotonic() - began
            step = saved_step
            check(r.returncode == 0 and "result=unread" in str(step_rec(recs)) and "no table within 2 s" in r.stderr and took < 12,
                  f"seeded: a slow Loki ends at the step's deadline as unread, not red ({r.returncode}, {took:.1f} s, {r.stderr.strip()!r})")
        slow.shutdown()

        # the real platform-record, strict as nixos:qa runs it: a field metrics/records.json does not list fails here
        real = f"python3 {ROOT}/pkgs/platform-record/platform_record.py"
        for extra, want in (("", 0), (" why=x", 2)):
            own = t / f"own-spool{want}"
            own.write_text(spool_text)
            line_call = 'result="$r" sha="$sha"\n'
            body = CT.replace("${lib.getExe record}", real).replace(line_call, line_call[:-1] + extra + "\n")
            env = {k: v for k, v in os.environ.items() if k not in ("LOKI_ADDR", "PLATFORM_LOKI_URL")}
            env.update(NIXOS_QA_TIMES=str(state / "nixos-qa-times"), PLATFORM_RECORD_SPOOL=str(own),
                       PLATFORM_RECORD_STRICT="1", PLATFORM_RECORD_SHIPPER="host", PLATFORM_RECORD_SCHEMA=str(ROOT / "metrics/records.json"))
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", f"sha=abc mode=scheduled\n{OUTCOMES}\n{body}\nsteps_end"],
                               cwd=ROOT, capture_output=True, text=True, env=env, check=False)
            last = own.read_text().splitlines()[-1]
            if want == 0:
                check(r.returncode == 0 and re.search(r" gate-step gate=nixos-qa step=check-tuning seconds=\d+ result=pass sha=abc$", last),
                      f"the step's record passes the real platform-record's strict schema ({r.returncode}, {last!r}, {r.stderr.strip()!r})")
            else:
                check(r.returncode == 2 and "why" in r.stderr and "step=check-tuning" not in last,
                      f"seeded: a field the schema does not list fails the strict record, and so this test ({r.returncode}, {r.stderr.strip()!r})")

# the scheduled gate's unit on acer gives the step the fleet's Loki, so it reads 7 days, not this host's spool: its two
# attributes evaluated, not a toplevel build
out = subprocess.run(["nix", "eval", "--json", f"{ROOT}#nixosConfigurations.acer-swift.config", "--apply",
                      "c: { env = c.systemd.services.scheduled-gate.environment.LOKI_ADDR or null; url = c.sam.fleet.listeners.loki.url; }"],
                     capture_output=True, text=True, check=False)
unit = json.loads(out.stdout) if out.returncode == 0 else {}
check(unit.get("env") is not None and unit.get("env") == unit.get("url"),
      f"acer's scheduled-gate unit sets LOKI_ADDR to the fleet's Loki listener ({unit or out.stderr[-400:]})")

nodes = subprocess.run(["nix", "eval", "--json", "--no-write-lock-file", f"{ROOT}#deploy.nodes", "--apply", "builtins.attrNames"],
                       capture_output=True, text=True)
configs = subprocess.run(["nix", "eval", "--json", "--no-write-lock-file", f"{ROOT}#nixosConfigurations", "--apply", "builtins.attrNames"],
                         capture_output=True, text=True)
check(nodes.returncode == 0 and configs.returncode == 0
      and all(k in json.loads(nodes.stdout) and k in json.loads(configs.stdout) for k in EXPECTED),
      f"every samExpected key is a real nixosConfigurations host with a deploy node ({sorted(EXPECTED)}, {nodes.stderr[-200:]})")

finish()
