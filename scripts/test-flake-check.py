"""pkgs/flake-check on fake systemd-run, nix, git, devenv and platform-record, without Nix or systemd: ExecCondition's
skip and retry decisions; one capped unit per check, host and devenv task, serial, each in heavy.slice under MemoryMax=7G
and no swap, as the owner; the worktree removed only when it exists; exit 0 on a failed unit with every unit still run, the red in state.json in pkgs/deploy-due's
schema and the gate-step and gate records (mode=scheduled); a check's `same-toplevel HOST PATH` passes only when
check-toplevel-HOST printed PATH (seeded: another path fails step same-toplevel); a failed git ls-remote skips with a
line on stderr; the module stops the check units with the service. With --lock, the runner takes the
heavy-work lock once and holds it across units (#2073) until --lock-yield, then lets it go for a second between two
units so a waiter runs (#2324); under the default a review blocked meanwhile runs after the last unit,
through a failed unit too, and each gate-step record carries its wait_seconds, 0 after the first; a lock wait past
--lock-wait records a lock-timeout step and turns the gate red; ExecStart no longer wraps the whole run in flock. An --in-window host (asus's CUDA closure) while the
builder window's machines file is absent: built only when its dry run fetches everything, else deferred (exit 3,
result=deferred, green_deferred, deferred=1) and never built here, its same-toplevel claim deferred, not red; with the
window open, or for a host only evaluated, no dry run; a failed dry run fails the host. A green head with a host
deferred is due again once the window opens (due --builders), and that run gates only the deferred hosts, clearing
green_deferred, or turning the head red when one fails. A check unit whose stderr says "Shell did not start in time"
or "Broken pipe" (a lost VM shell, #2383) runs once more in the same lock hold: retried=1 on its gate-step record, pass
or fail as the retry ends; an ordinary failure, a host unit and a pass are not retried and carry no retried.
Run: python3 scripts/test-flake-check.py FLAKE_CHECK MODULE GATE_STEPS"""

import fcntl
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

from gate_probe import check, finish

HEAD, OTHER = "a" * 40, "b" * 40
SCHEMA = {"head", "result", "finished", "seconds", "step", "check", "green", "behind_since", "green_at",
          "green_deferred", "retried", "failed"}
