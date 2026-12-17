"""pkgs/deploy-due on fake git, ssh and systemctl, without Nix or systemd, and the real platform-record:
a host is due unless main's head is its recorded sha or the gate failed on exactly that head; an unreadable gate state
does not block; a failed git ls-remote is not due and says why; the canary blocks while its unit is failed; --head
prints main's head; --run deploys it as ?rev= (a stub nix) and keeps it in STATE/HOST.rev; --record writes that rev,
not main's later head, as the sha and one deploy record to the journal as platform-deploy, refuses without a rev, and
a record the journal refuses writes no sha and exits 1 (#1633). --idle reads the target's processes, the heavy-work
lock's device and inode and /proc/locks in one ssh: busy for claude or pi (plain or nix-wrapped) in a dev or pi guest,
or a holder of the lock; idle for agents outside the guests, other comms, other locks and waiters; a failed ssh or a
partial reading is busy.
Run: python3 scripts/test-deploy-due.py DEPLOY_DUE PLATFORM_RECORD_PY"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

HEAD, OTHER = "a" * 40, "b" * 40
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
    if args[-1].startswith("ps -eo cgroup=,comm="):
        with open(os.environ["FAKE_NIX"] + ".idle", "w") as f:
            f.write("\n".join(args))
        sys.stdout.write(os.environ.get("FAKE_IDLE", ""))
        sys.exit(int(os.environ.get("FAKE_IDLE_RC", "0")))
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
    with open(os.environ["FAKE_NIX"], "w") as f:
        f.write("\n".join(args))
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
                "FAKE_NIX": str(t / "nix-argv")}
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
        rc, err = run(*common, "--run", "acer-swift", "--flake", flake)
        check(rc == 2 and "--run needs --flake BASE and the command after --" in err, f"--run without its command is a usage error ({rc})")
        rc, err = run(*common, "--record", "asus-b460m", FAKE_START_USEC="1")
        check(rc == 1 and "no rev in" in err and not (state / "asus-b460m.sha").exists(),
              f"--record without a rev from the due check refuses and writes no sha ({rc}, {err!r})")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_RECORD_FAIL="1")
        check(rc == 1 and "platform-record exited 3" in err and not (state / "acer-swift.sha").exists()
              and (state / "acer-swift.rev").exists(),
              f"--record: a failed record fails the call and writes no sha, keeping the rev, so the next run retries ({rc}, {err!r})")
        rc, err = run(*common, "--record", "acer-swift", FAKE_START_USEC="1", FAKE_HEAD=OTHER)
        recs = journal.read_text().splitlines() if journal.exists() else []
        check(rc == 0 and (state / "acer-swift.sha").read_text().strip() == HEAD and len(recs) == 1 and err == ""
              and recs[0].startswith("--identifier=platform-deploy --level-prefix=false|node=acer-swift result=ok seconds=")
              and recs[0].endswith(f"sha={HEAD[:7]}") and not (state / "acer-swift.rev").exists(),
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
        procs = ("0::/init.scope systemd\n"
                 "0::/user.slice/user-1000.slice/session-2.scope .claude-wrapped\n"
                 "0::/environments.slice/container@dev1.service/payload/user.slice/session-c2.scope fish\n"
                 "0::/environments.slice/container@pi1.service/payload/system.slice/x.service claude-helper\n"
                 "0::/environments.slice/container@devbox.service/payload/init.scope pi\n")
        locks = ("3: OFDLCK ADVISORY  WRITE -1 00:1d:17327 0 EOF\n"
                 "4: -> FLOCK  ADVISORY  WRITE 4242 00:1d:6375 0 EOF\n")

        def idle(procs=procs, locks=locks, stat="0 29 6375\n", **env):
            r = run("--idle", "acer-swift", FAKE_IDLE=f"{procs}@@\n{stat}@@\n{locks}", **env)
            return r[0], r[1].strip()
        rc, err = idle()
        sent = (t / "nix-argv.idle").read_text().splitlines()
        check(rc == 0 and err == "", f"idle: claude outside the guests, a shell or other comm in one, another lock and a "
                                     f"waiter on the heavy-work lock keep nothing busy ({rc}, {err!r})")
        check(sent[-2] == "deploy@acer-swift" and "StrictHostKeyChecking=yes" in sent
              and sent[-1].startswith("ps -eo cgroup=,comm= && echo @@ && stat -L -c '%Hd %Ld %i' "
                                      "/run/work-locks/heavy-work.lock && echo @@ && cat /proc/locks"),
              f"one ssh as deploy, host key pinned, reads processes, the lock's inode and /proc/locks ({sent})")
        rc, err = idle(procs + "0::/environments.slice/container@dev1.service/payload/user.slice/s.scope .claude-wrapped\n")
        check(rc == 1 and err == "deploy-due: acer-swift is not idle: claude running in dev1",
              f"nix's .claude-wrapped in dev1: busy, and says so ({rc}, {err!r})")
        rc, err = idle(procs + "0::/environments.slice/environments-agents.slice/container@pi2.service/payload/a pi\n"
                       + "0::/environments.slice/container@dev2.service/payload/b .pi-wrapped\n")
        check(rc == 1 and "pi running in pi2" in err and "pi running in dev2" in err,
              f"pi in an agent slot and in a dev guest: busy ({rc}, {err!r})")
        rc, err = idle(locks=locks + "5: FLOCK  ADVISORY  WRITE 4241 00:1d:6375 0 EOF\n")
        check(rc == 1 and err.endswith("/run/work-locks/heavy-work.lock held"),
              f"a holder of the heavy-work lock (device 0:29 as 00:1d): busy ({rc}, {err!r})")
        rc, err = idle(stat="")
        check(rc == 1 and "no complete reading" in err, f"no lock inode in the reading: busy, not idle ({rc}, {err!r})")
        rc, err = idle(FAKE_IDLE_RC="255")
        check(rc == 1 and "ssh exited 255" in err, f"a failed ssh: busy, not idle ({rc}, {err!r})")

        rc, err = run("acer-swift")
        check(rc == 2 and "--repo is required" in err, f"HOST without --repo is a usage error ({rc}, {err!r})")
    finish()


if __name__ == "__main__":
    main()
