"""pkgs/deploy-due on fake git, ssh and systemctl, without Nix or systemd, and the real platform-record:
a host is due unless main's head is its recorded sha or the gate failed on exactly that head; an unreadable gate state
does not block; a failed git ls-remote is not due and says why; the canary blocks while its unit is failed; --head
prints main's head; --run deploys it as ?rev= (a stub nix) and keeps it in STATE/HOST.rev, live while the target
runs the candidate's systemd and kernel (fake store paths), else with --boot, staged in STATE/HOST.boot and never
rebooting; --record says mode=boot while it is staged; --record writes that rev,
not main's later head, as the sha and one deploy record to the journal as platform-deploy, refuses without a rev, and
a record the journal refuses writes no sha and exits 1 (#1633); --healthy skips a target that is not running or has a
unit switch-to-configuration counts as failed (an auto-restart after a non-zero exit included) and records the skip.
Run: python3 scripts/test-deploy-due.py DEPLOY_DUE PLATFORM_RECORD_PY"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

HEAD, OTHER = "a" * 40, "b" * 40
SYSTEMD, KERNEL = "/nix/store/" + "1" * 32 + "-systemd-262.2", "/nix/store/" + "2" * 32 + "-linux-7.3.9/bzImage"
OLD_SYSTEMD, OLD_KERNEL = "/nix/store/" + "3" * 32 + "-systemd-261.4", "/nix/store/" + "4" * 32 + "-linux-7.2.10/bzImage"
FAKE = r'''import os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
if name == "git":
    if os.environ.get("FAKE_LS_REMOTE_FAIL"):
        print("fatal: unable to access 'https://example.invalid/r.git/'", file=sys.stderr)
        sys.exit(128)
    print(os.environ["FAKE_HEAD"] + "\trefs/heads/main")
elif name == "ssh":
    if args[-1] == "true":
        sys.exit(int(os.environ.get("FAKE_SSH_RC", "0")))
    if args[-1] == "systemctl is-system-running":
        if os.environ.get("FAKE_SSH_RC"):
            sys.exit(int(os.environ["FAKE_SSH_RC"]))
        system = os.environ.get("FAKE_SYSTEM", "running")
        print(system)
        sys.exit(0 if system == "running" else 1)
    if args[-1].startswith("systemctl list-units "):
        if os.environ.get("FAKE_SSH_RC"):
            sys.exit(int(os.environ["FAKE_SSH_RC"]))
        print("\n".join(os.environ.get("FAKE_UNITS", "").split(";")))
        sys.exit(0)
    if args[-1].startswith("systemctl show -p Id -p ExecMainStatus "):
        print("\n\n".join(f"ExecMainStatus={c}\nId={u}" for u, c in
                          (x.split(":") for x in os.environ.get("FAKE_STATUS", "").split(";") if x)))
        sys.exit(0)
    if args[-1].startswith("readlink "):
        if "FAKE_LINKS" not in os.environ:
            sys.exit(255)
        print("\n".join(os.environ["FAKE_LINKS"].split()))
        sys.exit(0)
    if "reboot" in args[-1] or "kexec" in args[-1] or "poweroff" in args[-1]:
        open(os.environ["FAKE_REBOOTED"], "w").close()
        sys.exit(255)
    state = os.environ.get("FAKE_STATE")
    if state is None:
        sys.exit(255)
    print(state)
elif name == "systemctl":
    if args[:2] == ["is-failed", "--quiet"]:
        sys.exit(0 if args[2] in os.environ.get("FAKE_FAILED", "").split() else 1)
    if args[:2] == ["show", "-P"]:
        print(os.environ.get("FAKE_START_USEC", "0"))
elif name == "nix":
    if args[0] == "eval":
        if "FAKE_EVAL" not in os.environ:
            sys.exit(1)
        print(os.environ["FAKE_EVAL"])
        sys.exit(0)
    with open(os.environ["FAKE_NIX"], "w") as f:
        f.write("\n".join(args))
    sys.exit(int(os.environ.get("FAKE_NIX_RC", "0")))
elif name == "systemd-cat":
    if os.environ.get("FAKE_JOURNAL_FAIL"):
        sys.exit(1)
    with open(os.environ["FAKE_JOURNAL"], "a") as f:
        f.write(" ".join(args) + "|" + sys.stdin.read())
'''


def main():
    due_exe, record_py = sys.argv[1:3]
    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        bins = t / "bin"
        bins.mkdir()
        for n in ("git", "ssh", "systemctl", "systemd-cat", "nix"):
            (bins / n).write_text(f"#!{sys.executable}\n{FAKE}")
            (bins / n).chmod(0o755)
        (bins / "platform-record").write_text(f'#!/bin/sh\n[ -z "$FAKE_RECORD_FAIL" ] || exit 3\nexec {sys.executable} {record_py} "$@"\n')
        (bins / "platform-record").chmod(0o755)
        state, journal = t / "deploy", t / "journal"
        base = {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_HEAD": HEAD, "FAKE_JOURNAL": str(journal),
                "FAKE_NIX": str(t / "nix-argv"), "FAKE_REBOOTED": str(t / "rebooted"),
                "FAKE_EVAL": json.dumps([SYSTEMD, KERNEL]), "FAKE_LINKS": f"{SYSTEMD} {KERNEL}"}
        common = ["--repo", "https://example.invalid/r.git", "--state", str(state)]

        def run(*argv, **env):
            r = subprocess.run([due_exe, *argv], env={**base, **env}, capture_output=True, text=True, check=False)
            return r.returncode, r.stderr

        red = json.dumps({"head": HEAD, "result": "fail"})
        rc, err = run(*common, "acer-swift", FAKE_STATE=red)
        check(rc == 1 and "gate failed on main's head" in err, f"the gate red on exactly main's head: not due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"}))
        check(rc == 0, f"the gate red on another head: due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 0, f"the gate green on main's head: due ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift")
        check(rc == 0 and "could not read the gate's state" in err and "not blocking" in err,
              f"an unreadable gate state does not block, and says so ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE="not json")
        check(rc == 0 and "could not read the gate's state" in err, f"an unparsable gate state does not block ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_LS_REMOTE_FAIL="1", FAKE_STATE=red)
        check(rc == 1 and "git ls-remote" in err and "unable to access" in err and "Traceback" not in err,
              f"a failed git ls-remote: not due, and the reason on stderr, the journal ({rc}, {err!r})")

        out = subprocess.run([due_exe, *common, "--head", "acer-swift"], env=base, capture_output=True, text=True)
        check(out.returncode == 0 and out.stdout.strip() == HEAD, f"--head prints main's head from git ls-remote ({out!r})")
        flake = "git+ssh://git@example.invalid/o/r"
        rc, err = run("--state", str(state), "--run", "black-pi", "--flake", flake, "--", str(bins / "nix"))
        check(rc == 1 and "no rev in" in err and not (t / "nix-argv").exists(),
              f"--run without a rev from the due check refuses and runs nothing ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        check(rc == 0 and (state / "acer-swift.rev").read_text().strip() == HEAD,
              f"a passing due check hands the head it checked to --run in STATE/HOST.rev ({rc}, {err!r})")
        rc, err = run("--state", str(state), "--run", "acer-swift", "--flake", flake, "--", str(bins / "nix"),
                      FAKE_HEAD=OTHER)
        argv = (t / "nix-argv").read_text().splitlines() if (t / "nix-argv").exists() else []
        check(rc == 0 and argv == ["run", "--inputs-from", f"{flake}?rev={HEAD}", "deploy-rs", "--",
                                   f"{flake}?rev={HEAD}#acer-swift", "--skip-checks"] and "ref=main" not in " ".join(argv),
              f"--run deploys the head the due check checked as an immutable ?rev=, never ?ref=main, though main moved "
              f"since ({rc}, {argv}, {err!r})")
        check(not (t / "rebooted").exists(), "--run: the target already runs the candidate's systemd and kernel: a live "
              "switch, no reboot")

        def deploy(links, **env):
            (t / "nix-argv").unlink(missing_ok=True)
            rc, err = run("--state", str(state), "--run", "acer-swift", "--flake", flake, "--", str(bins / "nix"),
                          FAKE_LINKS=" ".join(links), **env)
            argv = (t / "nix-argv").read_text().splitlines() if (t / "nix-argv").exists() else []
            marker = (state / "acer-swift.boot").read_text() if (state / "acer-swift.boot").exists() else None
            return rc, err, argv, marker

        rc, err, argv, marker = deploy([OLD_SYSTEMD, OLD_KERNEL], FAKE_NIX_RC="1")
        check(rc == 1 and argv[-1] == "--boot" and marker is None,
              f"--run: a failed --boot deploy stages nothing, so nothing pages ({rc}, {argv}, {marker!r}, {err!r})")
        rc, err, argv, marker = deploy([OLD_SYSTEMD, KERNEL])
        check(rc == 0 and argv[-2:] == ["--skip-checks", "--boot"] and marker is not None
              and f"{OLD_SYSTEMD} {KERNEL} -> {SYSTEMD} {KERNEL}" in marker and "reboot pending" in err,
              f"--run: another systemd than the target's current one: deploy-rs --boot and STATE/HOST.boot, which pages "
              f"reboot pending ({rc}, {argv}, {marker!r}, {err!r})")
        rc, err, argv, marker = deploy([SYSTEMD, OLD_KERNEL])
        check(rc == 0 and argv[-1] == "--boot" and marker is not None and OLD_KERNEL in marker,
              f"--run: another kernel than the booted one: --boot, staged ({rc}, {argv}, {marker!r})")
        rc, err, argv, marker = deploy([SYSTEMD, KERNEL])
        check(rc == 0 and argv[-1] == "--skip-checks" and marker is None,
              f"--run: once rebooted into the candidate's systemd and kernel: live again, the marker gone ({rc}, {argv})")
        check(not (t / "rebooted").exists(), "--run never reboots, powers off or kexecs the target in any of these")
        rc, err, argv, marker = deploy([])
        check(rc == 1 and "could not read the systemd and kernel links" in err and argv == [],
              f"--run: the target's links unreadable: refuses, deploys nothing ({rc}, {argv}, {err!r})")
        env_no_eval = {k: v for k, v in base.items() if k != "FAKE_EVAL"}
        r = subprocess.run([due_exe, "--state", str(state), "--run", "acer-swift", "--flake", flake, "--", str(bins / "nix")],
                           env=env_no_eval, capture_output=True, text=True, check=False)
        check(r.returncode == 1 and "could not read the systemd and kernel links" in r.stderr,
              f"--run: the candidate does not evaluate: refuses ({r.returncode}, {r.stderr!r})")
        rc, err = run(*common, "--run", "acer-swift", "--flake", flake)
        check(rc == 2 and "--run needs --flake BASE and the command after --" in err, f"--run without its command is a usage error ({rc})")
        rc, err = run(*common, "--record", "asus-b460m", FAKE_START_USEC="1")
        check(rc == 1 and "no rev in" in err and not (state / "asus-b460m.sha").exists(),
              f"--record without a rev from the due check refuses and writes no sha ({rc}, {err!r})")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_RECORD_FAIL="1")
        check(rc == 1 and "platform-record exited 3" in err and not (state / "acer-swift.sha").exists()
              and (state / "acer-swift.rev").exists(),
              f"--record: a failed record fails the call and writes no sha, keeping the rev, so the next run retries ({rc}, {err!r})")
        (state / "acer-swift.boot").write_text("staged\n")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_HEAD=OTHER)
        recs = journal.read_text().splitlines() if journal.exists() else []
        check(rc == 0 and (state / "acer-swift.sha").read_text().strip() == HEAD and len(recs) == 1 and err == ""
              and recs[0].startswith("--identifier=platform-deploy --level-prefix=false|node=acer-swift result=ok seconds=")
              and recs[0].endswith(f"sha={HEAD[:7]} mode=boot") and not (state / "acer-swift.rev").exists(),
              f"--record writes the deployed rev, not main's head after main moved, and one deploy record to the journal "
              f"as platform-deploy (#1633) ({rc}, {recs}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_HEAD=OTHER, FAKE_STATE=json.dumps({"head": HEAD, "result": "fail"}))
        check(rc == 0, f"main moved past the deployed rev: due again, not hidden by the record ({rc}, {err!r})")
        rc, err = run(*common, "acer-swift", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"}))
        check(rc == 1 and "already runs main's head" in err, f"main's head is the recorded sha: not due ({rc}, {err!r})")
        run(*common, "msi-ms7758", FAKE_STATE=json.dumps({"head": HEAD, "result": "pass"}))
        refused, (rc, err) = (run(*common, "--record", "msi-ms7758", FAKE_JOURNAL_FAIL="1")[0],
                              run(*common, "msi-ms7758", FAKE_STATE=json.dumps({"head": OTHER, "result": "fail"})))
        check(rc == 0 and refused == 1 and not (state / "msi-ms7758.sha").exists(),
              f"another host's record does not make this one current, nor does its own --record whose deploy record "
              f"the journal refuses: that exits 1 and writes no sha ({refused}, {rc}, {err!r})")

        rc, err = run("--canary", "deploy-acer-swift.service", FAKE_FAILED="deploy-acer-swift.service")
        check(rc == 1 and "deploy-acer-swift.service is failed" in err, f"a failed canary: not due ({rc}, {err!r})")
        rc, err = run("--canary", "deploy-acer-swift.service")
        check(rc == 0, f"a canary that is not failed: due ({rc}, {err!r})")
        rc, err = run("--reachable", "acer-swift")
        check(rc == 0 and err == "", f"a host that answers ssh is reachable ({rc}, {err!r})")
        rc, err = run("--reachable", "msi-ms7758", FAKE_SSH_RC="255")
        check(rc == 1 and "msi-ms7758 down or asleep: skipped" in err,
              f"ssh's 255 (down or asleep) becomes exit 1, an ExecCondition skip, not a failure ({rc}, {err!r})")
        def health(**env):
            journal.unlink(missing_ok=True)
            rc, err = run("--state", str(state), "--healthy", "asus-b460m", **env)
            recs = journal.read_text().splitlines() if journal.exists() else []
            return rc, err, recs

        rc, err, recs = health(FAKE_UNITS="")
        check(rc == 0 and recs == [], f"--healthy: running with no failed unit: due, no record ({rc}, {recs}, {err!r})")
        rc, err, recs = health(FAKE_UNITS="acme-order-renew-sammasak.dev.service loaded activating auto-restart Order",
                               FAKE_STATUS="acme-order-renew-sammasak.dev.service:10")
        check(rc == 1 and "acme-order-renew-sammasak.dev.service" in err and len(recs) == 1
              and "result=skipped reason=auto-restart" in recs[0] and "failed_units=1" in recs[0],
              f"--healthy: running, but a unit in auto-restart after exit 10 (17 Dec 13:09): skipped and recorded "
              f"({rc}, {recs}, {err!r})")
        rc, err, recs = health(FAKE_UNITS="relay.service loaded activating auto-restart Relay",
                               FAKE_STATUS="relay.service:0")
        check(rc == 0 and recs == [],
              f"--healthy: a unit in auto-restart after a clean exit, which s-t-c does not count: due ({rc}, {err!r})")
        rc, err, recs = health(FAKE_SYSTEM="degraded",
                               FAKE_UNITS=r"dev-disk-by\x2duuid-x.swap loaded failed failed Swap")
        check(rc == 1 and len(recs) == 1 and "reason=degraded" in recs[0] and "failed_units=1" in recs[0],
              f"--healthy: degraded by a failed swap, which no unit alert covers: skipped and recorded ({rc}, {recs})")
        rc, err, recs = health(FAKE_SYSTEM="starting", FAKE_UNITS="")
        check(rc == 1 and "reason=starting" in "".join(recs), f"--healthy: still starting: skipped ({rc}, {recs})")
        rc, err, recs = health(FAKE_SSH_RC="255")
        check(rc == 1 and "reason=unreadable" in "".join(recs),
              f"--healthy: state unreadable: skipped, not deployed blind ({rc}, {recs}, {err!r})")

        rc, err = run("acer-swift")
        check(rc == 2 and "--repo is required" in err, f"HOST without --repo is a usage error ({rc}, {err!r})")
    finish()


if __name__ == "__main__":
    main()
