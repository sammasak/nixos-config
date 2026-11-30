#!/usr/bin/env python3
"""`just drv-parity [BASE] [HEAD]`: every host's toplevel drvPath at two git refs (default origin/main as this checkout
last fetched it, and HEAD), evaluated, never built, and compared: exit 0 only when every host of either ref has the
same drvPath at both. A host that differs, is on one side only, or does not evaluate fails it, and is named one per line
on stdout and stderr. `just drv-paths [REF]` prints one ref's drvPaths. A #295 refactor cites the compare as its
evidence that no host changed.

Hosts are the ref's nixosConfigurations names, the aarch64 Pis included (a drvPath evaluates on x86). Each ref is
evaluated in a throwaway worktree at its commit, so the working tree's edits are never seen. One nix process per host,
each under the heavy-work lock, then the light one, as scripts/pool_merge_check.py evaluates a host: never beside
another heavy job or a push hook's evaluation on the slot. A host whose drvPath this user's eval record
(scripts/eval_record.py) holds for the ref's tree under this nix is not evaluated again, and each one evaluated here goes
into it; two refs with one tree are evaluated once. `--skip HOST` leaves a host out on purpose, reported as skipped; a
host left out any other way fails the run.

Usage: drv_parity.py compare [BASE] [HEAD] [--skip HOST]...
       drv_parity.py show [REF] [--skip HOST]..."""

from __future__ import annotations

import argparse
import contextlib
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass

import eval_record
import pool_merge_check as pmc

LOCK = pmc.LOCK
LIGHT = pmc.LIGHT
# the failure of a ref whose host names did not evaluate, in place of a host name
LISTING = "(nixosConfigurations)"


def say(text: str) -> None:
    print(f"drv-parity: {text}", file=sys.stderr, flush=True)


def git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@dataclass
class Side:
    """One ref as evaluated: its commit and tree, its nixosConfigurations names, each host's drvPath, the hosts that did
    not evaluate with their error, and the seconds its evaluations ran (lock waits apart)."""

    ref: str
    commit: str
    tree: str
    hosts: list[str]
    drvs: dict[str, str]
    failed: dict[str, str]
    seconds: float


@contextlib.contextmanager
def locks(waits: list[float]) -> Iterator[None]:
    """Heavy, then light, as pool_merge_check.run takes them; a host without /run/work-locks has no job to wait for."""
    if not LOCK.exists():
        yield
        return
    with pmc.held(LOCK, waits), pmc.held(LIGHT, waits):
        yield


def nix_eval(tree: pathlib.Path, attr: str, apply: str | None = None) -> tuple[str | None, str, float, float]:
    """stdout of `nix eval --raw TREE#ATTR` (None if it failed), its error, its seconds and its lock wait."""
    waits: list[float] = []
    argv = [*pmc.EVAL, *(["--apply", apply] if apply else []), f"{tree}#{attr}"]
    with locks(waits):
        start = time.monotonic()
        r = subprocess.run(argv, capture_output=True, text=True, check=False)
        secs = time.monotonic() - start
    lines = [line.strip() for line in r.stderr.splitlines() if line.strip()]
    # nix puts a bare "error:" above the trace; the last error line with text is the cause
    errors = [line for line in lines if line.startswith("error:") and line != "error:"]
    err = errors[-1] if errors else lines[-1] if lines else f"exit {r.returncode}"
    return (r.stdout.strip() if r.returncode == 0 else None), err.strip(), secs, sum(waits)


def evaluate(repo: pathlib.Path, ref: str, skip: set[str], done: dict[str, Side]) -> Side:
    """ref's hosts and drvPaths, from done when its tree was evaluated in this run, else in a worktree at ref."""
    commit = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    tree = git(repo, "rev-parse", f"{commit}^{{tree}}")
    if tree in done:
        say(f"{ref} ({commit[:12]}) has tree {tree[:12]}, evaluated above: not evaluated again")
        return Side(ref, commit, tree, done[tree].hosts, done[tree].drvs, done[tree].failed, 0.0)
    work = pathlib.Path(tempfile.mkdtemp(prefix="drv-parity-"))
    git(repo, "worktree", "add", "--quiet", "--detach", str(work), commit)
    try:
        side = evaluate_tree(work, ref, commit, tree, skip)
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(work)], capture_output=True,
                       check=False)
        shutil.rmtree(work, ignore_errors=True)
    done[tree] = side
    return side


