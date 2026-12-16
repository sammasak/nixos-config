"""A test's section of scripts/gate-probe.nix: the probe nixos:qa built once (GATE_PROBE), or, for a test run on
its own, a probe of that section alone. As a command it prints the section, for the shell gates.
Also the tests' shared check()/finish(); a test importing them needs its script dir on sys.path
(`python scripts/test-X.py`, not `python -I`)."""
import fcntl
import json
import os
import subprocess
import sys
import time

failed = 0
OWNER = "scripts/" + os.path.basename(sys.argv[0])


def check(ok, what):
    """A FAIL line names the test that printed it: the gate interleaves several tests' output."""
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def finish():
    sys.exit(1 if failed else 0)


# GATE_PROBE in a scheduled nixos:qa whose probe was red (devenv.nix): a test reading a section exits SKIPPED, which
# the gate records as skipped, not as a red of its own for the probe's reason
PROBE_RED, SKIPPED = "red", 77


def section(name):
    if os.environ.get("GATE_PROBE") == PROBE_RED:
        print(f"gate_probe: {OWNER} skipped: it reads the gate probe's {name} section, and the probe is red in this run",
              file=sys.stderr, flush=True)
        sys.exit(SKIPPED)
    path = os.environ.get("GATE_PROBE") or own_section(name)
    with open(path) as f:
        return json.load(f)[name]


LIGHT = "/run/work-locks/light-work.lock"
LIGHT_WAIT = 900


def own_section(name):
    """The section built alone, under the light-work lane as the whole probe is (devenv.nix probe) unless a caller holds
    it (WORK_LOCKS_HELD): this process holds the lock, its nix does not inherit it (PEP 446)."""
    argv = ["nix", "build", "--impure", "--no-link", "--print-out-paths", "--expr",
            f'(import ./scripts/gate-probe.nix {{ only = [ "{name}" ]; }}).json']
    fd = None
    if not os.environ.get("WORK_LOCKS_HELD") and os.path.exists(LIGHT):
        fd = os.open(LIGHT, os.O_RDONLY)
        # within 900 s, as the probe's flock -w 900
        until = time.monotonic() + LIGHT_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > until:
                    os.close(fd)
                    sys.exit(f"gate_probe: {LIGHT} still held after {LIGHT_WAIT} s")
                time.sleep(1)
    try:
        return subprocess.run(argv, check=True, stdout=subprocess.PIPE, text=True,
                              env={**os.environ, **({"WORK_LOCKS_HELD": "1"} if fd is not None else {})}).stdout.strip()
    finally:
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    print(json.dumps(section(sys.argv[1])))
