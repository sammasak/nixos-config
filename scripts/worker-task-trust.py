"""Trust a restored task's repository for Claude Code before a session resumes in it (nixos-config#1688 R2).

Claude Code asks for folder trust in a git checkout unless that checkout's root is trusted itself; a trusted parent
such as ~/work does not cover it. Run in the guest after the restore and before `claude --resume`: it reads
~/work/<id>/task.json, requires its id to be <id> and ~/work/<id>/repo to be the root of a git worktree, no symlink,
marks that exact root trusted in ~/.claude.json and prints it. Anything else changes nothing and exits 1.

Usage: worker-task-trust ID   (the resume recipe in docs/nspawn-workers.md launches only when it succeeds)
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

TASK_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,199}")


def fail(message: str) -> int:
    print(f"worker-task-trust: {message}; nothing trusted", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not TASK_ID.fullmatch(argv[1]):
        print("usage: worker-task-trust ID", file=sys.stderr)
        return 2
    task_id = argv[1]
    home = pathlib.Path.home()
    task_dir = home / "work" / task_id
    try:
        task = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return fail(f"{task_dir}/task.json unreadable: {e}")
    if not isinstance(task, dict) or task.get("id") != task_id:
        return fail(f"{task_dir}/task.json is not task {task_id}")
    root = task_dir / "repo"
    try:
        top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return fail(f"git rev-parse in {root}: {e}")
    if root.resolve() != root or top.returncode != 0 or top.stdout.strip() != str(root):
        return fail(f"{root} is not a git checkout at its own path")
    state = home / ".claude.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    except (OSError, ValueError) as e:
        return fail(f"{state} unreadable: {e}")
    projects = data.get("projects", {}) if isinstance(data, dict) else None
    if not isinstance(projects, dict) or not isinstance(projects.get(str(root), {}), dict):
        return fail(f"{state} is not Claude Code's state object")
    projects.setdefault(str(root), {})["hasTrustDialogAccepted"] = True
    data["projects"] = projects
    fd, tmp = tempfile.mkstemp(dir=home, prefix=".claude.json.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, state)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)
    print(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
