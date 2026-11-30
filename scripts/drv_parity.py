#!/usr/bin/env python3
"""Every host's toplevel drvPath at two git refs, evaluated (no toplevel built) and compared: the evidence a refactor
cites that no host changed. Docs: docs/flake-wiring.md, "Proving a refactor moves no host".

Usage: drv_parity.py compare [BASE [HEAD]] [--skip HOST]...    BASE origin/main as last fetched, HEAD HEAD
       drv_parity.py show [REF] [--skip HOST]...               `host drvPath` lines on stdout, the rest on stderr

Exit status:
  0  every host of either ref has the same drvPath at both
  1  a host differs, is on one side only, or does not evaluate (each named on stdout and stderr, with the side and
     nix's error), or the head's hosts do not list (a flake.lock that does not pin an input among the causes)
  2  it could not compare: a ref that is not a commit, a --skip naming no host, a base whose hosts do not list, no
     lock files

What it does:
  - Hosts are each ref's nixosConfigurations names, the aarch64 Pis included (a drvPath evaluates on x86).
  - Each ref is evaluated in a throwaway worktree at its commit, with its flake.lock as committed. Uncommitted edits
    and untracked .nix files are never seen; with HEAD among the refs, they are warned about.
  - One nix process per host, under the heavy-work lock and then the light one, as pool_merge_check.py evaluates;
    listing a tree's hosts takes the light lock alone. A lock another process holds is named before the wait, and
    one this process or an ancestor holds (`flock -o`, heavy-lock, NIXOS_QA_LOCKED) is not taken again.
  - A drvPath this user's eval record (eval_record.py) holds for the tree is not evaluated again; each one evaluated
    here is recorded. Two refs with one tree are evaluated once.
  - --skip HOST leaves a host out on purpose, said in the summary; a host left out any other way fails."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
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
import heavy_lock

LOCK = pmc.LOCK
LIGHT = pmc.LIGHT
# pool-merge-check's evaluation, with the committed lock only. Import-from-derivation stays on, so any IFD is built or
# substituted during evaluation: the Stylix hosts import base16-schemes through one, and fail to evaluate without it
EVAL = [*pmc.EVAL, "--no-update-lock-file"]


class Refused(Exception):
    """It cannot compare: exit 2, the reason said."""


def say(text: str) -> None:
    print(f"drv-parity: {text}", file=sys.stderr, flush=True)


def git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@dataclass
class Tree:
    """One git tree, evaluated in its worktree: its host names (empty until listed; error says why a listing failed),
    each host's drvPath, the hosts that did not evaluate with nix's error, and its evaluations' seconds."""

    tree: str
    work: pathlib.Path
    hosts: list[str] = field(default_factory=list)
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


def announce(lock: pathlib.Path) -> None:
    """Name lock's holder before a wait for it, as pkgs/heavy-lock does; a probe, released at once."""
    fd = os.open(lock, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # a holder in another PID namespace (the host, seen from a guest) shows as pid 0
        pids = heavy_lock.holders(heavy_lock.lock_id(os.fstat(fd)))
        say(f"waiting for {lock}, held by pid {' '.join(pids) or '?'}")
    finally:
        os.close(fd)


@contextlib.contextmanager
def locks(heavy: bool, waits: list[float]) -> Iterator[None]:
    """Heavy (unless an ancestor holds it), then light, as pool_merge_check.run takes them; each holder named first."""
    with contextlib.ExitStack() as held:
        for lock in (LOCK, LIGHT) if heavy else (LIGHT,):
            announce(lock)
            held.enter_context(pmc.held(lock, waits))
        yield


def nix_error(stderr: str, returncode: int) -> str:
    """nix's error from its last `error:` line on, a bare one joined to the message under it (a NixOS assertion's
    `Failed assertions:` and every assertion), the trace above it dropped."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    start = max((i for i, line in enumerate(lines) if line.startswith("error:")), default=None)
    if start is None:
        return lines[-1] if lines else f"exit {returncode}"
    first, *rest = lines[start:]
    if first == "error:" and rest:
        first, *rest = [f"error: {rest[0]}", *rest[1:]]
    return "\n".join([first, *rest])


def nix_eval(t: Tree, heavy: bool, attr: str, apply: str | None = None) -> tuple[str | None, str, float]:
    """stdout of `nix eval --raw WORKTREE#ATTR` (None if it failed), nix's error, and its lock wait; its run's seconds
    go to t.seconds."""
    waits: list[float] = []
    argv = [*EVAL, *(["--apply", apply] if apply else []), f"{t.work}#{attr}"]
    with locks(heavy, waits):
        start = time.monotonic()
        r = subprocess.run(argv, capture_output=True, text=True, check=False)
        t.seconds += time.monotonic() - start
    return (r.stdout.strip() if r.returncode == 0 else None), nix_error(r.stderr, r.returncode), sum(waits)


def worktree(repo: pathlib.Path, commit: str, stack: contextlib.ExitStack) -> pathlib.Path:
    """A detached worktree at commit, removed when stack closes; a removal that fails is said, its directory deleted."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="drv-parity-"))
    try:
        git(repo, "worktree", "add", "--quiet", "--detach", str(work), commit)
    except subprocess.CalledProcessError:
        shutil.rmtree(work, ignore_errors=True)
        raise

    def remove() -> None:
        r = subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(work)], capture_output=True,
                           text=True, check=False)
        if r.returncode != 0:
            say(f"git worktree remove {work} failed ({r.stderr.strip()}): `git worktree prune` clears its entry")
        shutil.rmtree(work, ignore_errors=True)

    stack.callback(remove)
    return work


