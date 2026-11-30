#!/usr/bin/env python3
"""`just drv-parity [BASE [HEAD]]`: every host's toplevel drvPath at two git refs (default origin/main as this checkout
last fetched it, and HEAD), evaluated, never built, and compared: exit 0 only when every host of either ref has the
same drvPath at both. A host that differs, is on one side only, or does not evaluate fails it, and is named one per line
on stdout and stderr. `just drv-paths [REF]` prints one ref's drvPaths.

Hosts are the ref's nixosConfigurations names, the aarch64 Pis included (a drvPath evaluates on x86). Each ref is
evaluated in a throwaway worktree at its commit: uncommitted edits are never seen, and a checkout holding some is warned
about, as is a HEAD that lacks commits of BASE (their changes would show as its own). A checkout's untracked .nix files,
which a git flake never sees, are named. One nix process per host, under the heavy-work lock, then the light one, as
scripts/pool_merge_check.py evaluates a host: never beside another heavy job or a push hook's evaluation; listing a
tree's hosts, which evaluates no host, takes the light one alone. The heavy lock is not taken again when this process or
an ancestor holds it (`flock -o`, heavy-lock, nixos:qa's NIXOS_QA_LOCKED), as pkgs/heavy-lock judges it; a host without
the lock files is refused. A host whose drvPath this user's eval record (scripts/eval_record.py) holds for the ref's
tree under this nix (written here, by pool-merge-check or by the flake check) is not evaluated again, and each one
evaluated here goes into it; two refs with one tree are evaluated once. `--skip HOST` leaves a host out on purpose,
reported as skipped; a host left out any other way fails, and a --skip naming no host of either ref fails before any
host is evaluated.

Usage: drv_parity.py compare [BASE [HEAD]] [--skip HOST]...
       drv_parity.py show [REF] [--skip HOST]..."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import eval_record
import pool_merge_check as pmc

sys.path.insert(0, str(pmc.ROOT / "pkgs/heavy-lock"))
import heavy_lock  # noqa: E402

LOCK = pmc.LOCK
LIGHT = pmc.LIGHT


def say(text: str) -> None:
    print(f"drv-parity: {text}", file=sys.stderr, flush=True)


def git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@dataclass
class Tree:
    """One git tree, evaluated in its worktree: its host names (None until listed, or when the listing failed, error
    says why), each host's drvPath, the hosts that did not evaluate with nix's error, and its evaluations' seconds."""

    tree: str
    work: pathlib.Path
    hosts: list[str] | None = None
    error: str | None = None
    drvs: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class Side:
    ref: str
    commit: str
    tree: Tree


def heavy_held() -> bool:
    """This process or an ancestor holds the heavy lock already, as pkgs/heavy-lock judges it: taking it again would
    wait on itself forever."""
    if os.environ.get("NIXOS_QA_LOCKED") == "1":
        return True
    st = os.stat(LOCK)
    lid = heavy_lock.lock_id(st)
    if os.environ.get("HEAVY_LOCK_HELD") == lid and heavy_lock.descends_from_holder(st):
        return True
    return heavy_lock.ancestor(heavy_lock.holders(lid)) is not None


@contextlib.contextmanager
def locks(heavy: bool, waits: list[float]) -> Iterator[None]:
    """Heavy (unless an ancestor holds it), then light, as pool_merge_check.run takes them."""
    with pmc.held(LOCK, waits) if heavy else contextlib.nullcontext(), pmc.held(LIGHT, waits):
        yield


def nix_eval(t: Tree, heavy: bool, attr: str, apply: str | None = None) -> tuple[str | None, str, float]:
    """stdout of `nix eval --raw WORKTREE#ATTR` (None if it failed), nix's error, and its lock wait; its run's seconds
    go to t.seconds."""
    waits: list[float] = []
    argv = [*pmc.EVAL, *(["--apply", apply] if apply else []), f"{t.work}#{attr}"]
    with locks(heavy, waits):
        start = time.monotonic()
        r = subprocess.run(argv, capture_output=True, text=True, check=False)
        t.seconds += time.monotonic() - start
    lines = [line.strip() for line in r.stderr.splitlines() if line.strip()]
    # nix puts a bare "error:" above the trace; the last error line with text is the cause
    errors = [line for line in lines if line.startswith("error:") and line != "error:"]
    err = errors[-1] if errors else lines[-1] if lines else f"exit {r.returncode}"
    return (r.stdout.strip() if r.returncode == 0 else None), err, sum(waits)


