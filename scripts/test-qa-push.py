"""nixos:qa's step runner, seeded with two red steps: a manual run ends at the first, a scheduled one runs every step and
ends red naming each; a step that reads a red probe is skipped, not red. The eval record (scripts/eval_record.py): the
push eval and the flake check record a pass on a clean tree, the flake check reads it for its flake show (seeded:
NIXOS_EVAL_RECORD=0, another nix, another tree, corrupt, dirty, failed)."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
failed = 0
# a nix that only says its version, for the eval record's key (scripts/eval_record.py)
NIX_STUB = '#!/usr/bin/env bash\n[ "$1" = --version ] && echo "${NIX_STUB_VERSION:-nix (Nix) 2.0-test}"\n'
NIXV = "nix (Nix) 2.0-test"


def check(ok, what):
    global failed
    print(("PASS: " if ok else f"FAIL (scripts/{__file__.rsplit('/', 1)[-1]}): ") + what)
    failed += not ok


src = (ROOT / "devenv.nix").read_text()
lh = re.search(r"\n  lightHeld = ''\n(.*?)\n  '';\n", src, re.DOTALL)
if not lh:
    sys.exit("FAIL (scripts/test-qa-push.py): lightHeld not found in devenv.nix")
LIGHT_HELD = textwrap.dedent(lh.group(1)).replace("''${", "\0d").replace("${pkgs.util-linux}/bin/flock", "flock")
env = {k: v for k, v in os.environ.items()
       if not k.startswith(("GIT_", "PRE_COMMIT_", "NIXOS_QA_", "PLATFORM_RECORD_", "HEAVY_LOCK_"))
       and k not in ("GATE_PROBE", "WORK_LOCKS_HELD", "NIXOS_EVAL_RECORD", "NIX_STUB_VERSION")}
# nixos:qa's step runner (timed, stepOutcomes and the probe step in devenv.nix) on stub steps: A passes, B and D fail, C
# reads the probe (exits 77 when it is red, as scripts/gate_probe.py does); the probe passes or fails as PROBE_RC says
tm = re.search(r'\n  timed = lib\.concatMapStringsSep "\\n" \(g: \'\'\n(.*?)\n  \'\'\);\n', src, re.DOTALL)
so = re.search(r"\n  stepOutcomes = \'\'\n(.*?)\n  \'\';\n", src, re.DOTALL)
qm = re.search(r'\n  qa =\s+gate\s+"nixos-qa".*?\'\'\n(.*?)\n *\'\';\n', src, re.DOTALL)
pb = re.search(r"\n( *\$\{lightHeld\}\n *probe_out\(\).*?\n *fi\n)", qm.group(1), re.DOTALL) if qm else None
check(tm is not None and so is not None and pb is not None and "${stepOutcomes}" in qm.group(1) and qm.group(1).rstrip().endswith("steps_end"),
      "timed, stepOutcomes and the probe step found in devenv.nix; nixos:qa defines the outcomes and ends with steps_end")
qbody = qm.group(1) if qm else ""
check("\nexec 1>&2\n" in textwrap.dedent(qbody) and qbody.find("exec 1>&2") < qbody.find("${stepOutcomes}"),
      "nixos:qa sends its steps' stdout to stderr before the first step: devenv tasks keeps a failed task's last 1000 "
      "stdout lines only, so a red step's FAIL line further up never reached the scheduled gate's journal")
sr = re.search(r'\n  stepRun = gate "nixos-step" \[ \] \'\'\n(.*?)\n  \'\';\n', src, re.DOTALL)
check(sr is not None and "\nexec 1>&2\n" in textwrap.dedent(sr.group(1)) and sr.group(1).find("exec 1>&2") < sr.group(1).find("case "),
      "nixos:step (the rerun ScheduledGateRed prints) sends the step's stdout to stderr too, before it runs the step")
if tm and so and pb:
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        recs = t / "records"
        steps = {"A": "exit 0", "B": "exit 1", "C": '[ "${GATE_PROBE:-}" != red ] || exit 77; exit 0', "D": "exit 1"}
        for n, body in {**steps, "probe": 'echo "$n" >> /dev/null; exit "${PROBE_RC:-0}"', "record": f'echo "$*" >> {recs}'}.items():
            (t / n).write_text(f"#!/usr/bin/env bash\necho {n} >> {t}/ran\n{body}\n")
            (t / n).chmod(0o755)
        (t / "light").touch()

        def unnix(text):
            return (textwrap.dedent(text).replace("${lib.getExe record}", str(t / "record")).replace("\'\'${", "${"))
        timed_steps = "".join(unnix(tm.group(1)).replace("${lib.getExe g}", str(t / n)).replace("${g.name}", n) + "\n" for n in steps)
        probe_step = (unnix(pb.group(1)).replace("${lightHeld}", LIGHT_HELD.replace("\0d", "${").replace("/run/work-locks/light-work.lock", str(t / "light")))
                      .replace("${lib.getExe probe}", str(t / "probe")).replace("${probe.name}", "nixos-gate-probe")
                      .replace("nix eval --json .#nixosConfigurations --apply builtins.attrNames", "echo []"))
        script = t / "runner.sh"
        body = "#!/usr/bin/env bash\nset -euo pipefail\nmode=$1 sha=abc\n" + unnix(so.group(1)) + "\n" + probe_step + timed_steps + "steps_end\n"
        left = re.findall(r"\$\{(?!GATE_PROBE|NIXOS_QA|NIXOS_QA_MODE|WORK_LOCKS_HELD|cap|#red|red|PROBE_RC)[^}]*\}", body)
        check(left == [], f"the step runner has no Nix interpolation the test does not stub ({left})")
        script.write_text(body)

        def runner(mode, **extra):
            for f in (recs, t / "ran"):
                f.write_text("")
            r = subprocess.run(["bash", str(script), mode], env={**env, **extra}, capture_output=True, text=True, check=False)
            results = [(line.split("step=")[1].split()[0], line.split("result=")[1].split()[0])
                       for line in recs.read_text().splitlines() if "gate-step" in line]
            return r.returncode, results, [x for x in (t / "ran").read_text().split() if x != "record"], r.stderr

        rc, res, ran, err = runner("scheduled")
        check(rc == 1 and res == [("nixos-gate-probe", "pass"), ("A", "pass"), ("B", "fail"), ("C", "pass"), ("D", "fail")]
              and "2 red step(s): B D" in err,
              f"seeded: a scheduled run with two red steps runs every step, records each, and ends red naming both ({rc}, {res}, {err.strip()})")
        rc, res, ran, err = runner("manual")
        check(rc == 1 and res == [("nixos-gate-probe", "pass"), ("A", "pass"), ("B", "fail")] and ran == ["probe", "A", "B"],
              f"seeded: a manual run stops at its first red step ({rc}, {res}, {ran})")
        rc, res, ran, err = runner("scheduled", PROBE_RC="1")
        check(rc == 1 and res == [("nixos-gate-probe", "fail"), ("A", "pass"), ("B", "fail"), ("C", "skipped"), ("D", "fail")]
              and "3 red step(s): nixos-gate-probe B D" in err and "C skipped: it reads the gate probe" in err,
              f"seeded: a red probe in a scheduled run: the step reading it is skipped and said so, the rest run ({rc}, {res}, {err.strip()})")
        rc, res, ran, err = runner("manual", PROBE_RC="1")
        check(rc == 1 and res == [("nixos-gate-probe", "fail")] and ran == ["probe"],
              f"seeded: a red probe ends a manual run, recorded as such ({rc}, {res}, {ran})")
        (t / "C").write_text(f"#!/usr/bin/env bash\necho C >> {t}/ran\nexit 77\n")
        rc, res, ran, err = runner("scheduled")
        check(rc == 1 and ("C", "fail") in res, f"a 77 while the probe passed is red, not skipped ({res})")
        for n in ("B", "C", "D"):
            (t / n).write_text(f"#!/usr/bin/env bash\necho {n} >> {t}/ran\nexit 0\n")
        rc, res, ran, err = runner("scheduled")
        check(rc == 0 and all(r == "pass" for _, r in res) and len(res) == 5, f"every step green: the run passes ({rc}, {res})")

# devenvFresh on its own, with the hashes Nix would bake in (builtFrom) and sha256sum on a throwaway tree
fm = re.search(r"\n  devenvFresh = gate \"nixos-devenv-fresh\" \[ pkgs.coreutils \] ''\n(.*?)\n *'';\n", src, re.S)
bm = re.search(r"\n  builtFrom =.*?\[(.*?)\];", src, re.S)
check(fm is not None and bm is not None and re.findall(r"\./(\S+)", bm.group(1)) == ["devenv.nix", "devenv.yaml", "devenv.lock", "devenv.local.nix", "devenv.local.yaml"],
      "devenvFresh and builtFrom found in devenv.nix; builtFrom covers devenv.nix, devenv.yaml, devenv.lock and the local overrides devenv loads")
if fm and bm:
    import hashlib
    fbody = textwrap.dedent(fm.group(1)).replace("''${", "${")
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        files = {"devenv.nix": "{ }\n", "devenv.yaml": "inputs: {}\n", "devenv.lock": "{}\n"}
        for n, c in files.items():
            (t / n).write_text(c)
        # built with no devenv.local.yaml and a devenv.local.nix, as builtFrom writes them (absent: not there at build)
        (t / "devenv.local.nix").write_text("{ env.X = \"1\"; }\n")
        built = {**{n: hashlib.sha256(c.encode()).hexdigest() for n, c in files.items()},
                 "devenv.local.nix": hashlib.sha256((t / "devenv.local.nix").read_bytes()).hexdigest(), "devenv.local.yaml": "absent"}
        pairs = " ".join(f"{n}={h}" for n, h in built.items())
        script = t / "fresh.sh"
        left = re.findall(r"\$\{(?!pair|have|1:-)[^}]*\}", fbody.replace("${builtFrom}", ""))
        check(left == [], f"devenvFresh has no interpolation besides builtFrom ({left})")
        script.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + fbody.replace("${builtFrom}", pairs) + "\n")

        def fresh_run():
            r = subprocess.run(["bash", str(script)], cwd=t, capture_output=True, text=True)
            return r.returncode, r.stderr
        rc, err = fresh_run()
        check(rc == 0 and err == "", f"devenvFresh passes a tree whose devenv files are the ones it was built from ({rc}: {err.strip()})")
        (t / "devenv.lock").write_text('{"nodes": {}}\n')
        rc, err = fresh_run()
        check(rc == 1 and "refused" in err and " devenv.lock " in err and "devenv.nix" not in err and "devenv shell -- true" in err,
              f"seeded: a changed devenv.lock is refused, naming it and how to re-enter ({rc}: {err.strip()})")
        (t / "devenv.lock").write_text(files["devenv.lock"])
        (t / "devenv.yaml").unlink()
        rc, err = fresh_run()
        check(rc == 1 and "devenv.yaml" in err, f"seeded: a missing devenv.yaml is refused, not passed ({rc}: {err.strip()})")
        (t / "devenv.yaml").write_text(files["devenv.yaml"])
        rc, err = fresh_run()
        check(rc == 0, f"the local overrides as built (devenv.local.nix present, devenv.local.yaml absent) pass ({rc}: {err.strip()})")
        (t / "devenv.local.nix").write_text("{ env.X = \"2\"; }\n")
        rc, err = fresh_run()
        check(rc == 1 and "devenv.local.nix" in err, f"seeded: an edited devenv.local.nix is refused ({rc}: {err.strip()})")
        (t / "devenv.local.nix").unlink()
        rc, err = fresh_run()
        check(rc == 1 and "devenv.local.nix" in err, f"seeded: a devenv.local.nix removed since the build is refused ({rc}: {err.strip()})")
        (t / "devenv.local.nix").write_text("{ env.X = \"1\"; }\n")
        (t / "devenv.local.yaml").write_text("inputs: {}\n")
        rc, err = fresh_run()
        check(rc == 1 and "devenv.local.yaml" in err and "devenv.local.nix" not in err,
              f"seeded: a devenv.local.yaml created after the build (absent then) is refused ({rc}: {err.strip()})")
        (t / "devenv.local.yaml").unlink()
        # the hook's case: the pushed commit's worktree has no local overrides (untracked), the entered checkout has them
        pushed = t / "pushed"
        pushed.mkdir()
        for n, c in files.items():
            (pushed / n).write_text(c)
        r = subprocess.run(["bash", str(script), str(t)], cwd=pushed, capture_output=True, text=True)
        check(r.returncode == 0, f"a pushed worktree without the untracked local overrides passes when the entered checkout has them as built ({r.returncode}: {r.stderr.strip()})")
        r = subprocess.run(["bash", str(script)], cwd=pushed, capture_output=True, text=True)
        check(r.returncode == 1 and "devenv.local.nix" in r.stderr,
              f"seeded: without the entered checkout the same worktree is refused (its devenv.local.nix is not there) ({r.returncode})")


# pkgsRuffLint on its own, over every pkgs/<name>/package.nix as written, under a nix whose build of ruff prints a ruff
# that logs where it ran and with what
sm = re.search(r"\n  pkgsRuffLint =\s+gate\s+\"nixos-lint-pkgs-ruff\".*?''\n(.*?)\n *'';\n", src, re.S)
check(sm is not None, "pkgsRuffLint found in devenv.nix")
if sm:
    sbody = textwrap.dedent(sm.group(1)).replace("''${", "${")
    check(sbody.count("/run/work-locks/light-work.lock") == 2, "pkgsRuffLint takes the light lock by its one path")
    check(re.findall(r"\$\{(?!#?lines|#?calls|argv|dir%|lock\[|WORK_LOCKS_HELD:-)[^}]*\}", sbody) == [], "pkgsRuffLint has no Nix interpolation")
    # its ruff is nixpkgs#ruff from the pushed flake.lock, the one package.nix gets from pkgs while no overlay sets it
    for f in ("flake-modules/overlays.nix",):
        check(not re.search(r"\bruff\b", (ROOT / f).read_text()), f"{f} does not override ruff, so nixpkgs#ruff is pkgs.ruff")
    pkgs = {d.name: (d / "package.nix").read_text() for d in sorted((ROOT / "pkgs").iterdir()) if (d / "package.nix").exists()}
    want = {n: [["check", "--isolated", *ln.split()[2:]] for ln in text.splitlines() if ln.strip().startswith("ruff check ")]
            for n, text in pkgs.items()}
    want = {n: w for n, w in want.items() if w}
    six = {"nixos-textfile", "flake-check", "scorecard", "platform-record", "exec-pool-push-filter"}
    check(six | {"scheduled-gate"} <= set(want), f"every package whose build runs ruff is found from its package.nix ({sorted(want)})")
    NIX_ARGS = ["build", "--no-link", "--print-out-paths", "--inputs-from", ".", "nixpkgs#ruff^out"]
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        (t / "ruffpkg/bin").mkdir(parents=True)
        (t / "ruffpkg/bin/ruff").write_text(
            f'#!/usr/bin/env bash\nprintf "%s %s\\n" "${{PWD#{t}/pkgs/}}" "$*" >> "{t}/ruff-log"\nexit "${{RUFF_RC:-0}}"\n')
        (t / "bin").mkdir()
        # the nix build as it runs: its arguments, then whether the light lock is held and its WORK_LOCKS_HELD
        (t / "light.lock").touch()
        (t / "bin/nix").write_text(
            f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{t}/nix-log"\n'
            f'{{ flock -n "{t}/light.lock" true && echo free || echo held; echo "${{WORK_LOCKS_HELD:-}}"; }} | paste -sd" " >> "{t}/nix-lock"\n'
            f'echo "{t}/ruffpkg"\nexit "${{NIX_RC:-0}}"\n')
        for f in (t / "ruffpkg/bin/ruff", t / "bin/nix"):
            f.chmod(0o755)
        (t / "lint.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\n"
                                   + sbody.replace("/run/work-locks/light-work.lock", str(t / "light.lock")) + "\n")

        def lint_run(*dirs, change=None, **extra):
            """the lint on a tree holding every package.nix, change mapping one name to its text (None: no dir)"""
            subprocess.run(["rm", "-rf", str(t / "pkgs")], check=True)
            for n, text in {**pkgs, **(change or {})}.items():
                if text is not None:
                    (t / "pkgs" / n).mkdir(parents=True)
                    (t / "pkgs" / n / "package.nix").write_text(text)
            (t / "ruff-log").write_text("")
            (t / "nix-log").write_text("")
            (t / "nix-lock").write_text("")
            r = subprocess.run(["bash", str(t / "lint.sh"), *dirs], cwd=t, capture_output=True, text=True,
                               env={**os.environ, "PATH": f"{t}/bin:{os.environ['PATH']}", **extra})
            ran = [(ln.split()[0], ln.split()[1:]) for ln in (t / "ruff-log").read_text().splitlines()]
            return r.returncode, ran, [ln.split() for ln in (t / "nix-log").read_text().splitlines()], r.stderr
        for n, w in want.items():
            rc, ran, nix, err = lint_run(f"pkgs/{n}/")
            check(rc == 0 and ran == [(n, a) for a in w] and nix == [NIX_ARGS],
                  f"SL {n}: its {len(w)} ruff line(s) run in its dir with its flags plus --isolated, under nixpkgs#ruff ({rc}, {ran}, {nix}, {err.strip()})")
        check((t / "nix-lock").read_text() == "held 1\n", f"SL its nix build runs under the light lock ({(t / 'nix-lock').read_text()!r})")
        lint_run("pkgs/flake-check", WORK_LOCKS_HELD="1")
        check((t / "nix-lock").read_text() == "free 1\n",
              f"SL with WORK_LOCKS_HELD (a caller holds it) the lock is not taken again ({(t / 'nix-lock').read_text()!r})")
        (t / "light.lock").unlink()
        rc, ran, _, _ = lint_run("pkgs/flake-check")
        check(rc == 0 and len(ran) == 2 and (t / "nix-lock").read_text() == "free 1\n",
              f"SL a host without the light lock builds ruff unlocked ({rc}, {(t / 'nix-lock').read_text()!r})")
        (t / "light.lock").touch()
        rc, ran, _, err = lint_run("pkgs/flake-check", NIX_RC="1")
        check(rc == 1 and ran == [] and "no ruff from the flake.lock's nixpkgs" in err,
              f"SL seeded: a failed ruff build fails the lint, naming it ({rc}, {err.strip()})")
        rc, ran, nix, err = lint_run()
        check(rc == 0 and ran == [(n, a) for n, w in want.items() for a in w] and nix == [NIX_ARGS],
              f"SL no argument: every package's ruff lines, ruff built once ({rc}, {len(ran)} run(s), {nix}, {err.strip()})")
        bare = [n for n in pkgs if n not in want]
        rc, ran, nix, _ = lint_run(*(f"pkgs/{n}/" for n in bare))
        check(bare and rc == 0 and ran == [] and nix == [],
              f"SL a package with no ruff in its build ({', '.join(bare)}) selects none, and builds no ruff ({rc}, {ran}, {nix})")
        hl = pkgs["flake-check"]
        first = [ln for ln in hl.splitlines() if ln.strip().startswith("ruff check ")][0]
        rc, ran, _, err = lint_run("pkgs/flake-check", RUFF_RC="1")
        check(rc == 1 and len(ran) == 1, f"SL seeded: ruff refusing the first line fails the lint ({rc}, {ran})")
        opts = first + "\n" + first.replace("ruff check --no-cache", "ruff --no-cache check")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, opts)})
        check(rc == 1 and ran == [] and "3 ruff check call(s), 2 of them" in err,
              f"SL seeded: a ruff call with options before check is counted, so the lint refuses it ({rc}, {err.strip()})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace("ruff check", "${lib.getExe ruff} check")})
        check(rc == 1 and ran == [] and "2 ruff check call(s), 0 of them" in err,
              f"SL seeded: a check phase whose ruff lines it cannot read fails, not passes ({rc}, {err.strip()})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, first.replace("ruff check", "cd . && ruff check"))})
        check(rc == 1 and ran == [] and "2 ruff check call(s), 1 of them" in err,
              f"SL seeded: one ruff line in another shape fails the lint, not just that line unlinted ({rc}, {err.strip()})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, "    ruff \\\n      check --select B flake_check.py")})
        check(rc == 0 and ran[0] == ("flake-check", ["check", "--isolated", "--select", "B", "flake_check.py"]),
              f"SL a ruff call continued on the next line is one call, linted as the shell joins it ({rc}, {ran}, {err.strip()})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, first + "\n    ruff format --check flake_check.py")})
        check(rc == 1 and ran == [] and "3 ruff check call(s), 2 of them" in err,
              f"SL seeded: a ruff format --check is counted, so the lint refuses it ({rc}, {err.strip()})")
        for shape in ('checkPhase = "ruff check";', "preCheck = ''ruff check'';", "ruff check; pytest"):
            rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, first + "\n    " + shape)})
            check(rc == 1 and ran == [] and "3 ruff check call(s), 2 of them" in err,
                  f"SL seeded: a call ending at a quote or ; is counted ({shape}: {rc}, {err.strip()})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, "    # a note \\\n" + first)})
        check(rc == 0 and len(ran) == 2, f"SL a comment ending in a backslash does not swallow the next line's call ({rc}, {ran})")
        rc, ran, _, err = lint_run("pkgs/flake-check", change={"flake-check": hl.replace(first, "    # ruff check runs here\n" + first)})
        check(rc == 0 and len(ran) == 2, f"SL a comment line naming ruff check is no call ({rc}, {ran}, {err.strip()})")
        rc, ran, _, _ = lint_run("pkgs/flake-check", change={"flake-check": hl.replace("--select E,F,W,I,UP,B", '--select "E,F" *.py')})
        check(rc == 0 and ran[1][1][-3:] == ['"E,F"', "*.py", "flake_check.py"],
              f"SL quotes and globs reach ruff literally, never through a shell ({ran})")
        rc, ran, nix, _ = lint_run("pkgs/flake-check/", change={"flake-check": None})
        check(rc == 0 and ran == [] and nix == [], f"SL a package the push deletes has nothing to lint ({rc}, {ran})")


# The flake check (flakeCheck in devenv.nix) refuses to run on lenovo when a check is a VM test (it has a driver,
# whatever its name), and builds them elsewhere: nix and uname stubbed, a fake flake with one VM check ("rebind") and
# one plain check.
fc = re.search(r"\n  flakeCheck =\s+gate\s+\"nixos-flake-check\".*?''\n(.*?)\n *'';\n", src, re.S)
check(fc is not None, "flakeCheck found in devenv.nix")
if fc:
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        calls = t / "calls"
        # the kinds the step expects (flake-output-kinds.json), so adding one there does not break this test
        kinds = json.loads((ROOT / "scripts/flake-output-kinds.json").read_text())
        names = {"nixosConfigurations": ["h1"], "formatter": [], "packages": [], "checks": ["x86_64-linux"],
                 "checks.x86_64-linux": ["rebind", "plain"]}
        (t / "nix").write_text("#!/usr/bin/env python3\nimport json, sys\na = sys.argv[1:]\n"
                               f"open({str(calls)!r}, 'a').write(' '.join(a) + '\\n')\n"
                               f"names = {names!r}\n"
                               "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
                               f"if a[:2] == ['flake', 'show']: print(json.dumps({{k: 0 for k in {kinds!r}}}))\n"
                               "elif '--expr' in a: print('x86_64-linux', end='')\n"
                               "elif any('? driver' in x for x in a): print(json.dumps(['rebind']))\n"
                               "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
                               "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/x-' + attr[:-8] + '.drv', end='')\n")
        for host in ("lenovo-21CB001PMX", "msi-ms7758"):
            (t / "uname").write_text(f"#!/usr/bin/env bash\necho {host}\n")
            for f in ("nix", "uname"):
                (t / f).chmod(0o755)
            calls.write_text("")
            body = textwrap.dedent(fc.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "uname"))
            heavy = re.search(r'\n *gateHeavy = "([^"]*)";\n', src)
            body = body.replace("${gateHeavy}", heavy.group(1) if heavy else "").replace("''$", "$")
            # every built check writes a gate-step record; this test reads only what is built. No eval record: the cwd
            # is this checkout (its own cases are below)
            body = body.replace("${lib.getExe record}", "true").replace("${lib.getExe evalRecord}", "false")
            body = body.replace("${lib.getExe flakeShow}", "nix flake show --json --all-systems --no-write-lock-file")
            body = body.replace("${flakeKinds}", json.dumps(kinds, separators=(",", ":")))
            run = subprocess.run(["bash", "-euo", "pipefail", "-c", body], capture_output=True, text=True,
                                 env={**os.environ, "PATH": f"{t}:{os.environ['PATH']}"})
            built = [c for c in calls.read_text().splitlines() if c.startswith("build ") and "--dry-run" not in c]
            vm_built = any("rebind" in c for c in built)
            if host.startswith("lenovo"):
                hosts_evaluated = any("toplevel" in c for c in calls.read_text().splitlines())
                check(run.returncode != 0 and not built and not hosts_evaluated
                      and "refused on lenovo: rebind boot a QEMU VM" in run.stderr,
                      f"on lenovo the gate fails, builds nothing and names the VM check ({run.returncode}, {run.stderr[-300:]!r})")
            else:
                check(run.returncode == 0 and vm_built and "refused" not in run.stderr,
                      f"on msi the VM check is booted ({run.stderr[-300:]!r})")


# the push eval (pushEval) and the flake check (flakeCheck) as writers and readers of the eval record
# (scripts/eval_record.py), each on a throwaway repository with nix stubbed: a pass on a clean tree is recorded with
# its output kinds (and the flake check's host toplevels); a failure or a dirty checkout records nothing; the flake
# check's flake show is not run for a recorded tree, unless NIXOS_EVAL_RECORD=0, the checkout is dirty, or the record is
# another tree's; recorded kinds that differ from flakeKinds still fail the step
pe = re.search(r"\n  pushEval =\s+gate\s+\"nixos-push-eval\".*?''\n(.*?)\n *'';\n", src, re.DOTALL)
fs = re.search(r"\n  flakeShow =\s+gate\s+\"nixos-flake-show\".*?''\n(.*?)\n *'';\n", src, re.DOTALL)
check(pe is not None and fc is not None and fs is not None, "pushEval, flakeCheck and flakeShow found in devenv.nix")
if pe and fc and fs:
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        kinds = json.loads((ROOT / "scripts/flake-output-kinds.json").read_text())
        flake_kinds = json.dumps(sorted(kinds), separators=(",", ":"))
        calls, recs = t / "calls", t / "records"
        drv = "/nix/store/" + "d" * 32 + "-nixos-system-h1.drv"
        (t / "bin").mkdir()
        (t / "bin/nix").write_text(
            "#!/usr/bin/env python3\nimport json, os, subprocess, sys\na = sys.argv[1:]\n"
            f"if a == ['--version']: print(os.environ.get('NIX_STUB_VERSION', {NIXV!r})); sys.exit()\n"
            f"open({str(calls)!r}, 'a').write(' '.join(a) + '\\n')\n"
            f"names = {{'nixosConfigurations': ['h1'], 'formatter': [], 'packages': [], 'checks': ['x86_64-linux'], 'checks.x86_64-linux': ['plain']}}\n"
            "attr = next((x[2:] for x in a if x.startswith('.#')), '')\n"
            f"held = subprocess.run(['flock', '-n', {str(t / 'light')!r}, 'true']).returncode != 0\n"
            "if a[:1] == ['eval'] and a[-1].endswith('#checks') and json.load(open(a[-1][:-7] + '/shard.json')) == 'list':\n"
            f"    open({str(t / 'lanes')!r}, 'a').write('list ' + str(held) + ' ' + os.environ.get('WORK_LOCKS_HELD', '') + chr(10))\n"
            "    print(json.dumps({'x86_64-linux': ['plain', 'big'] + ['c%d' % i for i in range(7)], 'aarch64-linux': []})); sys.exit()\n"
            "if a[:2] == ['flake', 'show'] and a[-3:-1] == ['target', '.']:\n"
            f"    open({str(t / 'lanes')!r}, 'a').write(str(held) + ' ' + os.environ.get('WORK_LOCKS_HELD', '') + ' ' + os.environ.get('GC_MAXIMUM_HEAP_SIZE', '-') + chr(10))\n"
            "    s = json.load(open(os.path.join(a[-1], 'shard.json')))\n"
            "    if s and len(s['names']) > 1 and os.environ.get('BATCH_OOM'): print('error: out of memory', file=sys.stderr); sys.exit(1)\n"
            f"    ks = os.environ.get('KINDS', ' '.join({kinds!r})).split()\n"
            "    print(json.dumps({k: 0 for k in ks if k != 'checks'} if s is None else {'checks': {s['system']: {n: {'name': n} for n in s['names']}}}))\n"
            "    sys.exit(int(os.environ.get('SHOW_RC', 0)) if os.environ.get('SHOW_FAIL') is None or (s and os.environ['SHOW_FAIL'] in s['names']) else 0)\n"
            "if a[:1] == ['build'] and '--dry-run' not in a: sys.exit(int(os.environ.get('BUILD_RC', 0)))\n"
            "if '--expr' in a: print('x86_64-linux', end='')\n"
            "elif any('? driver' in x for x in a): print('[]')\n"
            "elif 'builtins.attrNames' in a: print(json.dumps(names.get(attr, [])))\n"
            f"elif a[:2] == ['eval', '--raw'] and attr.endswith('toplevel.drvPath'): print({drv!r}, end='')\n"
            "elif a[:2] == ['eval', '--raw'] and attr.endswith('.drvPath'): print('/nix/store/' + 'e' * 32 + '-c.drv', end='')\n")
        (t / "bin/nix-store").write_text("#!/usr/bin/env bash\nexit 0\n")
        (t / "bin/uname").write_text("#!/usr/bin/env bash\necho msi-ms7758\n")
        (t / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{recs}"\n')
        evr = t / "eval-record"
        evr.write_text(f'#!/usr/bin/env bash\nexec python3 {ROOT}/scripts/eval_record.py "$@"\n')
        for f in (t / "bin/nix", t / "bin/nix-store", t / "bin/uname", t / "record", evr):
            f.chmod(0o755)
        heavy = re.search(r'\n *gateHeavy = "([^"]*)";\n', src)
        show = t / "flake-show"
        (t / "light").touch()
        show.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + textwrap.dedent(fs.group(1))
                        .replace("${lightHeld}", LIGHT_HELD.replace("\0d", "${").replace("/run/work-locks/light-work.lock", str(t / "light")))
                        .replace("${./scripts/flake-show-shard.nix}", str(ROOT / "scripts/flake-show-shard.nix")).replace("''$", "$"))
        show.chmod(0o755)

        def body_of(m):
            return (textwrap.dedent(m.group(1)).replace("${pkgs.coreutils}/bin/uname", str(t / "bin/uname"))
                    .replace("${gateHeavy}", heavy.group(1) if heavy else "").replace("${lib.getExe record}", str(t / "record"))
                    .replace("${lib.getExe evalRecord}", str(evr)).replace("${lib.getExe flakeShow}", str(show)).replace("${flakeKinds}", json.dumps(kinds, separators=(",", ":")))
                    .replace("''$", "$"))
        bodies = {"push": body_of(pe), "flake": body_of(fc)}
        left = {k: re.findall(r"\$\{(?:lib|pkgs|flakeKinds|gateHeavy|\./)[^}]*\}", b) for k, b in {**bodies, "show": show.read_text()}.items()}
        check(not any(left.values()), f"pushEval and flakeCheck have no Nix interpolation this test does not stub ({left})")
        pr = t / "repo"
        pr.mkdir()
        genv = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in ("NIXOS_EVAL_RECORD", "NIXOS_QA_TOPLEVELS", "WORK_LOCKS_HELD")}
        (t / "tmp").mkdir()
        genv.update(PATH=f"{t / 'bin'}:{os.environ['PATH']}", XDG_STATE_HOME=str(t / "state"), HOME=str(t), TMPDIR=str(t / "tmp"), GIT_CONFIG_NOSYSTEM="1",
                    GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for a in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *a], cwd=pr, env=genv, check=True)
        (pr / "flake.nix").write_text("{ }\n")
        subprocess.run(["git", "add", "."], cwd=pr, env=genv, check=True)
        subprocess.run(["git", "commit", "-qm", "f"], cwd=pr, env=genv, check=True)
        ptree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=pr, env=genv, check=True, capture_output=True, text=True).stdout.strip()
        rfile = t / "state/nixos-eval-records" / f"{ptree}.json"

        def run_(which, **extra):
            calls.write_text(""), recs.write_text("")
            r = subprocess.run(["bash", "-euo", "pipefail", "-c", bodies[which]], cwd=pr, env={**genv, **extra}, capture_output=True, text=True, check=False)
            showed = any(c.startswith("flake show") for c in calls.read_text().splitlines())
            return r.returncode, showed, json.loads(rfile.read_text()) if rfile.exists() else None, r.stderr, recs.read_text()

        rc, showed, rec, err, _ = run_("push")
        check(rc == 0 and showed and rec == {"tree": ptree, "nix": NIXV, "flake_show": "ok", "flake_kinds": flake_kinds},
              f"PE a passing push eval on a clean tree records its flake show and output kinds ({rc}, {rec}, {err[-300:]!r})")
        shows = [c for c in calls.read_text().splitlines() if c.startswith("flake show")]
        lanes = (t / "lanes").read_text().splitlines()
        check(len(shows) == 3 and all(c.startswith("flake show --json --all-systems --no-write-lock-file --option allow-import-from-derivation false --override-input target . ") for c in shows),
              f"PE the checks are shown 8 to a nix process, the other outputs in one more, IFD off, their merged kinds recorded ({shows})")
        check(lanes == ["list True 1", "True 1 -", "True 1 3G", "True 1 3G"],
              f"PE the listing and each of those processes runs under the light lane, taken for it and marked as held, a batch under the 3G heap cap ({lanes})")
        (t / "lanes").unlink()
        rfile.unlink()
        waits = t / "waits"
        holder = subprocess.Popen(["flock", str(t / "light"), "sleep", "2"])
        while subprocess.run(["flock", "-n", str(t / "light"), "true"], check=False).returncode == 0:
            time.sleep(0.05)
        rc, showed, rec, err, _ = run_("push", NIXOS_LIGHT_WAITS=str(waits))
        holder.wait()
        check(rc == 0 and waits.read_text().strip() in ("1", "2", "3"), f"PE seeded: a held lane's wait is summed into NIXOS_LIGHT_WAITS ({rc}, {waits.read_text()!r})")
        rfile.unlink()
        (t / "lanes").unlink()
        rc, showed, rec, err, _ = run_("push", NIXOS_LIGHT_WAITS=str(waits), WORK_LOCKS_HELD="1")
        lanes = (t / "lanes").read_text().splitlines()
        check(rc == 0 and waits.read_text().strip() == "unknown" and lanes == ["list False 1", "False 1 -", "False 1 3G", "False 1 3G"],
              f"PE under a caller's hold the lane is not taken again, its wait unknown ({rc}, {waits.read_text()!r}, {lanes})")
        rfile.unlink()
        (t / "lanes").unlink()
        rc, showed, rec, err, _ = run_("push", BATCH_OOM="1", GC_MAXIMUM_HEAP_SIZE="9G")
        shows = [c for c in calls.read_text().splitlines() if c.startswith("flake show")]
        lanes = (t / "lanes").read_text().splitlines()
        check(rc == 0 and rec is not None and rec["flake_kinds"] == flake_kinds and len(shows) == 11
              and lanes[1:] == ["True 1 9G", "True 1 3G"] + ["True 1 -"] * 8 + ["True 1 3G"]
              and "failed under GC_MAXIMUM_HEAP_SIZE=3G: each of its checks in a process of its own" in err,
              f"PE seeded: a batch out of memory under its cap is shown again one check per process, uncapped, and the push eval passes ({rc}, {len(shows)}, {lanes}, {err[-300:]!r})")
        rfile.unlink()
        rc, showed, rec, err, _ = run_("push", SHOW_FAIL="big", SHOW_RC="137")
        check(rc == 137 and rec is None and 'nixos-flake-show: the flake show of {"system":"x86_64-linux","names":["big"]} exited 137' in err
              and "nixos-push-eval: a nix flake show was killed (SIGKILL)" in err,
              f"PE seeded: one check's process killed fails the push eval with its status, naming that check, and records nothing ({rc}, {rec}, {err[-400:]!r})")
        rc, showed, rec, err, _ = run_("push", SHOW_RC="1")
        check(rc != 0 and showed and rec is None, f"PE seeded: a failed push eval records nothing ({rc}, {rec})")
        (pr / "untracked").write_text("x\n")
        rc, showed, rec, err, _ = run_("push")
        (pr / "untracked").unlink()
        check(rc == 0 and rec is None, f"PE seeded: a dirty checkout (an untracked file) records nothing ({rc}, {rec})")
        rc, showed, rec, err, rr = run_("flake")
        check(rc == 0 and showed and rec == {"tree": ptree, "nix": NIXV, "flake_show": "ok", "flake_kinds": flake_kinds, "toplevel": {"h1": drv}}
              and "result=cached" not in rr,
              f"FC a miss: the flake check runs its flake show and records it with each host's toplevel ({rc}, {rec}, {err[-300:]!r})")
        rc, showed, rec, err, rr = run_("flake")
        check(rc == 0 and not showed and "flake show skipped: tree" in err and "(eval record; NIXOS_EVAL_RECORD=0 runs it)" in err
              and re.search(r"^gate-step gate=nixos-qa step=nixos-flake-check check=flake-output-kinds owner=msi-ms7758 seconds=0 result=cached ", rr, re.MULTILINE),
              f"FC a hit: no flake show, said so, and a cached gate-step record for it ({rc}, {err[-300:]!r}, {rr!r})")
        rc, showed, rec, err, rr = run_("flake", NIXOS_EVAL_RECORD="0")
        check(rc == 0 and showed, f"FC NIXOS_EVAL_RECORD=0: the flake show runs ({rc})")
        rc, showed, rec, err, rr = run_("flake", NIX_STUB_VERSION="nix (Nix) 9.9")
        check(rc == 0 and showed and rec["nix"] == "nix (Nix) 9.9", f"FC another nix's record is not used, and is replaced ({rc}, {rec})")
        rfile.write_text(json.dumps({**rec, "nix": NIXV, "flake_kinds": '["checks"]'}))
        rc, showed, rec, err, rr = run_("flake")
        check(rc == 1 and not showed and "flake outputs are [\"checks\"]: add the new kind" in err and "result=cached" not in rr,
              f"FC seeded: recorded kinds that differ from the step's still fail it, with no cached record ({rc}, {err[-300:]!r}, {rr!r})")
        rfile.write_text(json.dumps({"tree": ptree, "nix": NIXV, "flake_show": "ok", "flake_kinds": flake_kinds}))
        (pr / "flake.nix").write_text("{ dirty = 1; }\n")
        rc, showed, rec, err, rr = run_("flake")
        subprocess.run(["git", "checkout", "-q", "--", "flake.nix"], cwd=pr, env=genv, check=True)
        check(rc == 0 and showed and "toplevel" not in rec,
              f"FC seeded: a modified tracked file: the record is neither read nor written ({rc}, {rec})")
        other = t / "state/nixos-eval-records" / f"{'f' * 40}.json"
        rfile.rename(other)
        rc, showed, rec, err, rr = run_("flake")
        check(rc == 0 and showed, f"FC seeded: another tree's record is not used ({rc})")
        rfile.unlink()
        rc, showed, rec, err, rr = run_("flake", BUILD_RC="1")
        check(rc != 0 and rec is None, f"FC seeded: a failed flake check records nothing ({rc}, {rec})")
        check(list((t / "tmp").iterdir()) == [], f"the flake check leaves no temporary toplevels file ({list((t / 'tmp').iterdir())})")

tm = re.search(r"\n  timedRun = gate \"nixos-timed\" \[ pkgs.git \] ''\n(.*?)\n  '';\n", src, re.DOTALL)
check(tm is not None, "timedRun found in devenv.nix")
if tm:
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        (td / "record").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{td}/seen"\n')
        (td / "record").chmod(0o755)
        body = textwrap.dedent(tm.group(1)).replace("''${", "${").replace("${lib.getExe record}", str(td / "record"))
        check("${" not in body.replace("${lib", "") and "${lib" not in body, "timedRun: every Nix interpolation of its body is replaced by a stub")
        (td / "timed").write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body)
        for name, rc in (("nixos-lint-ok", 0), ("nixos-lint-bad", 3)):
            (td / name).write_text(f"#!/usr/bin/env bash\nexit {rc}\n")
            (td / name).chmod(0o755)
        for name, rc in (("nixos-lint-ok", 0), ("nixos-lint-bad", 3)):
            (td / "seen").write_text("")
            r = subprocess.run(["bash", str(td / "timed"), str(td / name)], cwd=td, capture_output=True, text=True)
            seen = (td / "seen").read_text().strip()
            check(r.returncode == rc and re.fullmatch(rf"gate-step gate=nixos-qa-push step={name} seconds=\d+ result={'pass' if rc == 0 else 'fail'} sha=.*", seen),
                  f"nixos-timed: {name} exits {rc}, one step record with its seconds and result ({r.returncode}, {seen!r})")

print(f"{failed} failed" if failed else "all passed")
sys.exit(1 if failed else 0)
