#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ISSUE = re.compile(r"[1-9][0-9]{0,9}")
PROMPTS = pathlib.Path("@prompts@")


class Refused(Exception):
    pass


def git(*args: str, cwd: pathlib.Path | None = None, stderr: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(["git", *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=sys.stderr if stderr is None else stderr, text=True, check=False, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"git {args[0]}: {e}") from e


def must(*args: str, cwd: pathlib.Path | None = None) -> str:
    r = git(*args, cwd=cwd)
    if r.returncode != 0:
        raise Refused(f"git {' '.join(args)} failed ({r.returncode})")
    return r.stdout.strip()


def clone(url: str, root: pathlib.Path) -> None:
    made = not root.parent.exists()
    root.parent.mkdir(parents=True, exist_ok=True)
    for retry in (True, False):
        r = git("clone", "--quiet", url, str(root), stderr=subprocess.PIPE)
        sys.stderr.write(r.stderr)
        if r.returncode == 0:
            return
        if not (retry and re.search(r"returned error: 5[0-9][0-9]", r.stderr)):
            break
        time.sleep(5)
    if made:
        root.parent.rmdir()
    raise Refused(f"git clone --quiet {url} {root} failed ({r.returncode})")


def checkout(url: str, root: pathlib.Path, branch: str) -> None:
    if not root.exists() and not root.is_symlink():
        clone(url, root)
    top = git("rev-parse", "--show-toplevel", cwd=root)
    if top.returncode != 0 or top.stdout.strip() != str(root):
        raise Refused(f"{root} is not a git checkout at its own path")
    origin = must("config", "--get", "remote.origin.url", cwd=root)
    if origin != url:
        raise Refused(f"{root} has origin {origin}, not {url}")
    must("fetch", "--quiet", "origin", cwd=root)
    pushed = git("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}", cwd=root).returncode == 0
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", cwd=root).returncode == 0:
        must("switch", "--quiet", branch, cwd=root)
        if pushed:
            must("merge", "--quiet", "--ff-only", f"refs/remotes/origin/{branch}", cwd=root)
    elif pushed:
        must("switch", "--quiet", "--track", f"origin/{branch}", cwd=root)
    else:
        must("remote", "set-head", "origin", "--auto", cwd=root)
        must("switch", "--quiet", "--no-track", "-c", branch, "origin/HEAD", cwd=root)


def trust(home: pathlib.Path, root: pathlib.Path) -> None:
    state = home / ".claude.json"
    if state.is_symlink():
        raise Refused(f"{state} is a symlink")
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
    review = len(argv) > 1 and argv[1] == "--review"
    if review:
        argv = argv[:1] + argv[2:]
    cmd = argv[4:] if len(argv) > 4 and argv[3] == "--" else None
    owner, _, repo = argv[1].partition("/") if len(argv) == 3 or cmd else ("", "", "")
    if not (NAME.fullmatch(owner) and NAME.fullmatch(repo) and ISSUE.fullmatch(argv[2])) or (review and cmd is None):
        print("usage: worker-start OWNER/REPO N [-- CMD [ARG...]] | worker-start --review OWNER/REPO N -- CMD [ARG...]",
              file=sys.stderr)
        return 2
    branch = f"pool/{repo}-{argv[2]}"
    if subprocess.run(["git", "check-ref-format", f"refs/heads/{branch}"], check=False).returncode != 0:
        print(f"worker-start: {branch} is not a git branch name", file=sys.stderr)
        return 2
    home = pathlib.Path.home()
    task = f"{repo}-{argv[2]}"
    others = sorted(p.name for p in (home / "work").iterdir() if p.name != task) if (home / "work").is_dir() else []
    if others:
        print(f"worker-start: {home / 'work'} already holds {', '.join(others)}; reset the slot before {task}",
              file=sys.stderr)
        return 1
    root = home / "work" / task / "repo"
    try:
        checkout(f"https://github.com/{owner}/{repo}", root, branch)
        trust(home, root)
    except Refused as e:
        print(f"worker-start: {e}; nothing trusted", file=sys.stderr)
        return 1
    if cmd is None:
        print(root)
        return 0
    prompt = (PROMPTS / ("review.md" if review else "work.md")).read_text(encoding="utf-8").rstrip("\n")
    prompt = prompt.replace("<owner>", owner).replace("<repo>", repo).replace("<N>", argv[2])
    os.chdir(root)
    os.execvp(cmd[0], [*cmd, prompt])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
