#!/usr/bin/env python3
"""Runs a command as the caller in a transient system unit in system-nixwork.slice, the slice lenovo's nix-daemon
builds in (hosts/lenovo-21CB001PMX/configuration.nix), so a deploy's evaluation is outside user.slice, whose cap the
working sessions share and which killed it there. The unit is started through the deploy user's sudo on this host
(ssh deploy@127.0.0.1, which only lenovo's key reaches: modules/core/deploy-target.nix), so it runs on lenovo only;
a unit of the system manager is the only way out of user.slice, and `systemd-run --user` cannot leave it. The command
gets the caller's user, working directory and the variables in ENV, not the whole environment: they travel in sudo's
argv, which the journal logs, so ENV holds no secret (no NIX_CONFIG, the usual home of access-tokens). The command is
resolved on the caller's PATH, and its arguments reach it as given (--expand-environment=no). Its stdout and stderr are
the command's; its stdin is empty, so a deploy run in the background is not stopped reading the terminal (SIGTTIN)
and keys typed meanwhile stay the shell's: neither deploy-rs nor nix eval reads it. Its exit code is the command's,
except 255 when ssh failed or the command died of a signal, and non-zero when the unit failed otherwise (an OOM
kill); systemd-run's summary on stderr names the result and the memory peak. SIGINT, SIGTERM or SIGHUP stops the unit
and then ends this process by the same signal, so an interrupted deploy does not go on unwatched; a SIGKILL of this
process leaves it running. Usage: nixwork_run.py COMMAND [ARG...] (scripts/test-deploy-recipes.py)."""

import fcntl
import os
import pwd
import shlex
import shutil
import signal
import subprocess
import sys
import time

SSH = ["ssh", "-o", "StrictHostKeyChecking=yes", "deploy@127.0.0.1"]
SLICE = "system-nixwork.slice"
# no swap, as the Justfile's memcap; OOMScoreAdjust takes about half the slice off the deploy's OOM score, so a
# daemon build of a process above about 1.3 GiB is killed before a 4.5 GiB evaluation
CAP = ["-p", "MemoryMax=6G", "-p", "MemorySwapMax=0", "-p", "OOMScoreAdjust=-500"]
ENV = ("PATH", "SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "NIX_SSHOPTS", "NIX_PATH", "TERM")
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
LANE = os.environ.get("NIXWORK_LANE", "/run/deploy/lane.lock")
LANE_WAIT = 3600


def holder(fd):
    st = os.fstat(fd)
    key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    try:
        with open("/proc/locks") as f:
            pids = [w[4] for w in (line.split() for line in f) if len(w) > 5 and w[1] == "FLOCK" and w[5] == key]
    except OSError:
        pids = []
    return f"pid {pids[0]}" if pids else "holder unknown"


def lane():
    try:
        fd = os.open(LANE, os.O_RDONLY)
    except FileNotFoundError:
        print(f"nixwork: no {LANE} here, so no deploy lane: running unlocked", file=sys.stderr)
        return None
    deadline, said = time.monotonic() + LANE_WAIT, False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                sys.exit(f"nixwork: the deploy lane {LANE} stayed held for {LANE_WAIT} s: nothing run")
            if not said:
                print(f"nixwork: waiting for the deploy lane ({holder(fd)})", file=sys.stderr, flush=True)
                said = True
            time.sleep(1)


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: nixwork_run.py COMMAND [ARG...]", file=sys.stderr)
        return 2
    command = shutil.which(argv[0])
    if command is None:
        print(f"nixwork_run: {argv[0]}: not found on PATH", file=sys.stderr)
        return 127
    held = lane()
    unit = f"nixwork-{os.getpid()}"
    remote = ["sudo", "systemd-run", f"--unit={unit}", f"--uid={pwd.getpwuid(os.getuid()).pw_name}",
              f"--slice={SLICE}", "--pipe", "--wait", "--collect", "--expand-environment=no", *CAP,
              f"--working-directory={os.getcwd()}"]
    remote += [f"--setenv={k}={os.environ[k]}" for k in ENV if k in os.environ]
    remote += ["--", command, *argv[1:]]
    proc = None
    pending = []

    def stop(signum, _frame):
        if proc is None:
            # between the fork and the assignment: stopping now would leave that ssh to start the unit afterwards
            pending.append(signum)
            return
        for sig in SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        proc.terminate()
        try:
            subprocess.run([*SSH, shlex.join(["sudo", "systemctl", "stop", f"{unit}.service"])], timeout=60,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
        except (subprocess.SubprocessError, OSError):
            print(f"nixwork_run: could not stop {unit}.service (not started yet, it may still start); on this host: "
                  f"ssh deploy@127.0.0.1 sudo systemctl status / stop {unit}.service", file=sys.stderr)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for sig in SIGNALS:
        signal.signal(sig, stop)
    proc = subprocess.Popen([*SSH, shlex.join(remote)], stdin=subprocess.DEVNULL)
    if pending:
        stop(pending[0], None)
    rc = proc.wait()
    if held is not None:
        os.close(held)
    if rc == 255:
        print("nixwork_run: exit 255: ssh to deploy@127.0.0.1 failed (it runs on lenovo only), or the command died "
              "of a signal (systemd-run's summary above)", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
