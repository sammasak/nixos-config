"""pkgs/flake-check on fake systemd-run, nix, git, devenv and platform-record, without Nix or systemd: ExecCondition's
skip and retry decisions; one capped unit per check, host and devenv task, serial, each in heavy.slice under MemoryMax=7G
or its --unit-cap and no swap, as the owner; the worktree removed only when it exists; exit 0 on a failed unit with every unit still run, the red in state.json in pkgs/daily-deploy's
schema and the gate-step and gate records (mode=scheduled); a failed git ls-remote skips with a line on stderr; the
module stops the check units with the service.
Run: python3 scripts/test-flake-check.py FLAKE_CHECK MODULE"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

HEAD, OTHER = "a" * 40, "b" * 40
SCHEMA = {"head", "result", "finished", "seconds", "step", "check", "green", "behind_since", "green_at",
          "green_deferred", "retried", "failed"}
FAKE = r'''import json, os, pathlib, subprocess, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps([name, *args]) + "\n")
if name == "systemd-run":
    cut = args.index("--")
    opts, cmd = args[:cut], args[cut + 1:]
    cwd = next(o.split("=", 1)[1] for o in opts if o.startswith("--working-directory="))
    mark = pathlib.Path(os.environ["FAKE_MARK"])
    try:
        fd = os.open(mark, os.O_CREAT | os.O_EXCL)
        os.close(fd)
    except FileExistsError:
        with open(log, "a") as f:
            f.write(json.dumps(["overlap"]) + "\n")
    try:
        rc = subprocess.run(cmd, cwd=cwd).returncode
    finally:
        mark.unlink(missing_ok=True)
    sys.exit(rc)
if name == "git":
    if args[0] == "ls-remote":
        if os.environ.get("FAKE_LS_REMOTE_FAIL"):
            print("fatal: unable to access 'https://example.invalid/r.git/'", file=sys.stderr)
            sys.exit(128)
        print(os.environ["FAKE_HEAD"] + "\trefs/heads/main")
    elif args[0] == "clone":
        pathlib.Path(args[-1], ".git").mkdir(parents=True)
    elif args[:2] == ["worktree", "add"]:
        pathlib.Path(args[-2]).mkdir(parents=True, exist_ok=True)
    sys.exit(0)
if name == "nix":
    target = next(a for a in args if "#" in a)
    systems = json.loads(os.environ["FAKE_SYSTEMS"])
    if target == ".#checks.x86_64-linux":
        print(json.dumps(sorted(json.loads(os.environ["FAKE_CHECKS"]))))
    elif target == ".#nixosConfigurations":
        print(json.dumps(sorted(systems)))
    elif target.endswith(".pkgs.stdenv.hostPlatform.system"):
        print(systems[target.split("#nixosConfigurations.")[1].split(".")[0]], end="")
    elif args[0] == "build" and target.startswith(".#checks."):
        sys.exit(int(target.rsplit(".", 1)[1] in os.environ.get("FAKE_FAIL", "").split()))
    sys.exit(0)
sys.exit(0)
'''


def runner(flake_check, t, *argv, **env):
    bins = pathlib.Path(t, "bin")
    if not bins.exists():
        bins.mkdir()
        for n in ("systemd-run", "git", "nix", "devenv", "platform-record"):
            (bins / n).write_text(f"#!{sys.executable}\n{FAKE}")
            (bins / n).chmod(0o755)
    log = pathlib.Path(t, "log")
    log.unlink(missing_ok=True)
    base = {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_LOG": str(log), "FAKE_MARK": str(pathlib.Path(t, "mark")),
            "FAKE_HEAD": HEAD, "FAKE_CHECKS": '["alpha", "beta"]',
            "FAKE_SYSTEMS": '{"pc": "x86_64-linux", "pi": "aarch64-linux"}'}
    p = subprocess.run([sys.executable, flake_check, *argv], env={**base, **env}, capture_output=True, text=True)
    entries = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return p.returncode, p.stderr, entries


def units(log):
    return [next(a.split("=", 1)[1] for a in e[1:] if a.startswith("--unit=")) for e in log if e[0] == "systemd-run"]


def records(log, kind):
    return [dict(a.split("=", 1) for a in e[2:]) for e in log if e[0] == "platform-record" and e[1] == kind]


def main():
    flake_check, module = sys.argv[1], pathlib.Path(sys.argv[2]).read_text()
    with tempfile.TemporaryDirectory() as t:
        state = pathlib.Path(t, "state")
        state.mkdir()
        common = ["--repo", "https://example.invalid/r.git", "--state", str(state)]
        sf = state / "state.json"

        def due(st, head=HEAD):
            sf.write_text(json.dumps(st))
            return runner(flake_check, t, "due", *common, FAKE_HEAD=head)[0]

        sf.unlink(missing_ok=True)
        check(runner(flake_check, t, "due", *common)[0] == 0, "due: no state yet runs")
        check(due({"head": HEAD, "result": "pass"}) == 1, "due: main unchanged since a green run skips")
        check(due({"head": OTHER, "result": "pass"}) == 0, "due: main moved past a green run runs")
        check(due({"head": HEAD, "result": "fail", "retried": False}) == 0, "due: a red head not yet retried runs once more")
        check(due({"head": HEAD, "result": "fail", "retried": True}) == 1, "due: a red head already retried skips")
        rc, err, _ = runner(flake_check, t, "due", *common, FAKE_LS_REMOTE_FAIL="1")
        check(rc == 1 and "git ls-remote" in err and "unable to access" in err and "Traceback" not in err,
              f"due: a failed git ls-remote skips and says so on stderr, the journal ({rc}, {err[-300:]!r})")

        sf.unlink()
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--devenv-task", "nixos:foo-test",
                              "--unit-cap", "check-alpha=10G", "--unit-cap", "check-x=9G")
        want = ["check-prepare", "check-list-checks", "check-list-hosts", "check-alpha", "check-beta",
                "check-toplevel-pc", "check-toplevel-pi", "check-devenv-foo-test"]
        check(rc == 0 and units(log) == want, f"green run: one unit per check, host and devenv task, in order ({rc}, {units(log)}, {err[-300:]!r})")
        runs = [e for e in log if e[0] == "systemd-run"]
        shape = ["--wait", "--collect", "--pipe", "-q", "--slice=heavy.slice", "MemorySwapMax=0", "User=owner"]
        check(runs and all(all(s in e for s in shape) for e in runs),
              f"every unit is --wait --collect --pipe -q in heavy.slice, MemorySwapMax=0, as the owner ({[e for e in runs if not all(s in e for s in shape)][:1]})")
        caps = {u: [a for a in e if a.startswith("MemoryMax=")] for u, e in zip(units(log), runs)}
        check(caps.pop("check-alpha") == ["MemoryMax=10G"] and all(c == ["MemoryMax=7G"] for c in caps.values()),
              f"a --unit-cap unit runs under its own MemoryMax, every other under 7G ({caps})")
        check("flake-check: --unit-cap for unknown unit check-x ignored" in err and "check-x" not in units(log),
              f"a --unit-cap for a unit the run never creates is named on stderr and ignored ({err[-300:]!r})")
        removes = [e for e in log if e[:3] == ["git", "worktree", "remove"]]
        check(not removes and ["git", "worktree", "prune"] in log,
              f"no worktree yet: prepare prunes and removes nothing, so git prints no fatal line ({removes})")
        check(not any(e[0] == "overlap" for e in log), "units run one at a time, never two at once")
        nix = [e[1:] for e in log if e[0] == "nix"]
        check(any(a[0] == "build" and a[-1].endswith("nixosConfigurations.pc.config.system.build.toplevel") for a in nix)
              and any(a[:2] == ["eval", "--raw"] and a[-1].endswith("nixosConfigurations.pi.config.system.build.toplevel.drvPath") for a in nix)
              and not any(a[0] == "build" and "nixosConfigurations.pi." in a[-1] for a in nix),
              "a host of the gate's system is built, another only evaluated")
        st = json.loads(sf.read_text())
        check(set(st) == SCHEMA and st["head"] == HEAD and st["result"] == "pass" and st["green"] == HEAD and st["failed"] == [],
              f"green run: state.json in daily-deploy's schema, head and green at main ({st})")
        steps, gates = records(log, "gate-step"), records(log, "gate")
        check(len(steps) == 5 and all(s["result"] == "pass" and s["head"] == HEAD and s["gate"] == "nixos-qa" for s in steps)
              and [s["check"] for s in steps[:2]] == ["alpha", "beta"],
              f"green run: one gate-step record per check, host and devenv task ({steps})")
        check(len(gates) == 1 and gates[0]["mode"] == "scheduled" and gates[0]["result"] == "pass" and gates[0]["head"] == HEAD,
              f"green run: one gate record, mode=scheduled ({gates})")

        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--unit-cap", "check-alpha")
        check(rc == 2 and "want UNIT=SIZE" in err and "Traceback" not in err and not units(log),
              f"a --unit-cap without =SIZE is argparse's error, before any unit ({rc}, {err[-300:]!r})")

        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", FAKE_HEAD=OTHER, FAKE_FAIL="alpha")
        st = json.loads(sf.read_text())
        check(rc == 0 and units(log)[-1] == "check-toplevel-pi" and "check-beta" in units(log),
              f"a failed unit: exit 0, the red is the records' and state's, the remaining units still run ({rc}, {units(log)})")
        check(st["result"] == "fail" and st["head"] == OTHER and (st["step"], st["check"]) == ("nixos-flake-check", "alpha")
              and st["failed"] == ["nixos-flake-check\talpha"] and st["green"] == HEAD and not st["retried"],
              f"a failed unit: state names its step and check, keeps the last green ({st})")
        check([g["result"] for g in records(log, "gate")] == ["fail"], "a failed unit: the gate record says fail")
        check(["git", "worktree", "remove", "--force", str(state / "tree")] in log,
              "a worktree from the last run: prepare removes it before adding main's")

        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", FAKE_HEAD=OTHER, FAKE_FAIL="alpha")
        check(rc == 0 and units(log) and json.loads(sf.read_text())["retried"], "a red head runs once more, marked retried")
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", FAKE_HEAD=OTHER, FAKE_FAIL="alpha")
        check(rc == 0 and not units(log), f"a red head already retried runs nothing ({rc}, {units(log)})")
    check("ExecStopPost = \"-${config.systemd.package}/bin/systemctl stop 'check-*.service'\";" in module,
          "a stopped or timed-out flake-check.service stops its check units (ExecStopPost; PartOf misses a start timeout)")
    check('"--unit-cap"' in module and 'unitCaps.check-rf-lab-boundary = lib.mkDefault "10G";' in module and "gib cap < gib cfg.sliceMax" in module,
          "the module passes unitCaps as --unit-cap, rf-lab-boundary at 10G, each held below sliceMax")
    finish()


if __name__ == "__main__":
    main()
