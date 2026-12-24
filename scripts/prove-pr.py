#!/usr/bin/env python3
"""The PR-plus-main proof for a merge comment (nixos-config#1863): a fresh clone of sammasak/REPO, each PR in order
merged onto origin/main by `git merge-tree --write-tree` and `git commit-tree`, the checks run once on the final tree,
each under the heavy-work lock, and for nixos-config nixos:push-eval first and the glue ratchet. It prints main,
then per PR its head, synthetic merge and tree, then each check with its rc. herman builds in a persistent per-host
CARGO_TARGET_DIR, so the next proof is warm. It never pushes or merges and deletes only its own clone, by its literal
path.

Usage: prove-pr.py [--check CMD]... [--remote URL] [--workdir DIR] [--lock FILE] REPO N...
Exit 0 all green, 1 a check failed, 2 bad usage or its caller holds the lock, 8 a PR conflicts (named), 9 the clone
or a fetch failed.
"""

import argparse
import fcntl
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERMAN = ["devenv shell -- cargo test -p herman-app -p herman-ui --lib", "devenv tasks run herman:web-dist",
          "devenv tasks run herman:bundle-freshness"]
PUSH_EVAL = "devenv tasks run nixos:push-eval"
SUMMARY = {"herman": re.compile(r"^test result|wasm\.gz|gz ")}
IDENT = ["-c", "user.name=proof", "-c", "user.email=proof@localhost"]


def git(clone: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(clone), *IDENT, *args], capture_output=True, text=True)


def stack(clone: Path, prs: list[int]) -> int:
    fetch = git(clone, "fetch", "-q", "origin", *(f"refs/pull/{n}/head:refs/prove/{n}" for n in prs))
    if fetch.returncode:
        print(f"fetch failed: {fetch.stderr.strip()}", file=sys.stderr)
        return 9
    running = git(clone, "rev-parse", "origin/main").stdout.strip()
    print(f"main={running}")
    for n in prs:
        head = git(clone, "rev-parse", f"refs/prove/{n}").stdout.strip()
        tree = git(clone, "merge-tree", "--write-tree", running, head)
        if tree.returncode:
            print(f"conflict: #{n} head={head} does not merge onto the stack before it")
            print(tree.stdout.strip())
            return 8
        t = tree.stdout.split()[0]
        running = git(clone, "commit-tree", t, "-p", running, "-p", head, "-m", f"proof #{n}").stdout.strip()
        print(f"#{n} head={head} merge={running} tree={t}")
    return git(clone, "checkout", "-q", running).returncode and 9


def checks(clone: Path, repo: str, cmds: list[str], lock: str) -> int:
    env = dict(os.environ)
    if repo == "herman":
        env |= {"CARGO_PROFILE_DEV_DEBUG": "0",
                "CARGO_TARGET_DIR": str(Path.home() / ".cache" / "prove-pr" / "herman-target")}
    failed = 0
    for cmd in cmds:
        p = subprocess.run(["flock", "-o", lock, "bash", "-c", cmd], cwd=clone, env=env, capture_output=True,
                           text=True)
        lines = (p.stdout + p.stderr).splitlines()
        print(f"[{cmd}] rc={p.returncode}")
        if repo in SUMMARY:
            print("\n".join([ln for ln in lines if SUMMARY[repo].search(ln)][-3:]))
        if p.returncode:
            failed = 1
            print("\n".join(lines[-8:]))
    if repo == "nixos-config":
        p = subprocess.run(["python3", "scripts/lint_ratchet.py", "glue"], cwd=clone, capture_output=True, text=True)
        print(((p.stdout + p.stderr).strip().splitlines() or [""])[-1])
        print(f"ratchet rc={p.returncode}")
        failed |= p.returncode != 0
    return failed


def held_by_ancestor(lock: str) -> int | None:
    fd = os.open(lock, os.O_RDONLY | os.O_CREAT, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return None
    except BlockingIOError:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    ident = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    holders = {int(c[4]) for c in (ln.split() for ln in Path("/proc/locks").read_text().splitlines())
               if len(c) > 5 and c[1] == "FLOCK" and c[5] == ident}
    pid = os.getpid()
    while pid > 1:
        if pid in holders:
            return pid
        pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--check", action="append", default=[],
                    help="a check command; herman defaults to its three; nixos-config runs push-eval first")
    ap.add_argument("--remote", help="default git@github.com:sammasak/REPO.git")
    ap.add_argument("--workdir", default=str(Path.home() / "scratch"))
    ap.add_argument("--lock", default="/run/work-locks/heavy-work.lock")
    ap.add_argument("repo")
    ap.add_argument("prs", nargs="+", type=int)
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", a.repo):
        print(f"prove-pr: {a.repo!r} is not a repository name", file=sys.stderr)
        return 2
    cmds = [PUSH_EVAL, *a.check] if a.repo == "nixos-config" else a.check or (HERMAN if a.repo == "herman" else [])
    if not cmds:
        print(f"prove-pr: no --check for {a.repo}", file=sys.stderr)
        return 2
    if (holder := held_by_ancestor(a.lock)) is not None:
        print(f"prove-pr: {a.lock} is held by its own caller, pid {holder}; run it without the outer flock, it locks "
              "per check", file=sys.stderr)
        return 2
    workdir = Path(a.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    clone = workdir / f"prove-{a.repo}-{'-'.join(map(str, a.prs))}"
    shutil.rmtree(clone, ignore_errors=True)
    try:
        cloned = subprocess.run(["git", "clone", "-q", a.remote or f"git@github.com:sammasak/{a.repo}.git",
                                 str(clone)], capture_output=True, text=True)
        if cloned.returncode:
            print(f"clone failed: {cloned.stderr.strip()}", file=sys.stderr)
            return 9
        return stack(clone, a.prs) or checks(clone, a.repo, cmds, a.lock)
    finally:
        shutil.rmtree(clone, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
