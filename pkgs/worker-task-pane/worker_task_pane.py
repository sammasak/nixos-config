#!/usr/bin/env python3
"""Show each worker slot's task on its Herdr pane (#1688, one task per slot).

worker-task-pane collect STATE_DIR OUT_DIR SLOT...
    as root: read STATE_DIR/SLOT/home/work/ID/task.json and HANDOFF.md of every task not done, without following
    a link the guest planted, and write OUT_DIR/SLOT.json. A dir whose files are odd is listed as unknown.
worker-task-pane report OUT_DIR [--herdr BIN] [--ttl-ms N] SLOT...
    as the Herdr owner: put each slot's task (issue, branch, session, HANDOFF head) on the agent pane of the
    workspace labelled SLOT with `herdr pane report-metadata --source worker-task`. Two live tasks in one slot
    show as a conflict. A slot without a task, a workspace or an agent pane is skipped and logged.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import time
from typing import Any

FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
DIR_FLAGS = FLAGS | os.O_DIRECTORY
LIMIT = 65536
TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
HEAD = re.compile(r"^Issue: \S+ +Branch: \S+ +Head: ([0-9a-f]{7,40}) +Pushed: (?:yes|no)\s*$")
LIVE = {"working", "paused", "moving"}


def log(message: str) -> None:
    print(f"worker-task-pane: {message}", file=sys.stderr)


def read_file(dir_fd: int, name: str) -> str | None:
    try:
        fd = os.open(name, FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{name} is not a regular file")
        return os.read(fd, LIMIT).decode()
    finally:
        os.close(fd)


def head_of(text: str | None) -> str:
    if text is None:
        return "none"
    for line in text.splitlines()[:5]:
        m = HEAD.match(line)
        if m:
            return m.group(1)[:7]
    return "unknown"


def task_of(work_fd: int, tid: str) -> dict[str, Any] | None:
    fd = os.open(tid, DIR_FLAGS, dir_fd=work_fd)
    try:
        text = read_file(fd, "task.json")
        if text is None:
            return None
        task = json.loads(text)
        session = task.get("session")
        if (
            not isinstance(task.get("issue"), int)
            or task.get("branch") != f"pool/{tid}"
            or task.get("state") not in LIVE | {"done"}
            or not (session is None or isinstance(session, str))
        ):
            raise ValueError("task.json is not a task")
        if task["state"] == "done":
            return None
        return {"id": tid, "issue": task["issue"], "branch": task["branch"], "session": session,
                "head": head_of(read_file(fd, "HANDOFF.md"))}
    finally:
        os.close(fd)


def collect_slot(state_dir: str, slot: str) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = []
    unknown: list[str] = []
    home = os.open(os.path.join(state_dir, slot, "home"), DIR_FLAGS)
    try:
        try:
            work = os.open("work", DIR_FLAGS, dir_fd=home)
        except FileNotFoundError:
            return {"slot": slot, "tasks": tasks, "unknown": unknown}
        except OSError:
            return {"slot": slot, "tasks": tasks, "unknown": ["work"]}
        try:
            for tid in sorted(os.listdir(work)):
                try:
                    mode = os.stat(tid, dir_fd=work, follow_symlinks=False).st_mode
                    if not stat.S_ISLNK(mode) and not (stat.S_ISDIR(mode) and TASK_ID.fullmatch(tid)):
                        continue
                    task = task_of(work, tid)
                except (OSError, ValueError, AttributeError):
                    unknown.append(tid)
                    continue
                if task is not None:
                    tasks.append(task)
        finally:
            os.close(work)
    finally:
        os.close(home)
    return {"slot": slot, "tasks": tasks, "unknown": unknown}


def collect(state_dir: str, out_dir: str, slots: list[str]) -> int:
    for slot in slots:
        try:
            summary = collect_slot(state_dir, slot)
        except OSError as e:
            log(f"{slot}: {e}")
            summary = {"slot": slot, "tasks": [], "unknown": ["home"]}
        tmp = os.path.join(out_dir, f".{slot}.json")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(summary, f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, os.path.join(out_dir, f"{slot}.json"))
    return 0


class Herdr:
    def __init__(self, binary: str) -> None:
        self.binary = binary

    def run(self, *args: str) -> str | None:
        try:
            done = subprocess.run([self.binary, *args], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"herdr {args[0]} {args[1]}: {e}")
            return None
        if done.returncode != 0:
            log(f"herdr {args[0]} {args[1]} exited {done.returncode}: {done.stderr.strip()[:200]}")
            return None
        return done.stdout

    def items(self, key: str, *args: str) -> list[dict[str, Any]] | None:
        try:
            items = json.loads(self.run(*args) or "")["result"][key]
        except (ValueError, KeyError, TypeError):
            return None
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else None


def session_of(pane: dict[str, Any]) -> str | None:
    value = (pane.get("agent_session") or {}).get("value")
    return value if isinstance(value, str) and value else None


def pick(panes: list[dict[str, Any]], session: str | None) -> dict[str, Any]:
    return next((p for p in panes if session and session_of(p) == session), panes[-1])


def metadata(summary: dict[str, Any], pane: dict[str, Any]) -> tuple[str, dict[str, str]]:
    tasks, unknown = summary["tasks"], summary["unknown"]
    if len(tasks) + len(unknown) > 1:
        ids = [t["id"] for t in tasks] + unknown
        return f"conflict {' '.join(ids)}", {"issue": "conflict", "branch": ",".join(ids)[:32],
                                             "session": "?", "handoff": "?"}
    if unknown:
        return f"{unknown[0]} unknown", {"issue": "unknown", "branch": "unknown", "session": "?", "handoff": "?"}
    task = tasks[0]
    want, have = task["session"], session_of(pane)
    session = (want or have or "none")[:8]
    if want and have != want:
        session = f"{(have or 'none')[:8]}≠task"
    return f"{task['id']} #{task['issue']}", {"issue": f"#{task['issue']}", "branch": task["branch"],
                                              "session": session, "handoff": task["head"]}


def report_slot(herdr: Herdr, workspaces: list[dict[str, Any]], summary: dict[str, Any], seq: int, ttl: int) -> None:
    slot = summary["slot"]
    if not summary["tasks"] and not summary["unknown"]:
        log(f"{slot}: no live task, skipped")
        return
    panes: list[dict[str, Any]] = []
    for ws in workspaces:
        if ws.get("label") == slot:
            listed = herdr.items("panes", "pane", "list", "--workspace", str(ws.get("workspace_id")))
            if listed is None:
                log(f"{slot}: panes of workspace {ws.get('workspace_id')} unreadable")
            panes += [p for p in listed or [] if p.get("agent") and p.get("pane_id")]
    if not panes:
        log(f"{slot}: no workspace labelled {slot} with an agent pane, skipped")
        return
    session = summary["tasks"][0]["session"] if len(summary["tasks"]) == 1 else None
    pane = pick(panes, session)
    title, tokens = metadata(summary, pane)
    args = ["pane", "report-metadata", str(pane["pane_id"]), "--source", "worker-task", "--title", title]
    for name, value in tokens.items():
        args += ["--token", f"{name}={value}"]
    if herdr.run(*args, "--seq", str(seq), "--ttl-ms", str(ttl)) is None:
        log(f"{slot}: report to {pane['pane_id']} failed")


def report(out_dir: str, herdr: Herdr, slots: list[str], ttl: int) -> int:
    seq = int(time.time())
    workspaces = herdr.items("workspaces", "workspace", "list")
    if workspaces is None:
        log("herdr workspace list unreadable, nothing reported")
        return 0
    for slot in slots:
        try:
            with open(os.path.join(out_dir, f"{slot}.json"), encoding="utf-8") as f:
                summary = json.load(f)
        except (OSError, ValueError) as e:
            log(f"{slot}: no summary: {e}")
            continue
        report_slot(herdr, workspaces, summary, seq, ttl)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="worker-task-pane")
    sub = parser.add_subparsers(dest="step", required=True)
    c = sub.add_parser("collect")
    c.add_argument("state_dir")
    c.add_argument("out_dir")
    c.add_argument("slots", nargs="+")
    r = sub.add_parser("report")
    r.add_argument("out_dir")
    r.add_argument("slots", nargs="+")
    r.add_argument("--herdr", default="herdr")
    r.add_argument("--ttl-ms", type=int, default=180000)
    args = parser.parse_args()
    if args.step == "collect":
        return collect(args.state_dir, args.out_dir, args.slots)
    return report(args.out_dir, Herdr(args.herdr), args.slots, args.ttl_ms)


if __name__ == "__main__":
    sys.exit(main())
