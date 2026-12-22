#!/usr/bin/env python3
"""Show each worker slot's task on its Herdr pane and workspace (#1688, one task per slot).

worker-task-pane collect STATE_DIR OUT_DIR GUEST_HOME SLOT...
    as root: read STATE_DIR/SLOT/home/work/ID/task.json and HANDOFF.md of every task not done, and the session
    the guest's harness last wrote for it (Claude's or Pi's transcript under GUEST_HOME's slug), without following
    a link the guest planted, and write OUT_DIR/SLOT.json. A link or a name that is no task id under work/ is skipped;
    a task dir whose files break the task contract is listed as unknown. Exits 1 when a summary was not written.
worker-task-pane report OUT_DIR USER [--herdr BIN] [--ttl-ms N] [--socket PATH] SLOT...
    as the Herdr owner: find the pane whose foreground process is `machinectl shell USER@SLOT`, and put the slot's
    task (issue, branch, observed session, HANDOFF head) on it and on its workspace with `report-metadata --source
    worker-task`; a workspace holding two slot panes keeps its tokens. Two live tasks in a slot, or two panes for one
    slot, show as a conflict. No server listening on --socket is nothing to show: exit 0. Exits 1 when Herdr's pane
    list is unreadable, or when every slot it tried to report failed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
from typing import Any

FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
DIR_FLAGS = FLAGS | os.O_DIRECTORY
LIMIT = 65536
TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
HEAD = re.compile(r"^Issue: \S+ +Branch: (\S+) +Head: ([0-9a-f]{7,40}) +Pushed: (?:yes|no)\s*$")
UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TRANSCRIPTS = {
    "claude": (".claude/projects/{slug}", re.compile(f"({UUID})\\.jsonl")),
    "pi": (".pi/agent/sessions/-{slug}--", re.compile(f"[^_]*_({UUID})\\.jsonl")),
}
LIVE = {"working", "paused", "moving"}
REASONS = {"usage_limit", "power_window", "deploy", "operator"}
HARNESSES = {"claude", "codex", "pi"}
ODD = (OSError, ValueError, RecursionError)


def log(message: str) -> None:
    print(f"worker-task-pane: {message}", file=sys.stderr)


def open_dir(dir_fd: int, path: str) -> int:
    fd = os.dup(dir_fd)
    for part in path.split("/"):
        try:
            nxt = os.open(part, DIR_FLAGS, dir_fd=fd)
        finally:
            os.close(fd)
        fd = nxt
    return fd


def read_file(dir_fd: int, name: str) -> str | None:
    try:
        fd = os.open(name, FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{name} is not a regular file")
        return os.read(fd, LIMIT).decode(errors="replace")
    finally:
        os.close(fd)


def head_of(text: str | None, tid: str) -> str:
    if text is None:
        return "none"
    for line in text.splitlines()[:5]:
        m = HEAD.match(line)
        if m:
            if m.group(1) != f"pool/{tid}":
                raise ValueError("HANDOFF.md names another branch")
            return m.group(2)[:7]
    return "unknown"


def observed(home: int, guest_home: str, tid: str, harness: str) -> str | None:
    if harness not in TRANSCRIPTS:
        return None
    path, name = TRANSCRIPTS[harness]
    slug = f"{guest_home}/work/{tid}/repo".replace("/", "-")
    try:
        fd = open_dir(home, path.format(slug=slug))
    except OSError:
        return None
    try:
        newest: tuple[float, str] | None = None
        for entry in os.listdir(fd):
            m = name.fullmatch(entry)
            if not m:
                continue
            try:
                st = os.stat(entry, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(st.st_mode) and (newest is None or (st.st_mtime, m.group(1)) > newest):
                newest = (st.st_mtime, m.group(1))
        return newest[1] if newest else None
    finally:
        os.close(fd)


def is_task(task: object, tid: str) -> bool:
    if not isinstance(task, dict) or "session" not in task:
        return False
    state, reason, harness, session = (task.get(k) for k in ("state", "paused_reason", "harness", "session"))
    return all((
        type(task.get("schema")) is int and task["schema"] == 1,
        task.get("id") == tid,
        type(task.get("issue")) is int and task["issue"] >= 1,
        task.get("branch") == f"pool/{tid}",
        isinstance(state, str) and state in LIVE | {"done"},
        (isinstance(reason, str) and reason in REASONS) if state == "paused" else reason is None,
        isinstance(harness, str) and harness in HARNESSES,
        session is None or isinstance(session, str),
        harness != "claude" or (isinstance(session, str) and re.fullmatch(UUID, session) is not None),
    ))


def task_of(home: int, work: int, guest_home: str, tid: str) -> dict[str, Any] | None:
    fd = os.open(tid, DIR_FLAGS, dir_fd=work)
    try:
        text = read_file(fd, "task.json")
        if text is None:
            return None
        task = json.loads(text)
        if not is_task(task, tid):
            raise ValueError("task.json is not a task")
        if task["state"] == "done":
            return None
        harness = task["harness"]
        return {"id": tid, "issue": task["issue"], "branch": task["branch"], "session": task["session"],
                "harness": harness, "observed": observed(home, guest_home, tid, harness),
                "head": head_of(read_file(fd, "HANDOFF.md"), tid)}
    finally:
        os.close(fd)


def collect_slot(state_dir: str, guest_home: str, slot: str) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = []
    unknown: list[str] = []
    try:
        home = os.open(os.path.join(state_dir, slot, "home"), DIR_FLAGS)
    except FileNotFoundError:
        return {"slot": slot, "tasks": tasks, "unknown": unknown}
    try:
        try:
            work = os.open("work", DIR_FLAGS, dir_fd=home)
        except FileNotFoundError:
            return {"slot": slot, "tasks": tasks, "unknown": unknown}
        try:
            for tid in sorted(os.listdir(work)):
                if not TASK_ID.fullmatch(tid):
                    continue
                try:
                    if not stat.S_ISDIR(os.stat(tid, dir_fd=work, follow_symlinks=False).st_mode):
                        continue
                    task = task_of(home, work, guest_home, tid)
                except ODD as e:
                    log(f"{slot}: {tid} unknown: {e!r}")
                    unknown.append(tid)
                    continue
                if task is not None:
                    tasks.append(task)
        finally:
            os.close(work)
    finally:
        os.close(home)
    return {"slot": slot, "tasks": tasks, "unknown": unknown}


def collect(state_dir: str, out_dir: str, guest_home: str, slots: list[str]) -> int:
    failed = 0
    for slot in slots:
        try:
            summary = collect_slot(state_dir, guest_home, slot)
        except ODD as e:
            log(f"{slot}: home unreadable: {e!r}")
            summary = {"slot": slot, "tasks": [], "unknown": ["home"]}
        tmp, final = os.path.join(out_dir, f".{slot}.json"), os.path.join(out_dir, f"{slot}.json")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o640)
            os.fchmod(fd, 0o640)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(summary, f)
            os.replace(tmp, final)
        except OSError as e:
            log(f"{slot}: summary not written, its pane left to lapse: {e!r}")
            for path in (tmp, final):
                with contextlib.suppress(OSError):
                    os.unlink(path)
            failed += 1
    return 1 if failed == len(slots) else 0


class Herdr:
    def __init__(self, binary: str) -> None:
        self.binary = binary

    def run(self, *args: str) -> str | None:
        try:
            done = subprocess.run([self.binary, *args], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            log(f"herdr {' '.join(args[:3])}: {e}")
            return None
        if done.returncode != 0:
            log(f"herdr {' '.join(args[:3])} exited {done.returncode}: {done.stderr.strip()[:200]}")
            return None
        return done.stdout

    def result(self, *args: str) -> dict[str, Any] | None:
        try:
            result = json.loads(self.run(*args) or "")["result"]
        except (ValueError, KeyError, TypeError):
            return None
        return result if isinstance(result, dict) else None

    def panes(self) -> list[dict[str, Any]] | None:
        result = self.result("pane", "list")
        panes = result.get("panes") if result else None
        if not isinstance(panes, list):
            return None
        return [p for p in panes if isinstance(p, dict) and isinstance(p.get("pane_id"), str)
                and isinstance(p.get("workspace_id"), str)]

    def foreground(self, pane: str) -> list[dict[str, Any]]:
        result = self.result("pane", "process-info", "--pane", pane)
        info = (result or {}).get("process_info")
        procs = info.get("foreground_processes") if isinstance(info, dict) else None
        if not isinstance(procs, list):
            log(f"process-info of {pane} unreadable")
            return []
        return [p for p in procs if isinstance(p, dict)]


def slot_of(procs: list[dict[str, Any]], user: str) -> str | None:
    for proc in procs:
        argv = proc.get("argv")
        if proc.get("name") == "machinectl" and isinstance(argv, list) and "shell" in argv:
            for arg in argv:
                if isinstance(arg, str) and arg.startswith(f"{user}@"):
                    return arg.removeprefix(f"{user}@")
    return None


def tokens_of(slot: str, summary: dict[str, Any], panes: int) -> tuple[str, dict[str, str]]:
    tasks, unknown = summary["tasks"], summary["unknown"]
    if panes > 1:
        return f"conflict {slot} on {panes} panes", {"issue": "conflict", "branch": f"{panes}-panes",
                                                      "session": "?", "handoff": "?"}
    if len(tasks) + len(unknown) > 1:
        ids = [t["id"] for t in tasks] + unknown
        return f"conflict {' '.join(ids)}", {"issue": "conflict", "branch": ",".join(ids)[:32],
                                             "session": "?", "handoff": "?"}
    if unknown:
        return f"{unknown[0]} unknown", {"issue": "unknown", "branch": "unknown", "session": "?", "handoff": "?"}
    task = tasks[0]
    want, seen = task["session"], task["observed"]
    session = (seen or "none")[:8] + ("≠task" if want and task["harness"] in TRANSCRIPTS and seen != want else "")
    return f"{task['id']} #{task['issue']}", {"issue": f"#{task['issue']}", "branch": task["branch"],
                                              "session": session, "handoff": task["head"]}


def put(herdr: Herdr, pane: dict[str, Any], title: str, tokens: dict[str, str], tail: list[str], space: bool) -> bool:
    on_pane = ["pane", "report-metadata", pane["pane_id"], "--source", "worker-task", "--title", title]
    on_space = ["workspace", "report-metadata", pane["workspace_id"], "--source", "worker-task"]
    for name, value in tokens.items():
        on_pane += ["--token", f"{name}={value}"]
        on_space += ["--token", f"{'task' if name == 'branch' else name}={value}"]
    if herdr.run(*on_pane, *tail) is None:
        return False
    if not space:
        log(f"workspace {pane['workspace_id']} holds more than one slot pane, its tokens left alone")
        return True
    return herdr.run(*on_space, *tail) is not None


def listening(path: str) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        try:
            s.connect(path)
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        except OSError as e:
            log(f"Herdr server at {path} does not accept ({e.strerror or e!r}), asking it anyway")
    return True


def report(out_dir: str, user: str, herdr: Herdr, slots: list[str], ttl: int, sock: str) -> int:
    if not listening(sock):
        return 0
    tail = ["--seq", str(int(time.time())), "--ttl-ms", str(ttl)]
    panes = herdr.panes()
    if panes is None:
        log("herdr pane list unreadable, nothing reported")
        return 1
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for pane in panes:
        slot = slot_of(herdr.foreground(pane["pane_id"]), user)
        if slot is not None:
            by_slot.setdefault(slot, []).append(pane)
    shown: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    for slot in slots:
        try:
            with open(os.path.join(out_dir, f"{slot}.json"), encoding="utf-8") as f:
                summary = json.load(f)
            if not (isinstance(summary, dict) and isinstance(summary.get("tasks"), list)
                    and isinstance(summary.get("unknown"), list)):
                raise ValueError("not a summary")
        except (OSError, ValueError) as e:
            log(f"{slot}: no summary: {e}")
            continue
        targets = by_slot.get(slot, [])
        if not summary["tasks"] and not summary["unknown"]:
            continue
        if not targets:
            log(f"{slot}: no pane runs machinectl shell {user}@{slot}, skipped")
        else:
            shown.append((slot, summary, targets))
    spaces: dict[str, int] = {}
    for _, _, targets in shown:
        for pane in targets:
            spaces[pane["workspace_id"]] = spaces.get(pane["workspace_id"], 0) + 1
    failed = 0
    for slot, summary, targets in shown:
        title, tokens = tokens_of(slot, summary, len(targets))
        done = [put(herdr, p, title, tokens, tail, spaces[p["workspace_id"]] == 1) for p in targets]
        if done.count(False):
            log(f"{slot}: report failed")
            failed += 1
    return 1 if shown and failed == len(shown) else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="worker-task-pane")
    sub = parser.add_subparsers(dest="step", required=True)
    c = sub.add_parser("collect")
    c.add_argument("state_dir")
    c.add_argument("out_dir")
    c.add_argument("guest_home")
    c.add_argument("slots", nargs="+")
    r = sub.add_parser("report")
    r.add_argument("out_dir")
    r.add_argument("user")
    r.add_argument("slots", nargs="+")
    r.add_argument("--herdr", default="herdr")
    r.add_argument("--ttl-ms", type=int, default=180000)
    r.add_argument("--socket", default=os.path.expanduser("~/.config/herdr/herdr.sock"))
    args = parser.parse_args()
    if args.step == "collect":
        return collect(args.state_dir, args.out_dir, args.guest_home, args.slots)
    return report(args.out_dir, args.user, Herdr(args.herdr), args.slots, args.ttl_ms, args.socket)


if __name__ == "__main__":
    sys.exit(main())
