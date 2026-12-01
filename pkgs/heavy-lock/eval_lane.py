"""The counted evaluation lane (modules/core/work-locks.nix, sam.workLocks.evalLane): up to N evaluations at once per
physical host, its guests included, each in a transient systemd scope with a MemoryMax. /run/work-locks/eval-lane
holds `N MEMORYMAX`; place i is a flock on /run/work-locks/eval-lane-<i>.lock, so a dead holder's place is freed with
its descriptor. Without the file (a host without the lane) callers keep the heavy-work and light-work locks."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pathlib
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass

DIR = pathlib.Path("/run/work-locks")
POLL = 1.0
UNSCOPED_SAID = False


@dataclass(frozen=True)
class Lane:
    holders: int
    memory_max: str
    directory: pathlib.Path


def config(directory: pathlib.Path = DIR) -> Lane | None:
    """The lane this host declares, None without one (or an unreadable file, said on stderr)."""
    try:
        text = (directory / "eval-lane").read_text()
    except FileNotFoundError:
        return None
    try:
        holders, memory_max = text.split()
        lane = Lane(int(holders), memory_max, directory)
    except ValueError:
        print(f"eval-lane: {directory / 'eval-lane'} is not `N MEMORYMAX` ({text.strip()!r}), not used",
              file=sys.stderr, flush=True)
        return None
    return lane if lane.holders > 0 else None


@contextlib.contextmanager
def place(lane: Lane, waits: list[float], say: bool = True) -> Iterator[int]:
    """One of the lane's places, held by this process alone until the block ends: the first free one, else polled
    every POLL seconds until one frees. The seconds waited go to waits."""
    fds = [os.open(lane.directory / f"eval-lane-{i}.lock", os.O_RDONLY) for i in range(lane.holders)]
    start = time.monotonic()
    taken: int | None = None
    try:
        while taken is None:
            for i, fd in enumerate(fds):
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                taken = i
                break
            else:
                if say:
                    print(f"eval-lane: all {lane.holders} places held, waiting for one", file=sys.stderr, flush=True)
                    say = False
                time.sleep(POLL)
        for i, fd in enumerate(fds):
            if i != taken:
                os.close(fd)
        waits.append(time.monotonic() - start)
        yield taken
    finally:
        if taken is not None:
            os.close(fds[taken])
        else:
            for fd in fds:
                os.close(fd)


def scoped(argv: list[str], lane: Lane) -> list[str]:
    """argv at oom_score_adj 1000, so any OOM kill (its scope's, a slot's slice or the host's) takes an evaluation
    before a build, a guest or the runner; in a transient user scope capped at the lane's MemoryMax, no swap, under
    eval-lane.slice, whose MemoryMax bounds the lane's evaluations together (totalMemoryMax on the host). The user
    manager is found by uid, as a slot's agent runs without XDG_RUNTIME_DIR; without one, said once on stderr, argv
    runs uncapped and first in line for the OOM killer."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    first = ["choom", "-n", "1000", "--", *argv]
    if not os.path.exists(os.path.join(runtime, "systemd", "private")):
        global UNSCOPED_SAID
        if not UNSCOPED_SAID:
            print(f"eval-lane: no user systemd manager at {runtime}: evaluations run without a MemoryMax, first in "
                  "line for the OOM killer", file=sys.stderr, flush=True)
            UNSCOPED_SAID = True
        return first
    return ["env", f"XDG_RUNTIME_DIR={runtime}", "systemd-run", "--user", "--scope", "--quiet", "--collect",
            "--slice=eval-lane.slice", "-p", f"MemoryMax={lane.memory_max}", "-p", "MemorySwapMax=0", "--", *first]


def killed(returncode: int, lane: Lane) -> str | None:
    """What a SIGKILLed evaluation tells its caller: the scope's MemoryMax is the likely cause."""
    if returncode != -9:
        return None
    return (f"eval-lane: the evaluation was killed (SIGKILL), most likely by its scope's MemoryMax={lane.memory_max}; "
            "this run failed, nothing else was stopped")