FAKE = r'''import fcntl, json, os, pathlib, subprocess, sys, time
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps([name, *args]) + "\n")
if name == "systemd-run":
    cut = args.index("--")
    opts, cmd = args[:cut], args[cut + 1:]
    cwd = next(o.split("=", 1)[1] for o in opts if o.startswith("--working-directory="))
    mark = pathlib.Path(os.environ["FAKE_MARK"])
    lock = os.environ.get("FAKE_LOCK")
    present = any(o.startswith("--unit=check-present-") for o in opts)
    if lock and not present:
        with open(lock) as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with open(log, "a") as f:
                    f.write(json.dumps(["unlocked"]) + "\n")
            except BlockingIOError:
                pass
    unit = next(o.split("=", 1)[1] for o in opts if o.startswith("--unit="))
    if lock and unit == os.environ.get("FAKE_REVIEW_AFTER"):
        subprocess.Popen([sys.executable, "-c", (
            "import fcntl, json, sys, time\n"
            "f = open(sys.argv[1])\n"
            "fcntl.flock(f, fcntl.LOCK_EX)\n"
            "a = time.time()\n"
            "time.sleep(3)\n"
            "open(sys.argv[2], 'a').write(json.dumps(['review', a, time.time()]) + '\\n')\n"), lock, log],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(0.3)
    try:
        fd = os.open(mark, os.O_CREAT | os.O_EXCL)
        os.close(fd)
    except FileExistsError:
        with open(log, "a") as f:
            f.write(json.dumps(["overlap"]) + "\n")
    try:
        began = time.time()
        rc = subprocess.run(cmd, cwd=cwd).returncode
        if lock:
            with open(log, "a") as f:
                f.write(json.dumps(["span", unit, began, time.time()]) + "\n")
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
    elif args[:2] == ["build", "--dry-run"] and target.startswith(".#checks."):
        c = target.rsplit(".", 1)[1]
        if c in os.environ.get("FAKE_PRESENT", "").split():
            out = pathlib.Path(os.environ["FAKE_MARK"]).with_name(f"{c}-out")
            out.write_text(os.environ.get(f"FAKE_CLAIM_{c}", "ok"))
            print(json.dumps([{"drvPath": f"/nix/store/x-{c}.drv", "outputs": {"out": str(out)}}]))
        else:
            print(json.dumps([{"drvPath": f"/nix/store/x-{c}.drv", "outputs": {"out": f"/nix/store/x-{c}"}}]))
            print("these 1 derivations will be built:", file=sys.stderr)
    elif args[0] == "build" and target.startswith(".#checks."):
        c = target.rsplit(".", 1)[1]
        if c in os.environ.get("FAKE_FAIL", "").split():
            print(f"error: builder for '/nix/store/x-{c}.drv' failed with exit code 1", file=sys.stderr)
            sys.exit(1)
        tries = pathlib.Path(os.environ["FAKE_MARK"]).with_name(f"{c}-tries")
        if c in os.environ.get("FAKE_LOST", "").split():
            n = int(tries.read_text()) + 1 if tries.exists() else 1
            tries.write_text(str(n))
            if n == 1 or c in os.environ.get("FAKE_LOST_TWICE", "").split():
                print(os.environ.get("FAKE_LOST_LINE", "machine: Shell did not start in time"), file=sys.stderr)
                sys.exit(1)
        out = pathlib.Path(os.environ["FAKE_MARK"]).with_name(f"{c}-out")
        out.write_text(os.environ.get(f"FAKE_CLAIM_{c}", "ok"))
        print(out)
    elif args[:2] == ["build", "--dry-run"] and target.endswith(".toplevel"):
        h = target.split("#nixosConfigurations.")[1].split(".")[0]
        if h in os.environ.get("FAKE_DRY_FAIL", "").split():
            print("error: evaluation aborted", file=sys.stderr)
            sys.exit(1)
        builds = h in os.environ.get("FAKE_WOULD_BUILD", "").split()
        print("these 3 derivations will be built:" if builds else "these 2 paths will be fetched (1.0 MiB download):",
              file=sys.stderr)
    elif args[0] == "build" and target.endswith(".toplevel"):
        if target.split("#nixosConfigurations.")[1].split(".")[0] in os.environ.get("FAKE_TOPLEVEL_FAIL", "").split():
            print(os.environ.get("FAKE_LOST_LINE", "error: build failed"), file=sys.stderr)
            sys.exit(1)
        print("/nix/store/" + target.split("#nixosConfigurations.")[1].split(".")[0] + "-toplevel")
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


def settled(t, log):
    """The log once the review FAKE_REVIEW_AFTER started has written its entry (it outlives a run that held the lock
    to its end), read again for up to 15 s, and half a second more for it to exit and free the lock; the log as given
    when no review comes."""
    end = time.time() + 15
    while time.time() < end and not any(e[0] == "review" for e in log):
        time.sleep(0.2)
        log = [json.loads(line) for line in pathlib.Path(t, "log").read_text().splitlines()]
    time.sleep(0.5)
    return log


def units(log, probes=False):
    named = [next(a.split("=", 1)[1] for a in e[1:] if a.startswith("--unit=")) for e in log if e[0] == "systemd-run"]
    return [n for n in named if probes or not n.startswith("check-present-")]


def records(log, kind):
    return [dict(a.split("=", 1) for a in e[2:]) for e in log if e[0] == "platform-record" and e[1] == kind]


def main():
    flake_check, module = sys.argv[1], pathlib.Path(sys.argv[2]).read_text()
    captured = [json.loads(line)["MESSAGE"].split() for line in pathlib.Path(sys.argv[3]).read_text().splitlines()]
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
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--devenv-task", "nixos:foo-test")
        want = ["check-prepare", "check-list-checks", "check-list-hosts", "check-alpha", "check-beta",
                "check-toplevel-pc", "check-toplevel-pi", "check-devenv-foo-test"]
        check(rc == 0 and units(log) == want, f"green run: one unit per check, host and devenv task, in order ({rc}, {units(log)}, {err[-300:]!r})")
        runs = [e for e in log if e[0] == "systemd-run"]
        shape = ["--wait", "--collect", "--pipe", "-q", "--slice=heavy.slice", "MemorySwapMax=0", "User=owner"]
        check(runs and all(all(s in e for s in shape) for e in runs),
              f"every unit is --wait --collect --pipe -q in heavy.slice, MemorySwapMax=0, as the owner ({[e for e in runs if not all(s in e for s in shape)][:1]})")
        caps = {u: [a for a in e if a.startswith("MemoryMax=")] for u, e in zip(units(log), runs)}
        check(caps and all(c == ["MemoryMax=7G"] for c in caps.values()), f"every unit runs under MemoryMax=7G ({caps})")
        limits = {u: [a for a in e if a.startswith("RuntimeMaxSec=")] for u, e in zip(units(log), runs)}
        check(limits and all(c == ["RuntimeMaxSec=2h"] for c in limits.values()), f"every unit is stopped after RuntimeMaxSec=2h ({limits})")
        removes = [e for e in log if e[:3] == ["git", "worktree", "remove"]]
        check(not removes and ["git", "worktree", "prune"] in log,
              f"no worktree yet: prepare prunes and removes nothing, so git prints no fatal line ({removes})")
        check(not any(e[0] == "overlap" for e in log), "units run one at a time, never two at once")
        nix = [e[1:] for e in log if e[0] == "nix"]
        check(any(a[0] == "build" and a[-1].endswith("nixosConfigurations.pc.config.system.build.toplevel") for a in nix)
              and any(a[:2] == ["eval", "--raw"] and a[-1].endswith("nixosConfigurations.pi.config.system.build.toplevel.outPath") for a in nix)
              and not any(a[0] == "build" and "nixosConfigurations.pi." in a[-1] for a in nix),
              "a host of the gate's system is built, another only evaluated")
        st = json.loads(sf.read_text())
        check(set(st) == SCHEMA and st["head"] == HEAD and st["result"] == "pass" and st["green"] == HEAD and st["failed"] == [],
              f"green run: state.json in deploy-due's schema, head and green at main ({st})")
        steps, gates = records(log, "gate-step"), records(log, "gate")
        check(len(steps) == 5 and all(s["result"] == "pass" and s["head"] == HEAD and s["gate"] == "nixos-qa" for s in steps)
              and [s["check"] for s in steps[:2]] == ["alpha", "beta"],
              f"green run: one gate-step record per check, host and devenv task ({steps})")
        check(len(gates) == 1 and gates[0]["mode"] == "scheduled" and gates[0]["result"] == "pass" and gates[0]["head"] == HEAD,
              f"green run: one gate record, mode=scheduled ({gates})")

        sf.unlink()
        lock = pathlib.Path(t, "heavy-work.lock")
        lock.touch()
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                              FAKE_LOCK=str(lock), FAKE_REVIEW_AFTER="check-alpha")
        log = settled(t, log)
        check(rc == 0 and units(log)[:5] == want[:5] and not any(e[0] == "unlocked" for e in log),
              f"--lock: every unit runs while the runner holds the lock ({rc}, {[e for e in log if e[0] == 'unlocked'][:1]}, {err[-300:]!r})")
        review = [e for e in log if e[0] == "review"]
        steps = {s["check"]: s for s in records(log, "gate-step")}
        starts = [i for i, e in enumerate(log) if e[0] == "systemd-run"]
        check(len(review) == 1 and starts and log.index(review[0]) > starts[-1],
              f"--lock: the lock is taken once and held across units, so a review blocked during alpha runs after the "
              f"last unit, not between two ({review})")
        check(bool(steps) and all(s.get("wait_seconds") == "0" for s in steps.values()),
              f"--lock: each gate-step record carries its lock wait, 0 on a free lock and after the first unit ({steps})")
        spans = [e[2:] for e in log if e[0] == "span"]
        gaps = [b[0] - a[1] for a, b in zip(spans, spans[1:])]
        check(len(gaps) >= 4 and max(gaps) < 0.9,
              f"--lock: the runner no longer waits a second between units ({gaps})")

        sf.unlink(missing_ok=True)
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                              "--lock-yield", "0", FAKE_LOCK=str(lock), FAKE_REVIEW_AFTER="check-alpha")
        log = settled(t, log)
        review = [e for e in log if e[0] == "review"]
        starts = [i for i, e in enumerate(log) if e[0] == "systemd-run"]
        spans = {e[1]: e[2:] for e in log if e[0] == "span" and not e[1].startswith("check-present-")}
        steps = {s["check"]: s for s in records(log, "gate-step")}
        after = [c for c, st in steps.items() if st.get("result") != "pass"]
        check(rc == 0 and len(review) == 1 and starts and log.index(review[0]) < starts[-1]
              and not any(e[0] == "unlocked" for e in log)
              and not any(b < review[0][2] and e > review[0][1] for b, e in spans.values())
              and steps and after == [],
              f"--lock-yield: past it the runner lets the lock go between units, so a review queued during alpha runs "
              f"before the next unit, no locked unit runs unlocked or beside the review, and every step passes "
              f"({review}, {after}, {err[-300:]!r})")

        sf.unlink(missing_ok=True)
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                              FAKE_LOCK=str(lock), FAKE_PRESENT="alpha", FAKE_FAIL="alpha")
        steps = {s["check"]: s for s in records(log, "gate-step")}
        named = units(log)
        check(rc == 0 and "check-alpha" not in named and "check-present-alpha" in units(log, True)
              and steps.get("alpha", {}).get("result") == "pass" and steps["alpha"].get("lock") == "skipped"
              and "check-beta" in named and "lock" not in steps.get("beta", {"lock": 1})
              and not any(e[0] == "unlocked" for e in log)
              and json.loads(sf.read_text()).get("result") == "pass",
              f"--lock: a check whose output is in the store passes from its unlocked dry run, recorded lock=skipped, "
              f"and never runs (its build would fail here); one that would build runs under the lock (#2267) "
              f"({steps}, {named}, {err[-300:]!r})")

        sf.unlink(missing_ok=True)
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                              FAKE_LOCK=str(lock), FAKE_REVIEW_AFTER="check-alpha", FAKE_FAIL="alpha")
        log = settled(t, log)
        steps = {s["check"]: s for s in records(log, "gate-step")}
        review = [e for e in log if e[0] == "review"]
        starts = [i for i, e in enumerate(log) if e[0] == "systemd-run"]
        with open(lock) as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                free = True
            except BlockingIOError:
                free = False
        check(rc == 0 and steps.get("alpha", {}).get("result") == "fail" and len(review) == 1 and starts
              and log.index(review[0]) > starts[-1] and not any(e[0] == "unlocked" for e in log) and free,
              f"--lock: a failed check keeps the lock for the units after it: a review blocked during it runs after "
              f"the last, and the lock is free after the run ({steps.get('alpha')}, {review}, free={free})")

        sf.unlink(missing_ok=True)
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time\nf = open(sys.argv[1])\n"
                                   "fcntl.flock(f, fcntl.LOCK_EX)\nprint(flush=True)\ntime.sleep(3)\n", str(lock)],
                                  stdout=subprocess.PIPE)
        holder.stdout.readline()
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock), FAKE_LOCK=str(lock))
        holder.wait()
        steps = records(log, "gate-step")
        waits = [int(s["wait_seconds"]) for s in steps if "wait_seconds" in s]
        check(rc == 0 and len(waits) >= 4 and waits[0] >= 2 and not any(waits[1:]),
              f"--lock: a run that queued 3 s behind a holder records a wait of 2 s or more on its first step alone, one "
              f"acquisition ({waits})")

        sf.unlink(missing_ok=True)
        with open(lock) as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            began = time.time()
            rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                                  "--lock-wait", "1", FAKE_LOCK=str(lock))
            took = time.time() - began
        st = json.loads(sf.read_text()) if sf.exists() else {}
        steps = records(log, "gate-step")
        check(rc == 0 and took < 10 and st.get("result") == "fail" and st.get("step") == "prepare"
              and any(s["step"] == "prepare" and s["result"] == "lock-timeout" for s in steps)
              and not any(e[0] == "systemd-run" for e in log) and "lock" in err,
              f"--lock-wait: a lock held past it records a lock-timeout step and turns the gate red, running no unit "
              f"({rc}, {took:.1f} s, {st.get('result')}/{st.get('step')}, {steps}, {err[-200:]!r})")

        sf.unlink(missing_ok=True)
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner",
                              FAKE_CLAIM_beta="same-toplevel pc /nix/store/pc-toplevel\n")
        same = [s for s in records(log, "gate-step") if s["step"] == "same-toplevel"]
        st = json.loads(sf.read_text())
        check(rc == 0 and st["result"] == "pass" and [(s["check"], s["result"]) for s in same] == [("beta", "pass")],
              f"beta's same-toplevel pc matches check-toplevel-pc's printed path: a passing same-toplevel step ({same}, {st['result']})")
        sf.unlink()
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner",
                              FAKE_CLAIM_beta="same-toplevel pc /nix/store/other-toplevel\n")
        st = json.loads(sf.read_text())
        check(st["result"] == "fail" and st["failed"] == ["same-toplevel\tbeta"]
              and [g["result"] for g in records(log, "gate")] == ["fail"],
              f"seeded: beta claims another toplevel for pc: the gate fails on step same-toplevel ({st['failed']})")
        sf.write_text(json.dumps({"head": HEAD, "result": "pass", "green": HEAD}))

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

        def lost(**env):
            sf.unlink(missing_ok=True)
            for c in ("alpha", "beta"):
                pathlib.Path(t, f"{c}-tries").unlink(missing_ok=True)
            rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", **env)
            steps = {s["check"]: s for s in records(log, "gate-step") if s["step"] == "nixos-flake-check"}
            return rc, err, log, steps, json.loads(sf.read_text())
        rc, err, log, steps, st = lost(FAKE_LOST="alpha")
        check(rc == 0 and units(log).count("check-alpha") == 2 and units(log).count("check-beta") == 1
              and steps["alpha"]["result"] == "pass" and steps["alpha"].get("retried") == "1"
              and "retried" not in steps["beta"] and st["result"] == "pass" and len(records(log, "gate-step")) == 4,
              f"a VM check whose shell did not start in time runs once more: one pass record with retried=1, the gate "
              f"green ({units(log)}, {steps}, {st['result']}, {err[-300:]!r})")
        rc, err, log, steps, st = lost(FAKE_LOST="alpha", FAKE_LOST_TWICE="alpha")
        check(units(log).count("check-alpha") == 2 and steps["alpha"]["result"] == "fail"
              and steps["alpha"].get("retried") == "1" and st["result"] == "fail"
              and st["failed"] == ["nixos-flake-check\talpha"],
              f"a VM check that loses its shell on the retry too: result=fail, retried=1, the gate red, no third run "
              f"({units(log)}, {steps}, {st['failed']})")
        rc, err, log, steps, st = lost(FAKE_LOST="alpha", FAKE_LOST_LINE="BrokenPipeError: [Errno 32] Broken pipe")
        check(units(log).count("check-alpha") == 2 and steps["alpha"] == {**steps["alpha"], "result": "pass", "retried": "1"},
              f"a VM check whose connection died with Broken pipe is retried too ({units(log)}, {steps})")
        rc, err, log, steps, st = lost(FAKE_FAIL="alpha")
        check(units(log).count("check-alpha") == 1 and steps["alpha"]["result"] == "fail" and "retried" not in steps["alpha"]
              and "retried" not in steps["beta"] and st["result"] == "fail",
              f"an ordinary failure is not retried and carries no retried ({units(log)}, {steps})")
        rc, err, log, steps, st = lost(FAKE_LOST_LINE="Shell did not start in time", FAKE_TOPLEVEL_FAIL="pc")
        hosts = [s for s in records(log, "gate-step") if s["step"] == "flake-check-host"]
        check(not any("retried" in s for s in records(log, "gate-step")) and units(log).count("check-toplevel-pc") == 1,
              f"a pass carries no retried, and a failed host unit is not retried ({hosts})")
        lock = pathlib.Path(t, "heavy-work.lock")
        sf.unlink(missing_ok=True)
        pathlib.Path(t, "alpha-tries").unlink(missing_ok=True)
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", "--lock", str(lock),
                              FAKE_LOCK=str(lock), FAKE_REVIEW_AFTER="check-alpha", FAKE_LOST="alpha")
        log = settled(t, log)
        review = [e for e in log if e[0] == "review"]
        alpha = [i for i, e in enumerate(log) if e[0] == "span" and e[1] == "check-alpha"]
        check(len(alpha) == 2 and not any(e[0] == "unlocked" for e in log) and len(review) == 1
              and log.index(review[0]) > alpha[1],
              f"--lock: the retry runs in the same lock hold, so a review queued during the first run waits past the "
              f"retry ({alpha}, {review}, {err[-300:]!r})")
        sf.write_text(json.dumps({"head": HEAD, "result": "pass", "green": HEAD}))
        machines = pathlib.Path(t, "machines")
        window = ["--in-window", "pc", "--in-window", "pi", "--builders", str(machines)]

        def gated(**env):
            sf.unlink(missing_ok=True)
            rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", *window, **env)
            nix = [e[1:] for e in log if e[0] == "nix"]
            built = [a for a in nix if a[0] == "build" and "--dry-run" not in a and ".toplevel" in a[-1]]
            dry = [a[-1].split("nixosConfigurations.")[1].split(".")[0] for a in nix if a[:2] == ["build", "--dry-run"]]
            hosts = {s["check"]: s["result"] for s in records(log, "gate-step") if s["step"] == "flake-check-host"}
            return rc, err, json.loads(sf.read_text()), built, dry, hosts, records(log, "gate")
        rc, err, st, built, dry, hosts, gates = gated(FAKE_WOULD_BUILD="pc")
        check(rc == 0 and hosts == {"pc": "deferred", "pi": "pass"} and not built and dry == ["pc"],
              f"window shut, pc would build here: its dry run only, no build, recorded deferred ({hosts}, {built}, {dry})")
        check(st["result"] == "pass" and st["green"] == HEAD and st["green_deferred"] == ["pc"] and st["failed"] == []
              and [(g["result"], g["deferred"]) for g in gates] == [("pass", "1")] and "deferred to the builder window: pc" in err,
              f"a deferred host is not red: green with pc in green_deferred, the gate record deferred=1 ({st}, {gates})")
        rc, err, st, built, dry, hosts, gates = gated()
        check(hosts == {"pc": "pass", "pi": "pass"} and len(built) == 1 and dry == ["pc"]
              and st["green_deferred"] == [] and gates[0]["deferred"] == "0",
              f"window shut, pc fully substitutable: fetched as before, nothing deferred ({hosts}, {built}, {dry}, {gates})")
        machines.write_text("ssh-ng://nix-builder@msi x86_64-linux\n")
        rc, err, st, built, dry, hosts, gates = gated(FAKE_WOULD_BUILD="pc")
        machines.unlink()
        check(hosts == {"pc": "pass", "pi": "pass"} and len(built) == 1 and dry == [],
              f"window open (machines file present): built through the builder, no dry run ({hosts}, {built}, {dry})")
        rc, err, st, built, dry, hosts, gates = gated(FAKE_DRY_FAIL="pc")
        check(st["result"] == "fail" and hosts["pc"] == "fail" and st["failed"] == ["flake-check-host\tpc"] and not built,
              f"window shut, pc's dry run fails: the host fails, not deferred ({hosts}, {st['failed']})")
        sf.unlink()
        log = runner(flake_check, t, "run", *common, "--user", "owner", *window, FAKE_WOULD_BUILD="pc",
                     FAKE_CLAIM_beta="same-toplevel pc /nix/store/pc-toplevel\n")[2]
        same = [s["result"] for s in records(log, "gate-step") if s["step"] == "same-toplevel"]
        st = json.loads(sf.read_text())
        check(same == ["deferred"] and st["result"] == "pass",
              f"a same-toplevel claim on a deferred host is deferred, not red ({same}, {st['result']})")
        pc = next(e[2:] for e in log if e[:2] == ["platform-record", "gate-step"] and "check=pc" in e
                  and "step=flake-check-host" in e)
        want = next(c for c in captured if "result=deferred" in c)
        keys = [a.split("=", 1)[0] for a in pc]
        check(keys[:-1] == [a.split("=", 1)[0] for a in want] and keys[-1] == "wait_seconds" and "result=deferred" in pc,
              f"a deferred host's gate-step record has the fields, in order, of the one platform-record wrote to a "
              f"journal (scripts/fixtures/gate-step-deferred.jsonl, the Loki ruler test's input), then wait_seconds ({pc}, {want})")
        deferred_green = {"head": HEAD, "result": "pass", "green": HEAD, "green_at": 7.0, "green_deferred": ["pc"]}
        check(due(deferred_green) == 1, "due: a green head with a deferred host and no --builders skips")
        sf.write_text(json.dumps(deferred_green))
        dues = [runner(flake_check, t, "due", *common, "--builders", str(machines))[0]]
        machines.write_text("ssh-ng://nix-builder@msi x86_64-linux\n")
        dues.append(runner(flake_check, t, "due", *common, "--builders", str(machines))[0])
        sf.write_text(json.dumps({**deferred_green, "green_deferred": []}))
        dues.append(runner(flake_check, t, "due", *common, "--builders", str(machines))[0])
        check(dues == [1, 0, 1], f"due: a deferred host on main's green head runs once the window opens, not while it is "
                                 f"shut nor with nothing deferred ({dues})")
        sf.write_text(json.dumps(deferred_green))
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", *window, FAKE_WOULD_BUILD="pc")
        st = json.loads(sf.read_text())
        steps = [(s["step"], s["check"], s["result"]) for s in records(log, "gate-step")]
        check(rc == 0 and units(log) == ["check-prepare", "check-toplevel-pc"] and steps == [("flake-check-host", "pc", "pass")]
              and not any(e[:3] == ["nix", "build", "--dry-run"] for e in log),
              f"window open on the same head: only the deferred host is gated, built through the builder ({units(log)}, {steps})")
        check(st["result"] == "pass" and st["head"] == HEAD and st["green_deferred"] == [] and st["green_at"] == 7.0
              and [(g["result"], g["deferred"]) for g in records(log, "gate")] == [("pass", "0")],
              f"the rerun clears green_deferred, keeps green_at, records a gate with deferred=0 ({st})")
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", *window)
        check(rc == 0 and not units(log), f"rerun done: nothing deferred, the head is not gated again ({units(log)})")
        sf.write_text(json.dumps(deferred_green))
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", *window, FAKE_DRY_FAIL="pc",
                              FAKE_TOPLEVEL_FAIL="pc")
        st = json.loads(sf.read_text())
        check(st["result"] == "fail" and st["failed"] == ["flake-check-host\tpc"],
              f"a deferred host that fails once built makes main's head red ({st['result']}, {st['failed']})")
        machines.unlink()
        sf.unlink()
        rc, err, log = runner(flake_check, t, "run", *common, "--user", "owner", FAKE_WOULD_BUILD="pc")
        check(not any(e[:3] == ["nix", "build", "--dry-run"] for e in log),
              "without --in-window nothing changes: no dry run, every host of the system built")
    check("ExecStopPost = \"-${config.systemd.package}/bin/systemctl stop 'check-*.service'\";" in module,
          "a stopped or timed-out flake-check.service stops its check units (ExecStopPost; PartOf misses a start timeout)")
    start = module.split("ExecStart = ", 1)[1].split(");", 1)[0]
    check("flock" not in start and '"--lock"' in start and '"/run/work-locks/heavy-work.lock"' in start,
          "ExecStart does not wrap the whole run in flock; the runner takes the heavy-work lock once (--lock)")
    check("unitCaps" not in module and "--unit-cap" not in module,
          "the module sets no per-unit cap: every check unit runs under 7G, one host's evaluation each")
    finish()


if __name__ == "__main__":
    main()
