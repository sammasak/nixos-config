"""Each nspawn worker slot on this host and the task checked out in it, as one node-exporter textfile (nixos-config#1688).

Per slot, from one `systemctl show container@<slot>...`, the series METRICS names. A slot systemctl cannot read or
has not loaded gets no series: unknown, never a 0. So does a FreezerState outside FREEZER or a MemoryCurrent,
CPUUsageNSec or start time that is no plain ASCII integer, with one stderr line naming it. An active slot's worker_oom_kills is
the oom_kill line of memory.events in its ControlGroup (nixos-config#2502); a file that cannot be read or an oom_kill
that is missing or no plain integer gives no series, with one stderr line. A task is a checkout home/work/<dir>/repo whose .git/HEAD names a
branch pool/<repo>-<issue>; a detached HEAD, a linked worktree, another branch or a malformed name is none. A task
counts only while it is busy: the slot is active and a process in its unit's cgroup tree has its working directory
in the checkout or below it, so a finished task's leftover checkout counts for nothing. The guest owns its home:
each path component is opened without following a symlink, HEAD only as a regular file of at most MAX_HEAD bytes,
among at most 1024 entries of home/work with a plain name, and a slot reports at most 32 distinct tasks. A process's
cwd is matched by device and inode, walking up with '..' from /proc/<pid>/cwd, never by a path string, for at most
MAX_DEPTH directories until the slot's home; at most MAX_CGROUPS cgroups and MAX_PIDS pids are read per slot. A run
that fails logs why, exits 1 and leaves no worker.prom; `--drop-stale` as the unit's ExecStopPost removes it too
after a kill (SERVICE_RESULT other than success). Per host, no slot label, the size and count of the regular files
directly in <state-dir>/snapshots/kept (worker-reset-keep's archives, nixos-config#1890), read without following a
symlink; a kept directory that is missing, unreadable or holds more than MAX_SCAN entries gives neither series, with
one stderr line. With `--heavy-lock FILE`, per host, the heavy-work lock from at most MAX_LOCKS lines of <proc>/locks on
FILE's device and inode: whether a granted lock is listed, and per waiter (a slot whose ControlGroup holds the blocked
process's cgroup v2 path, else host, an unreadable cgroup included) the blocked requests and the age in whole seconds
of the oldest, from btime in <proc>/stat and field 22 of <proc>/<pid>/stat, for a waiter that is a flock(1)
process only, which starts as its wait does (any other waiter, such as a long-lived process calling flock(2), or
one whose stat is unreadable, counts but has no age), 0 with none, one series for host and each active slot with a ControlGroup, and
per such slot with a readable cgroup whether a process in it waits for the lock or has FILE open in <proc>/<pid>/fd
(worker_heavy_lock_open, nixos-config#2073: a guest's wrapper holds the lock on an fd whose locking flock(1) has exited,
so <proc>/locks names no live holder); a lock file,
<proc>/locks or btime that cannot be read gives none of them, with one stderr line.

Usage: worker-metrics --out FILE --state-dir DIR --systemctl PATH [--cgroup-root DIR] [--proc DIR] [--heavy-lock FILE]
       SLOT...
       | --drop-stale FILE | --list
"""

from __future__ import annotations

import argparse
import itertools
import os
import pathlib
import re
import stat
import subprocess
import sys
import time
from typing import Literal

Metric = Literal["worker_up", "worker_frozen", "worker_memory_bytes", "worker_cpu_usage_nanoseconds", "worker_started_timestamp_seconds",
                 "worker_work_entries", "worker_work_entry_info", "worker_task_info", "worker_kept_bytes", "worker_kept_archives",
                 "worker_heavy_lock_held", "worker_heavy_lock_waiters", "worker_heavy_lock_wait_seconds",
                 "worker_heavy_lock_open", "worker_oom_kills"]