def evaluate_tree(work: pathlib.Path, ref: str, commit: str, tree: str, skip: set[str]) -> Side:
    side = Side(ref, commit, tree, [], {}, {}, 0.0)
    names, err, secs, _ = nix_eval(work, "nixosConfigurations", "c: toString (builtins.attrNames c)")
    side.seconds += secs
    if names is None:
        side.failed[LISTING] = err
        say(f"{ref} ({commit[:12]}): listing nixosConfigurations failed: {err}")
        return side
    side.hosts = names.split()
    recorded = eval_record.toplevels(work)
    for host in side.hosts:
        if host in skip:
            continue
        if host in recorded:
            side.drvs[host] = recorded[host]
            say(f"{ref}: {host} cached (eval record of tree {tree[:12]}; NIXOS_EVAL_RECORD=0 evaluates it)")
            continue
        drv, err, secs, wait = nix_eval(work, f"nixosConfigurations.{host}.config.system.build.toplevel.drvPath")
        side.seconds += secs
        if drv is None or not eval_record.DRV.fullmatch(drv):
            side.failed[host] = err if drv is None else f"not a drvPath: {drv!r}"
            say(f"{ref}: {host} FAILED in {secs:.0f} s: {side.failed[host]}")
            continue
        side.drvs[host] = drv
        eval_record.put(work, tree, tops={host: drv})
        say(f"{ref}: {host} evaluated in {secs:.0f} s (after {wait:.0f} s waiting for the locks)")
    return side


def report(names: list[str], what: str) -> None:
    if names:
        for out in (sys.stdout, sys.stderr):
            print(f"drv-parity: {what}:", *names, sep="\n", file=out, flush=True)


def compare(base: Side, head: Side, skip: set[str]) -> int:
    hosts = sorted(set(base.drvs) | set(head.drvs) | set(base.failed) | set(head.failed))
    rows = [("host", f"base {base.ref} {base.commit[:12]}", f"head {head.ref} {head.commit[:12]}", "")]
    differ, failed = [], []
    for h in hosts:
        b, t = base.drvs.get(h), head.drvs.get(h)
        if h in base.failed or h in head.failed:
            failed.append(h)
            verdict = "failed"
        elif b == t:
            verdict = "same"
        else:
            differ.append(h)
            verdict = "added" if b is None else "removed" if t is None else "differs"
        rows.append((h, b or "-", t or "-", verdict))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)), r[3])
    skipped = sorted(skip)
    print(f"drv-parity: {len(hosts)} host(s): {len(hosts) - len(differ) - len(failed)} same, {len(differ)} differ, "
          f"{len(failed)} failed" + (f", skipped by --skip: {' '.join(skipped)}" if skipped else ""))
    report(differ, "hosts that differ")
    report([f"{h}: {base.failed.get(h) or head.failed.get(h)}" for h in failed], "hosts that did not evaluate")
    return 1 if differ or failed else 0


def show(side: Side, skip: set[str]) -> int:
    for h, drv in sorted(side.drvs.items()):
        print(h, drv)
    if skip:
        print(f"drv-parity: skipped by --skip: {' '.join(sorted(skip))}")
    report([f"{h}: {e}" for h, e in sorted(side.failed.items())], "hosts that did not evaluate")
    return 1 if side.failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare")
    c.add_argument("base", nargs="?", default="origin/main")
    c.add_argument("head", nargs="?", default="HEAD")
    s = sub.add_parser("show")
    s.add_argument("ref", nargs="?", default="HEAD")
    for p in (c, s):
        p.add_argument("--skip", action="append", default=[], metavar="HOST")
    a = ap.parse_args(argv)
    skip = set(a.skip)
    start = time.monotonic()
    try:
        repo = pathlib.Path(git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
        done: dict[str, Side] = {}
        sides = [evaluate(repo, r, skip, done) for r in ((a.base, a.head) if a.cmd == "compare" else (a.ref,))]
    except subprocess.CalledProcessError as e:
        say(f"{' '.join(e.cmd)}: {(e.stderr or '').strip() or f'exit {e.returncode}'}")
        return 1
    unknown = skip - {h for x in sides for h in x.hosts}
    if unknown and not any(LISTING in x.failed for x in sides):
        say(f"--skip names no host of {' or '.join(x.ref for x in sides)}: {' '.join(sorted(unknown))}")
        return 1
    rc = compare(*sides, skip) if a.cmd == "compare" else show(sides[0], skip)
    evals = ", ".join(f"{x.ref} {x.seconds:.0f} s" for x in sides)
    print(f"drv-parity: {time.monotonic() - start:.0f} s in total (evaluations: {evals})")
    return rc


if __name__ == "__main__":
    sys.exit(main())
