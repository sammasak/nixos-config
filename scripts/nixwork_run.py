#!/usr/bin/env python3
"""Runs a command as the caller in a transient system unit in system-nixwork.slice, the slice lenovo's nix-daemon
builds in (hosts/lenovo-21CB001PMX/configuration.nix), so a deploy's evaluation is outside user.slice, whose cap the
working sessions share and which killed it there. The unit is started through the deploy user's sudo on this host
(ssh deploy@127.0.0.1, which only lenovo's key reaches: modules/homelab/deploy-target.nix); a unit of the system
manager is the only way out of user.slice, and `systemd-run --user` cannot leave it. The command gets the caller's
user, working directory and the variables in ENV, not the whole environment; its stdin, stdout, stderr and exit
status are the command's (255: ssh failed). SIGINT, SIGTERM or SIGHUP stops the unit, so an interrupted deploy does
not go on unwatched; a SIGKILL of this process leaves it running. Usage: nixwork_run.py COMMAND [ARG...]
(scripts/test-deploy-recipes.py)."""

import os
import pwd
import shlex
import signal
import subprocess
import sys

SSH = ["ssh", "-o", "StrictHostKeyChecking=yes", "deploy@127.0.0.1"]
SLICE = "system-nixwork.slice"
# no swap, as the Justfile's memcap; OOMScoreAdjust: in the shared slice a daemon build dies before the deploy
CAP = ["-p", "MemoryMax=6G", "-p", "MemorySwapMax=0", "-p", "OOMScoreAdjust=-500"]
ENV = ("PATH", "SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "NIX_CONFIG", "NIX_SSHOPTS", "NIX_PATH", "TERM")


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: nixwork_run.py COMMAND [ARG...]", file=sys.stderr)
        return 2
    unit = f"nixwork-{os.getpid()}"
    remote = ["sudo", "systemd-run", f"--unit={unit}", f"--uid={pwd.getpwuid(os.getuid()).pw_name}",
              f"--slice={SLICE}", "--pipe", "--wait", "--collect", "--quiet", *CAP,
              f"--working-directory={os.getcwd()}"]
    remote += [f"--setenv={k}={os.environ[k]}" for k in ENV if k in os.environ]
    remote += ["--", *argv]
    proc = subprocess.Popen([*SSH, shlex.join(remote)])

    def stop(signum, _frame):
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        proc.terminate()
        try:
            subprocess.run([*SSH, shlex.join(["sudo", "systemctl", "stop", f"{unit}.service"])], timeout=60,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
        except (subprocess.SubprocessError, OSError):
            print(f"nixwork_run: could not stop {unit}.service; on this host: "
                  f"ssh deploy@127.0.0.1 sudo systemctl stop {unit}.service", file=sys.stderr)
        sys.exit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    return proc.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
