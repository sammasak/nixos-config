#!/usr/bin/env python3
"""Put a worker slot's session in its task checkout (nixos-config#1688, #1761).

Usage: worker-start OWNER/REPO N

Makes ~/work/<REPO>-<N>/repo a checkout of https://github.com/OWNER/REPO on branch pool/<REPO>-<N>: clones it if
missing, fetches origin, switches to the local branch, else tracks origin's, else creates it from origin/main. Then
trusts exactly that root for Claude Code in ~/.claude.json and prints it, the only output on stdout. Anything else
changes no trust, prints nothing on stdout and exits non-zero. WORKER_START_BASE_URL replaces https://github.com.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ISSUE = re.compile(r"[1-9][0-9]{0,9}")


class Refused(Exception):
    pass


def git(*args: str, cwd: pathlib.Path | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git", *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=sys.stderr, text=True, check=False, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"git {args[0]}: {e}") from e


def must(*args: str, cwd: pathlib.Path | None = None) -> str:
    r = git(*args, cwd=cwd)
    if r.returncode != 0:
        raise Refused(f"git {' '.join(args)} failed ({r.returncode})")
    return r.stdout.strip()


def checkout(url: str, root: pathlib.Path, branch: str) -> None:
    if not root.exists() and not root.is_symlink():
        root.parent.mkdir(parents=True, exist_ok=True)
        must("clone", "--quiet", url, str(root))
    top = git("rev-parse", "--show-toplevel", cwd=root)
    if top.returncode != 0 or top.stdout.strip() != str(root):
        raise Refused(f"{root} is not a git checkout at its own path")
    origin = must("remote", "get-url", "origin", cwd=root)
    if origin != url:
        raise Refused(f"{root} has origin {origin}, not {url}")
    must("fetch", "--quiet", "origin", cwd=root)
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=root).returncode == 0:
        must("switch", "--quiet", branch, cwd=root)
    elif git("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}", cwd=root).returncode == 0:
        must("switch", "--quiet", "--track", f"origin/{branch}", cwd=root)
    else:
        must("switch", "--quiet", "--no-track", "-c", branch, "origin/main", cwd=root)


def trust(home: pathlib.Path, root: pathlib.Path) -> None:
    state = home / ".claude.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    except (OSError, ValueError) as e:
        raise Refused(f"{state} unreadable: {e}") from e
    projects = data.get("projects", {}) if isinstance(data, dict) else None
    if not isinstance(projects, dict) or not isinstance(projects.get(str(root), {}), dict):
        raise Refused(f"{state} is not Claude Code's state object")
    projects.setdefault(str(root), {})["hasTrustDialogAccepted"] = True
    data["projects"] = projects
    fd, tmp = tempfile.mkstemp(dir=home, prefix=".claude.json.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, state)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    owner, _, repo = argv[1].partition("/") if len(argv) == 3 else ("", "", "")
    if not (NAME.fullmatch(owner) and NAME.fullmatch(repo) and ISSUE.fullmatch(argv[2])):
        print("usage: worker-start OWNER/REPO N", file=sys.stderr)
        return 2
    branch = f"pool/{repo}-{argv[2]}"
    if subprocess.run(["git", "check-ref-format", f"refs/heads/{branch}"], check=False).returncode != 0:
        print(f"worker-start: {branch} is not a git branch name", file=sys.stderr)
        return 2
    home = pathlib.Path.home()
    root = home / "work" / f"{repo}-{argv[2]}" / "repo"
    base = os.environ.get("WORKER_START_BASE_URL", "https://github.com")
    try:
        checkout(f"{base}/{owner}/{repo}", root, branch)
        trust(home, root)
    except Refused as e:
        print(f"worker-start: {e}; nothing trusted", file=sys.stderr)
        return 1
    print(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
