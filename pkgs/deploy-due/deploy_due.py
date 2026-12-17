#!/usr/bin/env python3
"""The condition and record of a per-host deploy unit on the deployer (#1514 step 20; S1 wires it).

deploy-due --repo URL HOST
    exit 0 when HOST is due: origin/main's head is not the sha recorded at HOST's last good deploy, and the scheduled
    gate on GATE_HOST did not fail on exactly that head (an unreadable gate state does not block); that head, the one
    checked, goes to STATE/HOST.rev for --run. Exit 1, the reason on stderr, when it is not due or git ls-remote fails.
deploy-due --canary UNIT
    exit 1 when UNIT is failed (a later host waits for the canary's next good deploy), else 0.
deploy-due --reachable TARGET
    exit 0 when `ssh deploy@TARGET true` succeeds, else 1 with "down or asleep: skipped": an ExecCondition skips on 1 to
    254, and ssh's 255 would fail the unit instead (and page).
deploy-due --idle TARGET
    exit 0 when TARGET is idle, else 1 with what keeps it busy. Idle, read in one `ssh deploy@TARGET`: no process in a
    guest (its cgroup under container@devN.service or container@piN.service) whose comm is claude or pi (as nix's
    .claude-wrapped or .pi-wrapped too), and no holder of /run/work-locks/heavy-work.lock (a /proc/locks line on its
    device and inode that is not a -> waiter). A failed ssh or a reading without both parts is busy, never idle.
deploy-due --repo URL --head HOST
    print main's head as `git ls-remote` gives it now: what a due check of HOST checks and hands to --run.
deploy-due --run HOST --flake BASE -- PREFIX...
    exec PREFIX (the lane's flock and nix) with `run --inputs-from BASE?rev=SHA deploy-rs -- BASE?rev=SHA#HOST
    --skip-checks`, SHA from STATE/HOST.rev: the head the due check resolved with `git ls-remote` (fresh, never nix's
    fetcher cache, which serves `?ref=main` up to tarball-ttl old) and checked against the gate, as an immutable rev;
    exit 1 without a rev there.
deploy-due --repo URL --record HOST
    one platform `deploy` record (result=ok; seconds since deploy-HOST.service's ExecStart began, so the deploy lane's
    wait counts and its conditions do not) for the rev --run deployed (STATE/HOST.rev), then that rev to STATE/HOST.sha;
    exit 1, writing no sha, when no rev was written, or the record fails or the journal refuses it
    (PLATFORM_RECORD_REQUIRE_JOURNAL=1), so the unit fails and the next run tries again.
    The gate's ssh has a connect timeout only: the unit's TimeoutStartSec bounds it."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time

LOCK = "/run/work-locks/heavy-work.lock"
GUEST = re.compile(r"/container@((?:dev|pi)[0-9]+)\.service(?:/|$)")
AGENTS = {"claude", "pi"}
IDLE_READ = f"ps -eo cgroup=,comm= && echo @@ && stat -L -c '%Hd %Ld %i' {LOCK} && echo @@ && cat /proc/locks"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]


def say(text: str) -> None:
    print(f"deploy-due: {text}", file=sys.stderr, flush=True)


def main_head(repo: str) -> str | None:
    out = subprocess.run(["git", "ls-remote", repo, "refs/heads/main"], capture_output=True, text=True, check=False)
    head = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        say(f"git ls-remote {repo} gave no main head (exit {out.returncode}): {out.stderr.strip()[-200:]}")
        return None
    return head


def gate_red_on(gate_host: str, gate_state: str, head: str) -> bool:
    out = subprocess.run([*SSH, f"deploy@{gate_host}", f"cat {gate_state}"], capture_output=True, text=True,
                         check=False)
    try:
        st = json.loads(out.stdout) if out.returncode == 0 else None
        red = st is not None and str(st["head"]) == head and str(st["result"]) == "fail"
    except (ValueError, KeyError, TypeError):
        st, red = None, False
    if st is None:
        say(f"could not read the gate's state {gate_host}:{gate_state} (exit {out.returncode}): not blocking")
    return red


def busy(reading: str) -> list[str]:
    parts = reading.split("@@\n")
    if len(parts) != 3 or len(parts[1].split()) != 3:
        return [f"no complete reading of its guests and {LOCK}"]
    why = []
    for line in parts[0].splitlines():
        cgroup, _, comm = line.strip().partition(" ")
        guest = GUEST.search(cgroup)
        name = comm.strip().removeprefix(".").removesuffix("-wrapped")
        if guest and name in AGENTS:
            why.append(f"{name} running in {guest.group(1)}")
    major, minor, inode = (int(n) for n in parts[1].split())
    lock = f"{major:02x}:{minor:02x}:{inode}"
    if any(lock in line.split() and "->" not in line.split() for line in parts[2].splitlines()):
        why.append(f"{LOCK} held")
    return why


def idle(target: str) -> int:
    out = subprocess.run([*SSH, f"deploy@{target}", IDLE_READ], capture_output=True, text=True, check=False)
    why = busy(out.stdout) if out.returncode == 0 else [f"ssh exited {out.returncode}: {out.stderr.strip()[-200:]}"]
    if why:
        say(f"{target} is not idle: {'; '.join(why)}")
    return 1 if why else 0


def due(a: argparse.Namespace) -> int:
    head = main_head(a.repo)
    if head is None:
        return 1
    sha = a.state / f"{a.host}.sha"
    if sha.exists() and sha.read_text().strip() == head:
        say(f"{a.host} already runs main's head {head[:12]}: not due")
        return 1
    if gate_red_on(a.gate_host, a.gate_state, head):
        say(f"the scheduled gate failed on main's head {head[:12]}: not due")
        return 1
    write(a.state, f"{a.host}.rev", head)
    return 0


def seconds(unit: str) -> str:
    out = subprocess.run(["systemctl", "show", "-P", "ExecMainStartTimestampMonotonic", unit], capture_output=True,
                         text=True, check=False)
    start = out.stdout.strip()
    return str(round(time.monotonic() - int(start) / 1e6)) if start.isdigit() and int(start) > 0 else "unknown"


def write(state: pathlib.Path, name: str, sha: str) -> None:
    state.mkdir(parents=True, exist_ok=True)
    (state / f".{name}").write_text(sha + "\n")
    (state / f".{name}").replace(state / name)


def deployed(state: pathlib.Path, host: str) -> str | None:
    revf = state / f"{host}.rev"
    rev = revf.read_text().strip() if revf.exists() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", rev):
        say(f"no rev in {revf} from the due check: refusing")
        return None
    return rev


def run(a: argparse.Namespace, prefix: list[str]) -> int:
    head = deployed(a.state, a.run)
    if head is None:
        return 1
    flake = f"{a.flake}?rev={head}"
    say(f"deploying main's head {head[:12]} to {a.run}")
    os.execvp(prefix[0], [*prefix, "run", "--inputs-from", flake, "deploy-rs", "--", f"{flake}#{a.run}",
                          "--skip-checks"])


def record(a: argparse.Namespace) -> int:
    head = deployed(a.state, a.record)
    if head is None:
        return 1
    rec = subprocess.run(["platform-record", "deploy", f"node={a.record}", "result=ok",
                          f"seconds={seconds(f'deploy-{a.record}.service')}", "rolled_back=0", "units_restarted=0",
                          "failed_units=0", f"sha={head[:7]}"],
                         env={**os.environ, "PLATFORM_RECORD_REQUIRE_JOURNAL": "1"}, check=False)
    if rec.returncode != 0:
        say(f"platform-record exited {rec.returncode}: no deploy record, so no sha either; the next run deploys again")
        return 1
    write(a.state, f"{a.record}.sha", head)
    (a.state / f"{a.record}.rev").unlink()
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="deploy-due")
    p.add_argument("--repo")
    p.add_argument("--gate-host", default="acer-swift")
    p.add_argument("--gate-state", default="/var/lib/scheduled-gate/state.json")
    p.add_argument("--state", type=pathlib.Path, default=pathlib.Path("/var/lib/deploy"))
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--canary", metavar="UNIT")
    mode.add_argument("--reachable", metavar="TARGET")
    mode.add_argument("--idle", metavar="TARGET")
    mode.add_argument("--record", metavar="HOST")
    mode.add_argument("--head", metavar="HOST")
    mode.add_argument("--run", metavar="HOST")
    mode.add_argument("host", nargs="?")
    p.add_argument("--flake", help="with --run: the flake URL without ?ref or ?rev")
    prefix = argv[argv.index("--") + 1:] if "--" in argv else []
    a = p.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    if a.reachable:
        up = subprocess.run([*SSH, f"deploy@{a.reachable}", "true"], check=False).returncode == 0
        if not up:
            say(f"{a.reachable} down or asleep: skipped")
        return 0 if up else 1
    if a.idle:
        return idle(a.idle)
    if a.run:
        if not a.flake or not prefix:
            p.error("--run needs --flake BASE and the command after --")
        return run(a, prefix)
    if a.canary:
        failed = subprocess.run(["systemctl", "is-failed", "--quiet", a.canary], check=False).returncode == 0
        if failed:
            say(f"{a.canary} is failed: not due until its next good deploy")
        return 1 if failed else 0
    if not a.repo:
        p.error("--repo is required with HOST, --head or --record")
    if a.head:
        head = main_head(a.repo)
        if head is not None:
            print(head)
        return 0 if head else 1
    if a.record:
        return record(a)
    return due(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