def nix_string(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("${", "\\${") + '"'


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
    for host in t.hosts:
        if host in skip:
            continue
        if host in recorded:
            t.drvs[host] = recorded[host]
            say(f"{ref}: {host} cached (eval record of tree {t.tree[:12]}; NIXOS_EVAL_RECORD=0 evaluates it)")
            continue
        start = t.seconds
        attr = f"nixosConfigurations.{nix_string(host)}.config.system.build.toplevel.drvPath"
        drv, err, wait = nix_eval(t, heavy, attr)
        secs = t.seconds - start
        if drv is None or not eval_record.DRV.fullmatch(drv):
            t.failed[host] = err if drv is None else f"not a drvPath: {drv!r}"
            say(f"{ref}: {host} FAILED in {secs:.0f} s: {t.failed[host]}")
            continue
        t.drvs[host] = drv
        eval_record.put(t.work, t.tree, tops={host: drv})
        say(f"{ref}: {host} evaluated in {secs:.0f} s (after {wait:.0f} s waiting for the locks)")


def report(entries: list[str], what: str) -> None:
    """entries under a heading on stdout and stderr, one per line; an entry's later lines (nix's error) indented."""
    if entries:
        text = "\n".join(e.replace("\n", "\n    ") for e in entries)
        for out in (sys.stdout, sys.stderr):
            print(f"drv-parity: {what}:\n{text}", file=out, flush=True)


def skipped(skip: set[str]) -> str:
    return f"; skipped by --skip: {' '.join(sorted(skip))}" if skip else ""


def unlisted(side: Side) -> int:
    """A ref whose hosts do not list: said on stdout and stderr, and a failed verdict."""
    report([f"{side.ref} {side.commit[:12]}: {side.tree.error}"], "hosts that do not list")
    return 1


def compare(base: Side, head: Side, skip: set[str]) -> int:
    if head.tree.error:
        return unlisted(head)
    b, h = base.tree, head.tree
    hosts = sorted(set(b.drvs) | set(h.drvs) | set(b.failed) | set(h.failed))
    rows = [("host", f"base {base.ref} {base.commit[:12]}", f"head {head.ref} {head.commit[:12]}", "")]
    differ: list[str] = []
    failed: list[str] = []
    for host in hosts:
        was, now = b.drvs.get(host), h.drvs.get(host)
        errors = {side: t.failed[host] for side, t in (("base", b), ("head", h)) if host in t.failed}
        if errors:
            if len(errors) == 2 and errors["base"] == errors["head"]:
                errors = {"base and head": errors["base"]}
            failed += [f"{host} ({side}): {e}" for side, e in errors.items()]
            verdict = "failed"
        elif was == now:
            verdict = "same"
        else:
            differ.append(host)
            verdict = "added" if was is None else "removed" if now is None else "differs"
        rows.append((host, was or "-", now or "-", verdict))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)), r[3])
    print(f"drv-parity: {len(hosts)} host(s): {len(hosts) - len(differ) - len(failed)} same, {len(differ)} differ, "
          f"{len(failed)} failed{skipped(skip)}")
    report(differ, "hosts that differ")
    report(failed, "hosts that did not evaluate")
    return 1 if differ or failed else 0