METRICS: dict[Metric, str] = {
    "worker_up": "1 when the slot's container@ unit is active, else 0.",
    "worker_frozen": "1 when systemd froze the slot's container@ unit (systemctl freeze: a paused task), else 0.",
    "worker_memory_bytes": "MemoryCurrent of the slot's container@ unit, while it runs.",
    "worker_cpu_usage_nanoseconds": "CPUUsageNSec of the slot's container@ unit, while it runs: CPU used since it started.",
    "worker_started_timestamp_seconds": "When the slot's container@ unit last became active, while it runs.",
    "worker_work_entries": "The number of entries directly in the slot's home/work (0 when it has none), running or not.",
    "worker_work_entry_info": "1 per entry directly in the slot's home/work with a plain name, by entry, at most 32 of them in name order.",
    "worker_task_info": "1 per busy task in the slot, a home/work/<dir>/repo on branch pool/<repo>-<issue> that a process in the slot has its cwd in, by repo and issue.",
    "worker_kept_bytes": "The bytes of the regular files directly in the host's snapshots/kept, the reset slots' kept archives.",
    "worker_kept_archives": "The number of regular files directly in the host's snapshots/kept.",
    "worker_heavy_lock_held": "1 when /proc/locks lists a granted lock on the host's heavy-work lock file, else 0.",
    "worker_heavy_lock_waiters": "The blocked requests on the host's heavy-work lock, by waiter: the slot whose cgroup the blocked process is in, or host.",
    "worker_heavy_lock_open": "1 when a process in the slot's cgroup is blocked on the host's heavy-work lock or has its file open (holding it), else 0.",
    "worker_oom_kills": "oom_kill of the slot's container@ unit's memory.events, while it runs: its processes the kernel killed out of memory since it started.",
    "worker_heavy_lock_wait_seconds": "The age in seconds of the oldest process blocked on the host's heavy-work lock, by waiter (slot or host), 0 with none.",
}
PROPS = ("Id", "LoadState", "ActiveState", "FreezerState", "MemoryCurrent", "CPUUsageNSec", "ActiveEnterTimestamp",
         "ControlGroup")
FREEZER = {"running": 0, "thawing": 0, "freezing": 1, "frozen": 1, "freezing-by-parent": 1, "frozen-by-parent": 1}
NOT_SET = ("", "[not set]")
OPEN = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
CHECKOUT_NAME = re.compile(r"[A-Za-z0-9._-]{1,200}")
POOL_HEAD = re.compile(rb"ref: refs/heads/pool/([A-Za-z0-9][A-Za-z0-9._-]{0,99})-([1-9][0-9]{0,9})\n?")
MAX_HEAD = 256
MAX_TASKS = 32
MAX_SCAN = 1024
MAX_LABEL = 200
MAX_CGROUPS = 256
MAX_PIDS = 1024
MAX_DEPTH = 64
MAX_LOCKS = 4096
LOCK = re.compile(r"\d+: +(-> +)?\S+ +\S+ +\S+ +(-?\d+) +([0-9a-f]+:[0-9a-f]+:\d+) ")
Row = tuple[Metric, int, dict[str, str]]
Ident = tuple[int, int]


def escape(value: str) -> str:
    value = value.encode("utf-8", "replace").decode("utf-8")[:MAX_LABEL]
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def series(metric: Metric, value: int, **kv: str) -> str:
    labels = ",".join(f'{k}="{escape(v)}"' for k, v in kv.items())
    return f"{metric}{{{labels}}} {value}" if labels else f"{metric} {value}"


def units(systemctl: str, slots: list[str]) -> dict[str, dict[str, str]]:
    if not slots:
        return {}
    done = subprocess.run([systemctl, "show", *(f"container@{s}" for s in slots), "--timestamp=unix",
                           *(f"-p{p}" for p in PROPS)], capture_output=True, text=True, timeout=5, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"systemctl show: rc {done.returncode}: {done.stderr.strip()[-300:]}")
    found = {}
    for block in done.stdout.split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        slot = props.get("Id", "").removeprefix("container@").removesuffix(".service")
        if props.get("LoadState") == "loaded" and "ActiveState" in props:
            found[slot] = props
    return found


def ident(fd: int) -> Ident:
    st = os.fstat(fd)
    return st.st_dev, st.st_ino


