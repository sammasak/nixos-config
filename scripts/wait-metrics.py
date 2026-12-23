#!/usr/bin/env python3
"""Wait for an exporter started in the background to answer with its metrics, for a check that scrapes it in a build
sandbox (flake-modules/grafana-dashboards-check.nix's node-exporter, flake-modules/llm-bench.nix's GPU exporter).

Usage: wait-metrics.py NAME URL OUT LOG PID SECONDS [PATTERN...]

Poll URL until a successful answer holds every PATTERN (a Python regex, re.M, not grep's BRE), at most SECONDS in
all, a slow body included, and stop early once the exporter PID has exited; redirects are followed. Save that body to
OUT by renaming a new file over it. Otherwise fail with "exporter did not start" after the exporter's LOG."""
import http.client
import os
import re
import sys
import tempfile
import time
import urllib.request


def fetch(url: str, deadline: float) -> bytes | None:
    """URL's body when it answers with a success status and all of it arrives before DEADLINE, else None."""
    chunks = []
    try:
        with urllib.request.urlopen(url, timeout=min(5.0, deadline - time.monotonic())) as response:
            while chunk := response.read1(65536):
                if time.monotonic() >= deadline:
                    return None
                chunks.append(chunk)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return b"".join(chunks)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def save(out: str, body: bytes) -> None:
    """Write BODY to a new file beside OUT and rename it over OUT, removing it if that fails."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(out) or ".", prefix=".wait-metrics-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        os.replace(tmp, out)
    except BaseException:
        os.unlink(tmp)
        raise


def fail(log: str, message: str) -> int:
    with open(log, "rb") as f:
        sys.stderr.buffer.write(f.read())
    sys.stderr.buffer.flush()
    print(f"exporter did not start: {message}", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    name, url, out, log, pid, seconds, *patterns = argv
    wanted = [(p, re.compile(os.fsencode(p), re.M)) for p in patterns]
    missing = list(patterns)
    deadline = time.monotonic() + int(seconds)
    while time.monotonic() < deadline:
        body = fetch(url, deadline)
        if body is not None:
            missing = [p for p, rx in wanted if not rx.search(body)]
            if not missing:
                save(out, body)
                return 0
        if not alive(int(pid)):
            return fail(log, f"{name} (pid {pid}) exited before {url} answered")
        time.sleep(max(0.0, min(0.5, deadline - time.monotonic())))
    lacking = f" with {' '.join(missing)}" if missing else ""
    return fail(log, f"{name} gave no metrics at {url}{lacking} in {seconds} s")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