def worktree(repo: pathlib.Path, commit: str, stack: contextlib.ExitStack) -> pathlib.Path:
    """A detached worktree at commit, removed when stack closes; a removal that fails is said, its directory deleted."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="drv-parity-"))

    def remove() -> None:
        r = subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(work)], capture_output=True,
                           text=True, check=False)
        if r.returncode != 0 and work.exists():
            say(f"git worktree remove {work} failed ({r.stderr.strip()}): `git worktree prune` clears its entry")
        shutil.rmtree(work, ignore_errors=True)

    stack.callback(remove)
    git(repo, "worktree", "add", "--quiet", "--detach", str(work), commit)
    return work


def list_hosts(t: Tree, ref: str) -> None:
    """t's host names, under the light lock alone: no host is evaluated, so a recorded tree waits on no heavy job."""
    names, err, wait = nix_eval(t, False, "nixosConfigurations", "c: builtins.toJSON (builtins.attrNames c)")
    if names is None:
        t.error = f"listing nixosConfigurations failed: {err}"
        say(f"{ref}: {t.error}")
        return
    t.hosts = json.loads(names)
    say(f"{ref}: {len(t.hosts)} host(s) listed in {t.seconds:.0f} s (after {wait:.0f} s waiting for the locks)")


def evaluate(t: Tree, ref: str, heavy: bool, skip: set[str]) -> None:
    recorded = eval_record.toplevels(t.work)
    for host in t.hosts or []:
        if host in skip:
            continue
        if host in recorded:
            t.drvs[host] = recorded[host]
            say(f"{ref}: {host} cached (eval record of tree {t.tree[:12]}; NIXOS_EVAL_RECORD=0 evaluates it)")
            continue
        start = t.seconds
        # quoted: a host name is one attribute, a dot in it included
        drv, err, wait = nix_eval(t, heavy, f'nixosConfigurations."{host}".config.system.build.toplevel.drvPath')
        secs = t.seconds - start
        if drv is None or not eval_record.DRV.fullmatch(drv):
            t.failed[host] = err if drv is None else f"not a drvPath: {drv!r}"
            say(f"{ref}: {host} FAILED in {secs:.0f} s: {t.failed[host]}")
            continue
        t.drvs[host] = drv
        eval_record.put(t.work, t.tree, tops={host: drv})
        say(f"{ref}: {host} evaluated in {secs:.0f} s (after {wait:.0f} s waiting for the locks)")


def report(names: list[str], what: str) -> None:
    if names:
        for out in (sys.stdout, sys.stderr):
            print(f"drv-parity: {what}:", *names, sep="\n", file=out, flush=True)


def skipped(skip: set[str]) -> str:
    return f"; skipped by --skip: {' '.join(sorted(skip))}" if skip else ""


def compare(base: Side, head: Side, skip: set[str]) -> int:
    b, h = base.tree, head.tree
    hosts = sorted(set(b.drvs) | set(h.drvs) | set(b.failed) | set(h.failed))
    rows = [("host", f"base {base.ref} {base.commit[:12]}", f"head {head.ref} {head.commit[:12]}", "")]
    differ, failed = [], []
    for host in hosts:
        was, now = b.drvs.get(host), h.drvs.get(host)
        if host in b.failed or host in h.failed:
            failed.append(f"{host}: {b.failed.get(host) or h.failed.get(host)}")
            verdict = "failed"
        elif was == now:
            verdict = "same"
        else:
            differ.append(host)
            verdict = "added" if was is None else "removed" if now is None else "differs"
        rows.append((host, was or "-", now or "-", verdict))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)), r[3])
    print(f"drv-parity: {len(hosts)} host(s): {len(hosts) - len(differ) - len(failed)} same, {len(differ)} differ, "
          f"{len(failed)} failed{skipped(skip)}")
    report(differ, "hosts that differ")
    report(failed, "hosts that did not evaluate")
    return 1 if differ or failed else 0