def show(side: Side, skip: set[str]) -> int:
    if side.tree.error:
        return unlisted(side)
    for host, drv in sorted(side.tree.drvs.items()):
        print(host, drv)
    say(f"{len(side.tree.drvs)} host(s) at {side.ref} {side.commit[:12]}{skipped(skip)}")
    report([f"{h}: {e}" for h, e in sorted(side.tree.failed.items())], "hosts that did not evaluate")
    return 1 if side.tree.failed else 0


def warn_checkout(repo: pathlib.Path, commits: list[tuple[str, str]]) -> None:
    """What this run cannot see or would misread, said before it evaluates; the checkout's own state only when it is
    one of the refs."""
    if git(repo, "rev-parse", "HEAD") in (c for _, c in commits):
        if git(repo, "status", "--porcelain", "--untracked-files=no"):
            say("this checkout has uncommitted edits, which are not compared: commit them, then run it again")
        untracked = git(repo, "ls-files", "--others", "--exclude-standard", "--", "*.nix").split()
        if untracked:
            say(f"untracked .nix files, which no ref holds and so are not compared: {' '.join(untracked)}")
    if len(commits) == 2:
        (base, b), (head, h) = commits
        if b == h:
            say(f"{base} and {head} are one commit, {b[:12]}: every host is the same by construction")
        behind = git(repo, "rev-list", "--count", f"{h}..{b}")
        if behind != "0":
            say(f"{head} lacks {behind} commit(s) of {base}, whose changes show as differences: merge {base} first, or "
                f"compare with the merge base, {git(repo, 'merge-base', b, h)[:12]}")


def run(refs: list[str], skip: set[str], stack: contextlib.ExitStack) -> list[Side]:
    """Each ref's side with its hosts evaluated, in order: every ref resolved, every distinct tree's host names listed,
    --skip checked against them, then the drvPaths. Refused when a lock file, a ref, the base's listing or --skip is
    wrong; a head whose hosts do not list keeps its error, for the verdict."""
    repo = pathlib.Path(git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
    if not (LOCK.exists() and LIGHT.exists()):
        raise Refused(f"refused: it evaluates only under {LOCK} and {LIGHT}, and this host lacks one")
    commits = []
    for ref in refs:
        try:
            commits.append((ref, git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")))
        except subprocess.CalledProcessError:
            raise Refused(f"{ref} is not a commit") from None
    warn_checkout(repo, commits)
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
    if len(sides) == 2 and sides[0].tree.error and sides[0].tree is not sides[1].tree:
        raise Refused(f"{sides[0].ref} is no base to compare with: {sides[0].tree.error}")
    if any(t.error for _, t in trees.values()):
        return sides
    unknown = skip - {h for _, t in trees.values() for h in t.hosts}
    if unknown:
        raise Refused(f"--skip names no host of {' or '.join(refs)}: {' '.join(sorted(unknown))}")
    for ref, t in trees.values():
        evaluate(t, ref, heavy, skip)
    return sides


@contextlib.contextmanager
def signals_exit() -> Iterator[None]:
    """A TERM (a slot stopped), HUP (a closed terminal) or INT (Ctrl-C) unwinds like an exit, so the worktrees are
    removed; a second one is ignored until they are. The previous handlers are back afterwards."""
    sigs = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

    def leave(signum: int, _frame: object) -> None:
        for sig in sigs:
            signal.signal(sig, signal.SIG_IGN)
        sys.exit(128 + signum)

    before = {sig: signal.signal(sig, leave) for sig in sigs}
    try:
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)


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
    sides: list[Side] = []
    try:
        with signals_exit(), contextlib.ExitStack() as stack:
            sides = run(refs, skip, stack)
            if a.cmd == "show":
                return show(sides[0], skip)
            base, head = sides
            return compare(base, head, skip)
    except Refused as e:
        say(str(e))
        return 2
    except subprocess.CalledProcessError as e:
        say(f"{' '.join(e.cmd)}: {(e.stderr or '').strip() or f'exit {e.returncode}'}")
        return 2
    finally:
        firsts: dict[str, Side] = {}
        for x in sides:
            firsts.setdefault(x.tree.tree, x)
        evals = ", ".join(f"{x.ref} {x.tree.seconds:.0f} s" for x in firsts.values())
        print(f"drv-parity: {time.monotonic() - start:.0f} s in total" + (f" (evaluations: {evals})" if evals else ""),
              file=sys.stdout if a.cmd == "compare" else sys.stderr, flush=True)


if __name__ == "__main__":
    sys.exit(main())