def slot_pids(cgroup: str) -> list[int]:
    pids: list[int] = []
    queue = [os.open(cgroup, OPEN | os.O_DIRECTORY)]
    opened = 1
    try:
        while queue and len(pids) < MAX_PIDS:
            fd = queue.pop(0)
            try:
                with open(os.open("cgroup.procs", OPEN, dir_fd=fd), "rb") as procs:
                    pids += [int(line) for line in itertools.islice(procs, MAX_PIDS - len(pids)) if line.strip().isdigit()]
            except OSError:
                pass
            try:
                with os.scandir(fd) as entries:
                    names = sorted(e.name for e in itertools.islice(entries, MAX_SCAN) if e.is_dir())
                for name in names[:MAX_CGROUPS - opened]:
                    queue.append(os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd))
                    opened += 1
            except OSError:
                pass
            finally:
                os.close(fd)
    finally:
        for fd in queue:
            os.close(fd)
    return pids


def worked_in(proc: str, pids: list[int], home: Ident) -> set[Ident]:
    found: set[Ident] = set()
    for pid in pids:
        try:
            fd = os.open(f"{proc}/{pid}/cwd", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError:
            continue
        chain: list[Ident] = []
        try:
            for _ in range(MAX_DEPTH):
                here = ident(fd)
                if here == home:
                    found.update(chain)
                    break
                chain.append(here)
                up = os.open("..", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fd)
                os.close(fd)
                fd = up
        except OSError:
            pass
        finally:
            os.close(fd)
    return found


def read_head(work: int, name: str) -> tuple[Ident, bytes]:
    fd = os.open(name, OPEN | os.O_DIRECTORY, dir_fd=work)
    try:
        idents = []
        for part in ("repo", ".git"):
            inner = os.open(part, OPEN | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = inner
            idents.append(ident(fd))
        f = os.open("HEAD", OPEN | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        if not stat.S_ISREG(os.fstat(f).st_mode):
            raise ValueError("not a regular file")
        data = os.read(f, MAX_HEAD + 1)
    finally:
        os.close(f)
    if len(data) > MAX_HEAD:
        raise ValueError(f"over {MAX_HEAD} bytes")
    return idents[0], data


def work_entries(home: pathlib.Path) -> list[str] | None:
    try:
        h = os.open(home, OPEN | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        work = os.open("work", OPEN | os.O_DIRECTORY, dir_fd=h)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    finally:
        os.close(h)
    try:
        with os.scandir(work) as entries:
            return [e.name for e in itertools.islice(entries, MAX_SCAN)]
    except OSError:
        return None
    finally:
        os.close(work)


def tasks(home: pathlib.Path, cgroup: str, proc: str) -> list[dict[str, str]]:
    try:
        h = os.open(home, OPEN | os.O_DIRECTORY)
    except OSError:
        return []
    try:
        busy = worked_in(proc, slot_pids(cgroup), ident(h))
        if not busy:
            return []
        work = os.open("work", OPEN | os.O_DIRECTORY, dir_fd=h)
    except OSError:
        return []
    finally:
        os.close(h)
    found: dict[tuple[str, str], None] = {}
    try:
        with os.scandir(work) as entries:
            names = sorted(e.name for e in itertools.islice(entries, MAX_SCAN) if CHECKOUT_NAME.fullmatch(e.name))
        for name in names:
            if len(found) == MAX_TASKS:
                break
            try:
                repo, data = read_head(work, name)
            except (OSError, ValueError):
                continue
            branch = POOL_HEAD.fullmatch(data)
            if branch and repo in busy:
                found[(branch[1].decode("ascii"), branch[2].decode("ascii"))] = None
    finally:
        os.close(work)
    return [{"repo": repo, "issue": issue} for repo, issue in found]


def kept(state_dir: pathlib.Path) -> list[Row]:
    sizes = []
    try:
        with os.scandir(state_dir / "snapshots" / "kept") as entries:
            for n, e in enumerate(entries):
                if n == MAX_SCAN:
                    print(f"worker-metrics: kept archives over {MAX_SCAN} entries: unknown", file=sys.stderr)
                    return []
                st = e.stat(follow_symlinks=False)
                if stat.S_ISREG(st.st_mode):
                    sizes.append(st.st_size)
    except OSError as e:
        print(f"worker-metrics: kept archives unreadable ({e.strerror}): unknown", file=sys.stderr)
        return []
    return [("worker_kept_bytes", sum(sizes), {}), ("worker_kept_archives", len(sizes), {})]


def waiter(proc: str, pid: int, groups: dict[str, str]) -> str:
    try:
        with open(f"{proc}/{pid}/cgroup", encoding="utf-8", errors="replace") as f:
            path = next(line[3:].rstrip("\n") for line in itertools.islice(f, 64) if line.startswith("0::"))
    except (OSError, StopIteration):
        return "host"
    return next((s for s, g in groups.items() if path == g or path.startswith(f"{g}/")), "host")


def started(proc: str, pid: int, btime: int) -> float | None:
    try:
        with open(f"{proc}/{pid}/stat", "rb") as f:
            head, _, tail = f.read(4096).partition(b" (")[2].rpartition(b")")
        return btime + int(tail.split()[19]) / os.sysconf("SC_CLK_TCK") if head == b"flock" else None
    except (OSError, ValueError, IndexError):
        return None


def lock_open(proc: str, cgroup: str, lock: Ident) -> int | None:
    try:
        pids = slot_pids(cgroup)
    except OSError:
        return None
    for pid in pids:
        try:
            with os.scandir(f"{proc}/{pid}/fd") as fds:
                if any((st := e.stat()).st_dev == lock[0] and st.st_ino == lock[1] for e in itertools.islice(fds, MAX_SCAN)):
                    return 1
        except OSError:
            continue
    return 0


def heavy_lock(path: str, proc: str, read: dict[str, dict[str, str]], root: str) -> list[Row]:
    try:
        st = os.stat(path)
        with open(f"{proc}/locks", encoding="utf-8", errors="replace") as f:
            lines = list(itertools.islice(f, MAX_LOCKS))
        with open(f"{proc}/stat", encoding="utf-8", errors="replace") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
    except (OSError, ValueError, IndexError, StopIteration) as e:
        print(f"worker-metrics: heavy lock {path} ({type(e).__name__}: {e}): unknown", file=sys.stderr)
        return []
    key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    groups = {s: p["ControlGroup"] for s, p in read.items() if p["ActiveState"] == "active"
              and p.get("ControlGroup", "").startswith("/")}
    found: dict[str, list[float | None]] = {g: [] for g in ["host", *groups]}
    held = False
    for m in filter(None, map(LOCK.match, lines)):
        if m[3] == key and m[1]:
            found[waiter(proc, int(m[2]), groups)].append(started(proc, int(m[2]), btime))
        held |= m[3] == key and not m[1]
    rows: list[Row] = [("worker_heavy_lock_held", int(held), {})]
    for group, starts in found.items():
        known = [s for s in starts if s is not None]
        rows += [("worker_heavy_lock_waiters", len(starts), {"waiter": group}),
                 ("worker_heavy_lock_wait_seconds", max(0, int(time.time() - min(known))) if known else 0, {"waiter": group})]
    opened = {s: lock_open(proc, root + g, (st.st_dev, st.st_ino)) for s, g in groups.items()}
    return rows + [("worker_heavy_lock_open", int(bool(found[s]) or o), {"slot": s}) for s, o in opened.items() if o is not None]


def odd(slot: str, key: str, value: str, why: str) -> None:
    print(f"worker-metrics: container@{slot} {key}={value!r} {why}: no series", file=sys.stderr)


def integer(slot: str, props: dict[str, str], key: str, prefix: str = "") -> int | None:
    raw = props.get(key, "")
    if raw in NOT_SET:
        return None
    digits = raw.removeprefix(prefix)
    if not (digits.isascii() and digits.isdigit()):
        odd(slot, key, raw, "is no plain integer")
        return None
    return int(digits)


def oom_kills(slot: str, cgroup: str) -> int | None:
    try:
        with open(os.open(f"{cgroup}/memory.events", OPEN | os.O_NONBLOCK), encoding="ascii", errors="replace") as f:
            words = f.read(4096).split()
    except OSError as e:
        print(f"worker-metrics: container@{slot} memory.events unreadable ({e.strerror}): no series", file=sys.stderr)
        return None
    return integer(slot, {"oom_kill": "?", **dict(zip(words[::2], words[1::2], strict=False))}, "oom_kill")


def slot_rows(slot: str, state_dir: pathlib.Path, props: dict[str, str], cgroup_root: str, proc: str) -> list[Row]:
    active = props["ActiveState"] == "active"
    rows: list[Row] = [("worker_up", int(active), {})]
    if "FreezerState" in props:
        frozen = FREEZER.get(props["FreezerState"])
        if frozen is None:
            odd(slot, "FreezerState", props["FreezerState"], f"is none of {', '.join(FREEZER)}")
        else:
            rows.append(("worker_frozen", frozen, {}))
    if active and (memory := integer(slot, props, "MemoryCurrent")) is not None:
        rows.append(("worker_memory_bytes", memory, {}))
    if active and (cpu := integer(slot, props, "CPUUsageNSec")) is not None:
        rows.append(("worker_cpu_usage_nanoseconds", cpu, {}))
    if active and (started := integer(slot, props, "ActiveEnterTimestamp", "@")) is not None:
        rows.append(("worker_started_timestamp_seconds", started, {}))
    entries = work_entries(state_dir / slot / "home")
    if entries is not None:
        rows.append(("worker_work_entries", len(entries), {}))
        rows += [("worker_work_entry_info", 1, {"entry": e})
                 for e in sorted(e for e in entries if CHECKOUT_NAME.fullmatch(e))[:MAX_TASKS]]
    if not active or not props.get("ControlGroup", "").startswith("/"):
        return rows
    if (kills := oom_kills(slot, cgroup_root + props["ControlGroup"])) is not None:
        rows.append(("worker_oom_kills", kills, {}))
    return rows + [("worker_task_info", 1, t) for t in tasks(state_dir / slot / "home", cgroup_root + props["ControlGroup"], proc)]


def render(slots: list[str], state_dir: pathlib.Path, read: dict[str, dict[str, str]], cgroup_root: str, proc: str,
           lock: str | None = None) -> str:
    rows: dict[str, list[str]] = {m: [] for m in METRICS}
    for slot in slots:
        if slot in read:
            for metric, value, kv in slot_rows(slot, state_dir, read[slot], cgroup_root, proc):
                rows[metric].append(series(metric, value, slot=slot, **kv))
        else:
            print(f"worker-metrics: container@{slot} not loaded or unreadable: unknown", file=sys.stderr)
    for metric, value, kv in kept(state_dir) + (heavy_lock(lock, proc, read, cgroup_root) if lock else []):
        rows[metric].append(series(metric, value, **kv))
    out = []
    for metric, help_text in METRICS.items():
        out += [f"# HELP {metric} {help_text}", f"# TYPE {metric} gauge", *rows[metric]]
    return "\n".join(out) + "\n"


def write(path: str, text: str) -> None:
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--drop-stale")
    parser.add_argument("--out")
    parser.add_argument("--state-dir")
    parser.add_argument("--systemctl")
    parser.add_argument("--cgroup-root", default="/sys/fs/cgroup")
    parser.add_argument("--proc", default="/proc")
    parser.add_argument("--heavy-lock")
    parser.add_argument("slots", nargs="*")
    args = parser.parse_args()
    if args.list:
        print("\n".join(METRICS))
        return 0
    if args.drop_stale:
        if os.environ.get("SERVICE_RESULT", "success") != "success":
            print(f"worker-metrics: run ended {os.environ['SERVICE_RESULT']}; no worker.prom", file=sys.stderr)
            pathlib.Path(args.drop_stale).unlink(missing_ok=True)
        return 0
    if not args.out or not args.state_dir or not args.systemctl:
        parser.error("--out, --state-dir and --systemctl are required")
    try:
        write(args.out, render(args.slots, pathlib.Path(args.state_dir), units(args.systemctl, args.slots), args.cgroup_root,
                               args.proc, args.heavy_lock))
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as e:
        print(f"worker-metrics: {e}; no worker.prom", file=sys.stderr)
        pathlib.Path(args.out).unlink(missing_ok=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