def show(side: Side, skip: set[str]) -> int:
    for host, drv in sorted(side.tree.drvs.items()):
        print(host, drv)
    print(f"drv-parity: {len(side.tree.drvs)} host(s) at {side.ref} {side.commit[:12]}{skipped(skip)}")
    report([f"{h}: {e}" for h, e in sorted(side.tree.failed.items())], "hosts that did not evaluate")
    return 1 if side.tree.failed else 0


def run(refs: list[str], skip: set[str], stack: contextlib.ExitStack) -> list[Side] | None:
    """Each ref's side with its hosts evaluated, in order: every ref resolved, every distinct tree's host names listed,
    --skip checked against them, then the drvPaths. None when a lock file, a listing or --skip fails, said."""
    repo = pathlib.Path(git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
    if not (LOCK.exists() and LIGHT.exists()):
        say(f"refused: it evaluates only under {LOCK} and {LIGHT}, and this host lacks one")
        return None
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        say("this checkout has uncommitted edits, which are not compared: commit them, then run it again")
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "--", "*.nix").split()
    if untracked:
        say(f"untracked .nix files, which no ref holds and so are not compared: {' '.join(untracked)}")
    commits = [(r, git(repo, "rev-parse", "--verify", "--end-of-options", f"{r}^{{commit}}")) for r in refs]
    if len(commits) == 2:
        (base, b), (head, h) = commits
        if b == h:
            say(f"{base} and {head} are one commit, {b[:12]}: every host is the same by construction")
        behind = git(repo, "rev-list", "--count", f"{h}..{b}")
        if behind != "0":
            say(f"{head} lacks {behind} commit(s) of {base}, whose changes show as differences: merge {base} first, or "
                f"compare with the merge base, {git(repo, 'merge-base', b, h)[:12]}")
    trees: dict[str, tuple[str, Tree]] = {}
    sides = []
    for ref, commit in commits:
        tree = git(repo, "rev-parse", f"{commit}^{{tree}}")
        if tree in trees:
            say(f"{ref} ({commit[:12]}) has the tree of {trees[tree][0]}, {tree[:12]}: evaluated once")
        else:
            trees[tree] = (ref, Tree(tree, worktree(repo, commit, stack)))
        sides.append(Side(ref, commit, trees[tree][1]))
    heavy = not heavy_held()
    if not heavy:
        say(f"{LOCK} is held by this process or an ancestor already: only the light lock is taken")
    for ref, t in trees.values():
        list_hosts(t, ref)
    if any(t.error for _, t in trees.values()):
        return None
    unknown = skip - {h for _, t in trees.values() for h in t.hosts or []}
    if unknown:
        say(f"--skip names no host of {' or '.join(refs)}: {' '.join(sorted(unknown))}")
        return None
    for ref, t in trees.values():
        evaluate(t, ref, heavy, skip)
    return sides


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
    refs = [a.base, a.head] if a.cmd == "compare" else [a.ref]
    skip = set(a.skip)
    start = time.monotonic()
    sides: list[Side] | None = None
    # a TERM (a slot stopped) or HUP (a closed terminal) while this waits on a lock unwinds like an exit, so the
    # worktrees are removed
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda signum, _: sys.exit(128 + signum))
    try:
        with contextlib.ExitStack() as stack:
            sides = run(refs, skip, stack)
            if sides is None:
                return 1
            return compare(*sides, skip) if a.cmd == "compare" else show(sides[0], skip)
    except subprocess.CalledProcessError as e:
        say(f"{' '.join(e.cmd)}: {(e.stderr or '').strip() or f'exit {e.returncode}'}")
        return 1
    finally:
        firsts: dict[str, Side] = {}
        for x in sides or []:
            firsts.setdefault(x.tree.tree, x)
        evals = ", ".join(f"{x.ref} {x.tree.seconds:.0f} s" for x in firsts.values())
        print(f"drv-parity: {time.monotonic() - start:.0f} s in total" + (f" (evaluations: {evals})" if evals else ""),
              flush=True)


if __name__ == "__main__":
    sys.exit(main())
