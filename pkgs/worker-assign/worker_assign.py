#!/usr/bin/env python3
"""Write a task.json into a worker slot, one live task per slot (#1688, assignment 3).

worker-assign SLOT [--wait SECONDS] [--config PATH] < task.json
    checks task.json against the task contract (sammasak/skills factory-loop/task.schema.json: its 14 fields, branch
    pool/<id>, slot SLOT, paused_reason exactly when paused) and writes it to the slot's work/<id>/task.json as the
    slot's own uid. A new assignment whose harness SLOT does not run headless (the config maps each slot to its
    headlessAgents) exits 1 naming the slot's agents and writes nothing. While another task in the slot is not done
    (or its task.json is unreadable), or another assignment holds the slot's lock, it waits up to SECONDS (default
    600), then exits 75 naming the holder and writes nothing. A task that is itself live in the slot
    may always be rewritten (a state change is an update, not a competing assignment), and a write marking a task
    done always goes through, since it adds no live task; a done one coming back is a new assignment. Run as root
    (sudo -n from the coordinator); root only opens the slot's home (refusing one owned by root) and the slot's
    lock; every guest path is then opened
    as the slot's uid, relative to that home (the slot's own directory is root's 0700), never through a symlink,
    and a task.json is read only when it is a regular file of at most 64 KiB: a FIFO, a device or a link the
    guest planted reads as "unreadable", which holds the slot.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import stat
import sys
import time
from pathlib import Path
from typing import Any

FIELDS = {"schema", "id", "repo", "issue", "branch", "base", "pr", "check", "harness", "session", "host", "slot",
          "state", "paused_reason"}
STATES = {"working", "paused", "moving", "done"}
REASONS = {"usage_limit", "power_window", "deploy", "operator"}
NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA = re.compile(r"[0-9a-f]{40}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TEMPFAIL = 75
MAX_TASK = 64 * 1024
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def text(v: Any, pattern: re.Pattern[str] | None = None) -> bool:
    return isinstance(v, str) and v != "" and (pattern is None or pattern.fullmatch(v) is not None)


def invalid(task: Any, slot: str) -> str | None:
    if not isinstance(task, dict) or set(task) != FIELDS:
        return f"needs exactly the fields {sorted(FIELDS)}"
    tid, session = task["id"], task["session"]
    checks = [
        (task["schema"] == 1 and not isinstance(task["schema"], bool), "schema is not 1"),
        (text(tid, NAME), "id is not [a-z0-9][a-z0-9-]*"),
        (task["branch"] == f"pool/{tid}", "branch is not pool/<id>"),
        (task["slot"] == slot, f"slot is not {slot}"),
        (text(task["repo"], REPO), "repo is not <owner>/<name>"),
        (count(task["issue"]), "issue is not a positive integer"),
        (text(task["base"], SHA), "base is not a 40-hex sha"),
        (task["pr"] is None or count(task["pr"]), "pr is not null or a positive integer"),
        (text(task["check"]), "check is empty"),
        (text(task["host"], NAME), "host is not [a-z0-9][a-z0-9-]*"),
        (task["harness"] in {"claude", "codex", "pi"}, "harness is not claude, codex or pi"),
        (session is None or text(session), "session is not null or a non-empty string"),
        (task["harness"] != "claude" or text(session, UUID), "a claude task's session is not a UUID"),
        (task["state"] in STATES, f"state is not one of {sorted(STATES)}"),
        (task["paused_reason"] is None or task["paused_reason"] in REASONS,
         f"paused_reason is not one of {sorted(REASONS)}"),
        ((task["state"] == "paused") == (task["paused_reason"] in REASONS),
         "paused_reason is set exactly when the state is paused"),
        (task["state"] != "done" or count(task["pr"]), "a done task has no pr"),
    ]
    return next((why for ok, why in checks if not ok), None)


def state_of(work: int, name: str) -> str | None:
    try:
        try:
            mode = os.stat(name, dir_fd=work, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(mode):
            return "unreadable"
        if not stat.S_ISDIR(mode):
            return None
        d = os.open(name, DIR, dir_fd=work)
    except OSError:
        return "unreadable"
    try:
        f = os.open("task.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
    except FileNotFoundError:
        return None
    except OSError:
        return "unreadable"
    finally:
        os.close(d)
    try:
        if not stat.S_ISREG(os.fstat(f).st_mode):
            return "unreadable"
        raw = os.read(f, MAX_TASK + 1)
        state = json.loads(raw).get("state") if len(raw) <= MAX_TASK else None
        return state if isinstance(state, str) and state in STATES else "unreadable"
    except (OSError, ValueError, AttributeError, RecursionError):
        return "unreadable"
    finally:
        os.close(f)


def holders(work: int, tid: str) -> list[str]:
    held = []
    for name in sorted(os.listdir(work)):
        state = None if name == tid else state_of(work, name)
        if state is not None and state != "done":
            held.append(f"{name} ({state})")
    return held


def write(work: int, tid: str, body: bytes) -> None:
    try:
        os.mkdir(tid, 0o755, dir_fd=work)
    except FileExistsError:
        pass
    d = os.open(tid, DIR, dir_fd=work)
    tmp = f".task.json.{os.getpid()}"
    try:
        f = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=d)
        try:
            os.fchmod(f, 0o644)
            os.write(f, body)
        finally:
            os.close(f)
        os.rename(tmp, "task.json", src_dir_fd=d, dst_dir_fd=d)
    except OSError:
        try:
            os.unlink(tmp, dir_fd=d)
        except OSError:
            pass
        raise
    finally:
        os.close(d)


def locked(lock: int) -> bool:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def seconds(v: str) -> float:
    s = float(v)
    if not 0 <= s <= 86400:
        raise argparse.ArgumentTypeError("between 0 and 86400")
    return s


def fail(msg: str) -> int:
    print(f"worker-assign: {msg}", file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="worker-assign")
    ap.add_argument("slot")
    ap.add_argument("--wait", type=seconds, default=600)
    ap.add_argument("--config", type=Path, default=Path("/etc/worker-assign.json"))
    args = ap.parse_args()
    try:
        config = json.loads(args.config.read_text())
        slots, home, locks = config["slots"], Path(config["stateDir"], args.slot, "home"), Path(config["lockDir"])
        agents = slots.get(args.slot)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return fail(f"{args.config} is not a readable worker-assign config: {e}")
    if agents is None:
        return fail(f"{args.slot} is not a slot here ({', '.join(map(str, slots))})")
    body = sys.stdin.buffer.read(MAX_TASK + 1)
    if len(body) > MAX_TASK:
        return fail(f"task.json is over {MAX_TASK} bytes: nothing written")
    try:
        task = json.loads(body)
    except ValueError as e:
        return fail(f"task.json is not JSON: {e}")
    why = invalid(task, args.slot)
    if why:
        return fail(f"task.json {why}: nothing written")
    try:
        homefd = os.open(home, DIR)
    except OSError as e:
        return fail(f"{home}: {e.strerror}")
    owner = os.fstat(homefd)
    if owner.st_uid == 0:
        return fail(f"{home} is root's, not a slot uid's: nothing written")
    try:
        locks.mkdir(mode=0o700, exist_ok=True)
        lock = os.open(locks / f"{args.slot}.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as e:
        return fail(f"{locks}/{args.slot}.lock: {e.strerror}: nothing written")
    if os.geteuid() == 0:
        os.setgroups([])
        os.setresgid(owner.st_gid, owner.st_gid, owner.st_gid)
        os.setresuid(owner.st_uid, owner.st_uid, owner.st_uid)
    elif os.geteuid() != owner.st_uid:
        return fail(f"run as root or as {home}'s owner")
    try:
        os.mkdir("work", 0o755, dir_fd=homefd)
    except FileExistsError:
        pass
    try:
        work = os.open("work", DIR, dir_fd=homefd)
    except OSError as e:
        return fail(f"{home}/work is not a directory of the slot's: {e.strerror}: nothing written")
    tid = task["id"]
    deadline, said = time.monotonic() + args.wait, False
    while True:
        while not locked(lock):
            if time.monotonic() >= deadline:
                print(f"worker-assign: {locks}/{args.slot}.lock is still held by another assignment: {tid} not "
                      "assigned", file=sys.stderr)
                return TEMPFAIL
            time.sleep(0.1)
        try:
            own = state_of(work, tid)
            update = task["state"] == "done" or own in STATES - {"done"}
            if not update and task["harness"] not in agents:
                return fail(f"task.json harness: {args.slot} runs {', '.join(agents) or 'no agent'} headless, not "
                            f"{task['harness']}: nothing written")
            held = [] if update else holders(work, tid)
            if not held:
                write(work, tid, body)
        except OSError as e:
            return fail(f"{args.slot} work/{tid}/task.json not written as uid {owner.st_uid}: {e.strerror}")
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
        if not held:
            print(f"worker-assign: {args.slot} work/{tid}/task.json written ({task['state']})")
            return 0
        if time.monotonic() >= deadline:
            print(f"worker-assign: {args.slot} still holds {', '.join(held)}: {tid} not assigned", file=sys.stderr)
            return TEMPFAIL
        if not said:
            print(f"worker-assign: {args.slot} holds {', '.join(held)}: {tid} waits up to {args.wait:g}s",
                  file=sys.stderr)
            said = True
        time.sleep(1)


if __name__ == "__main__":
    sys.exit(main())
