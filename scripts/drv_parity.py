#!/usr/bin/env python3
"""Every host's toplevel drvPath, every deploy-rs node and the deploy settings outside nodes at two git refs, evaluated
(no toplevel built) and compared: the evidence a refactor cites that no host changed. Docs: docs/flake-wiring.md,
"Proving a refactor moves no host".

Usage: drv_parity.py compare [BASE [HEAD]] [--skip HOST]...    BASE the merge base of origin/main and HEAD, HEAD HEAD
       drv_parity.py show [REF] [--skip HOST]...               `host drvPath` lines on stdout, the rest on stderr

Exit status:
  0  every host of either ref has the same drvPath at both, every node the same JSON and the settings too
  1  a host or node differs, is on one side only, or does not evaluate, or the settings differ (each named on stdout
     and stderr, with the side and nix's error), or the head's (show's ref's) hosts or deploy do not list (a
     flake.lock not pinning an input among causes)
  2  it could not compare: a ref that is not a commit, a --skip naming no host, a base whose hosts do not list, no
     lock files

What it does:
  - Hosts are each ref's nixosConfigurations names, the aarch64 Pis included (a drvPath evaluates on x86). compare
    also lists `deploy.nodes` and evaluates each node as JSON, each profile path as its drvPath (a node is named
    `node NAME`), and `deploy` minus nodes as `deploy-settings`; --skip HOST skips the node of that name too.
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
import itertools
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
    r = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return r.stdout.rstrip("\n")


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
    nodes: list[str] = field(default_factory=list)
    deploy: dict[str, str] = field(default_factory=dict)
    deploy_failed: dict[str, str] = field(default_factory=dict)


@dataclass
class Eval:
    out: str | None
    error: str
    seconds: float
    wait: float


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
        # a holder in another PID namespace (another slot, or the host seen from a guest) is not in /proc/locks here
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
    """nix's last error, a bare `error:` joined to its next line (`Failed assertions:`), after each failed build's error
    and log (an IFD's dependency), traces dropped; else its last line and status; a signal kill always named."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    starts = [i for i, line in enumerate(lines) if line.startswith("error:")]
    status = f"killed by signal {-returncode}" if returncode < 0 else f"exit {returncode}"
    if not starts:
        return f"{lines[-1]} ({status})" if lines else status
    first, *rest = lines[starts[-1]:]
    if first == "error:" and rest:
        first, *rest = [f"error: {rest[0]}", *rest[1:]]
    last = [first, *rest]
    builds: dict[str, list[str]] = {}
    for i, j in itertools.pairwise(starts):
        block = [line for line in lines[i:j] if not line.startswith(("building '", "warning:"))]
        if block[0].startswith(("error: Cannot build", "error: builder for")) and block != last[:len(block)]:
            builds.setdefault(block[0], block)
    killed = [f"({status})"] if returncode < 0 else []
    return "\n".join([*itertools.chain.from_iterable(builds.values()), *last, *killed])


def nix_eval(work: pathlib.Path, heavy: bool, attr: str, apply: str | None = None) -> Eval:
    """`nix eval --raw WORK#ATTR`: its stdout (None if it failed), nix's error, its seconds and its lock wait."""
    waits: list[float] = []
    argv = [*EVAL, *(["--apply", apply] if apply else []), f"{work}#{attr}"]
    with locks(heavy, waits):
        start = time.monotonic()
        r = subprocess.run(argv, capture_output=True, text=True, check=False)
        seconds = time.monotonic() - start
    return Eval(r.stdout.strip() if r.returncode == 0 else None, nix_error(r.stderr, r.returncode), seconds, sum(waits))


def worktree(repo: pathlib.Path, commit: str, stack: contextlib.ExitStack) -> pathlib.Path:
    """A detached worktree at commit, removed when stack closes; a removal that fails is said, its directory deleted."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="drv-parity-"))
    try:
        git(repo, "worktree", "add", "--quiet", "--detach", str(work), commit)
    except BaseException as e:
        shutil.rmtree(work, ignore_errors=True)
        if not isinstance(e, subprocess.CalledProcessError):
            say(f"stopped while adding worktree {work}: `git worktree prune` clears any entry it left")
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


def list_hosts(t: Tree, ref: str, deploy: bool) -> None:
    """t's host names (and with deploy its node names and settings), under the light lock alone: no host is
    evaluated, so a recorded tree waits on no heavy job."""
    e = nix_eval(t.work, False, "nixosConfigurations", "c: builtins.toJSON (builtins.attrNames c)")
    t.seconds += e.seconds
    if e.out is None:
        t.error = f"listing nixosConfigurations failed: {e.error}"
        say(f"{ref}: {indent(t.error)}")
        return
    t.hosts = json.loads(e.out)
    if deploy:
        d = nix_eval(t.work, False, "deploy",
                     'd: builtins.toJSON { nodes = builtins.attrNames d.nodes; settings = removeAttrs d [ "nodes" ]; }')
        t.seconds += d.seconds
        if d.out is None:
            t.error = f"listing deploy failed: {d.error}"
            say(f"{ref}: {indent(t.error)}")
            return
        listing = json.loads(d.out)
        t.nodes = listing["nodes"]
        t.deploy["deploy-settings"] = json.dumps(listing["settings"], sort_keys=True)
    say(f"{ref}: {len(t.hosts)} host(s) listed in {e.seconds:.0f} s (after {e.wait:.0f} s waiting for the locks)")


NODE = "n: builtins.toJSON (n // { profiles = builtins.mapAttrs (_: p: p // { path = p.path.drvPath; }) n.profiles; })"


def evaluate(t: Tree, ref: str, heavy: bool, skip: set[str]) -> None:
    recorded = eval_record.toplevels(t.work)
    for host in t.hosts:
        if host in skip:
            continue
        if host in recorded:
            t.drvs[host] = recorded[host]
            say(f"{ref}: {host} cached (eval record of tree {t.tree[:12]}; NIXOS_EVAL_RECORD=0 evaluates it)")
            continue
        e = nix_eval(t.work, heavy, f"nixosConfigurations.{nix_string(host)}.config.system.build.toplevel.drvPath")
        t.seconds += e.seconds
        if e.out is None or not eval_record.DRV.fullmatch(e.out):
            t.failed[host] = e.error if e.out is None else f"not a drvPath: {e.out!r}"
            say(f"{ref}: {host} FAILED in {e.seconds:.0f} s: {indent(t.failed[host])}")
            continue
        t.drvs[host] = e.out
        eval_record.put(t.work, t.tree, tops={host: e.out})
        say(f"{ref}: {host} evaluated in {e.seconds:.0f} s (after {e.wait:.0f} s waiting for the locks)")
    for node in t.nodes:
        if node in skip:
            continue
        e = nix_eval(t.work, heavy, f"deploy.nodes.{nix_string(node)}", NODE)
        t.seconds += e.seconds
        if e.out is None:
            t.deploy_failed[f"node {node}"] = e.error
            say(f"{ref}: node {node} FAILED in {e.seconds:.0f} s: {indent(e.error)}")
            continue
        t.deploy[f"node {node}"] = json.dumps(json.loads(e.out), sort_keys=True)
        say(f"{ref}: node {node} took {e.seconds:.0f} s (after {e.wait:.0f} s waiting for the locks)")


def indent(text: str) -> str:
    return text.replace("\n", "\n    ")


def report(entries: list[str], what: str) -> None:
    """entries under a heading on stdout and stderr, one per line."""
    if entries:
        text = "\n".join(map(indent, entries))
        for out in (sys.stdout, sys.stderr):
            print(f"drv-parity: {what}:\n{text}", file=out, flush=True)


def skipped(skip: set[str]) -> str:
    return f"; skipped by --skip: {' '.join(sorted(skip))}" if skip else ""


def unlisted(side: Side) -> int:
    """A ref whose hosts do not list: said on stdout and stderr, and a failed verdict."""
    report([f"{side.ref} {side.commit[:12]}: {side.tree.error}"], "hosts that do not list")
    return 1


def shown(name: str, value: str | None) -> str:
    """A node by its system profile's drvPath, as the table's column; the comparison reads its whole JSON."""
    if value is None:
        return "-"
    if name.startswith("node "):
        return json.loads(value).get("profiles", {}).get("system", {}).get("path", value)
    return value


def verdicts(names: list[str], b: tuple[dict[str, str], dict[str, str]], h: tuple[dict[str, str], dict[str, str]],
             rows: list[tuple[str, str, str, str]]) -> tuple[list[str], list[str], int]:
    """Each name's row appended to rows, from each side's (values, failures): the names that differ, the failures
    with their side, and how many names failed."""
    differ: list[str] = []
    failed: list[str] = []
    nfailed = 0
    for name in names:
        was, now = b[0].get(name), h[0].get(name)
        errors = {side: f[name] for side, (_, f) in (("base", b), ("head", h)) if name in f}
        if errors:
            if len(errors) == 2 and errors["base"] == errors["head"]:
                errors = {"base and head": errors["base"]}
            failed += [f"{name} ({side}): {e}" for side, e in errors.items()]
            nfailed += 1
            verdict = "failed"
        elif was == now:
            verdict = "same"
        else:
            differ.append(name)
            verdict = "added" if was is None else "removed" if now is None else "differs"
        rows.append((name, shown(name, was), shown(name, now), verdict))
    return differ, failed, nfailed


def compare(base: Side, head: Side, skip: set[str]) -> int:
    if head.tree.error:
        return unlisted(head)
    b, h = base.tree, head.tree
    hosts = sorted(set(b.drvs) | set(h.drvs) | set(b.failed) | set(h.failed))
    entries = sorted(set(b.deploy) | set(h.deploy) | set(b.deploy_failed) | set(h.deploy_failed))
    rows = [("host", f"base {base.ref} {base.commit[:12]}", f"head {head.ref} {head.commit[:12]}", "")]
    differ, failed, nfailed = verdicts(hosts, (b.drvs, b.failed), (h.drvs, h.failed), rows)
    moved, broke, nbroke = verdicts(entries, (b.deploy, b.deploy_failed), (h.deploy, h.deploy_failed), rows)
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip())
    print(f"drv-parity: {len(hosts)} host(s): {len(hosts) - len(differ) - nfailed} same, {len(differ)} differ, "
          f"{nfailed} failed{skipped(skip)}")
    print(f"drv-parity: {len(entries)} deploy entries: {len(entries) - len(moved) - nbroke} same, {len(moved)} "
          f"differ, {nbroke} failed")
    report(differ, "hosts that differ")
    report(failed, "hosts that did not evaluate")
    report(moved, "deploy entries that differ")
    report(broke, "deploy entries that did not evaluate")
    return 1 if differ or failed or moved or broke else 0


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
        untracked = git(repo, "ls-files", "-z", "--others", "--exclude-standard", "--", "*.nix").split("\0")
        untracked = [f for f in untracked if f]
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


def merge_base(head: str) -> str:
    """The merge base of origin/main and head, the commit a branch was cut from or main as last merged into it."""
    try:
        return git(pathlib.Path.cwd(), "merge-base", "origin/main", head)
    except subprocess.CalledProcessError:
        raise Refused(f"no merge base of origin/main and {head!r}: name BASE") from None


def resolve(repo: pathlib.Path, refs: list[str]) -> list[tuple[str, str]]:
    commits = []
    for ref in refs:
        try:
            commits.append((ref, git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")))
        except subprocess.CalledProcessError:
            raise Refused(f"{ref!r} is not a commit") from None
    return commits


def checkouts(repo: pathlib.Path, commits: list[tuple[str, str]], stack: contextlib.ExitStack) -> list[Side]:
    trees: dict[str, Side] = {}
    sides = []
    for ref, commit in commits:
        tree = git(repo, "rev-parse", f"{commit}^{{tree}}")
        if tree in trees:
            say(f"{ref} ({commit[:12]}) has the tree of {trees[tree].ref}, {tree[:12]}: evaluated once")
        else:
            trees[tree] = Side(ref, commit, Tree(tree, worktree(repo, commit, stack)))
        sides.append(Side(ref, commit, trees[tree].tree))
    return sides


def firsts(sides: list[Side]) -> list[Side]:
    seen: dict[str, Side] = {}
    for side in sides:
        seen.setdefault(side.tree.tree, side)
    return list(seen.values())


def listed(sides: list[Side], skip: set[str], deploy: bool) -> bool:
    """Every tree listed: False when the head's hosts do not list; Refused when the base's do not, or --skip
    names no host."""
    for side in firsts(sides):
        list_hosts(side.tree, side.ref, deploy)
    base = sides[0]
    if len(sides) == 2 and base.tree.error and base.tree is not sides[1].tree:
        raise Refused(f"{base.ref} is no base to compare with: {base.tree.error}")
    if any(side.tree.error for side in sides):
        return False
    unknown = skip - {h for side in sides for h in side.tree.hosts}
    if unknown:
        raise Refused(f"--skip names no host of {' or '.join(s.ref for s in sides)}: {' '.join(sorted(unknown))}")
    return True


def prepare(refs: list[str], stack: contextlib.ExitStack) -> list[Side]:
    """Each ref's side in its worktree, the checkout warned about first."""
    repo = pathlib.Path(git(pathlib.Path.cwd(), "rev-parse", "--show-toplevel"))
    if not (LOCK.exists() and LIGHT.exists()):
        raise Refused(f"refused: it evaluates only under {LOCK} and {LIGHT}, and this host lacks one")
    commits = resolve(repo, refs)
    warn_checkout(repo, commits)
    return checkouts(repo, commits, stack)


def run(sides: list[Side], skip: set[str], deploy: bool) -> None:
    """Every tree's hosts evaluated once listed; a head whose hosts do not list keeps its error, for the verdict."""
    heavy = not heavy_held()
    if not heavy:
        say(f"{LOCK} is held by this process or an ancestor already: only the light lock is taken")
    if listed(sides, skip, deploy):
        for side in firsts(sides):
            evaluate(side.tree, side.ref, heavy, skip)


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
    c.add_argument("base", nargs="?")
    c.add_argument("head", nargs="?", default="HEAD")
    s = sub.add_parser("show")
    s.add_argument("ref", nargs="?", default="HEAD")
    for p in (c, s):
        p.add_argument("--skip", action="append", default=[], metavar="HOST")
    a = ap.parse_args(argv)
    skip = set(a.skip)
    start = time.monotonic()
    sides: list[Side] = []
    try:
        refs = [a.base or merge_base(a.head), a.head] if a.cmd == "compare" else [a.ref]
        with signals_exit(), contextlib.ExitStack() as stack:
            sides = prepare(refs, stack)
            run(sides, skip, a.cmd == "compare")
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
        evals = ", ".join(f"{x.ref} {x.tree.seconds:.0f} s" for x in firsts(sides))
        print(f"drv-parity: {time.monotonic() - start:.0f} s in total" + (f" (evaluations: {evals})" if evals else ""),
              file=sys.stdout if a.cmd == "compare" else sys.stderr, flush=True)


if __name__ == "__main__":
    sys.exit(main())
