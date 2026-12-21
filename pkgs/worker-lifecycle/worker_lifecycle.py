#!/usr/bin/env python3
"""The worker lifecycle policy on the deployer (#1688 PR 8, cut to observe and freeze/thaw on #1693): one tick reads
each worker host's Herdr panes, its guests' freezer states, herdr-metrics' state file and each slot's task.json, decides
per pane, and freezes or thaws a guest only when every pane of it agrees; with no --apply it only logs.

worker-lifecycle --hosts JSON --state FILE [--apply]
    JSON is a list of {"name": Herdr machine label, "target": ssh host, "window": null or {"wake": OnCalendar,
    "off": OnCalendar}}. The window is read before every remote call, reads included: a host outside it gets no call.
    A pane is a guest's when Herdr names it after a loaded container@<name> on its host; its time in a state is kept in
    FILE by Herdr's state_change_seq (no seq, no clock, no action), its start taken from herdr-metrics' state file when
    that has the same seq. Every pane of the guest is read again before an action, which runs only if none moved.
    Nothing is stopped, closed or killed and no keys are sent: a working or unknown pane blocks its guest's action."""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import enum
import json
import pathlib
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable

RESET_AFTER = 5 * 3600
ACTION_TIMEOUT = 300
TAIL_LINES = 15
USAGE_LIMIT = re.compile(
    r"(?:hit|reached) your (?:\w+ )?(?:usage )?limit|usage limit reached|limit will reset|out of extra usage",
    re.IGNORECASE)
DAYS = {"Mon-Fri": frozenset(range(5)), "*-*-*": frozenset(range(7))}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
EXPORTER_STATE = "/var/lib/herdr-metrics/state.json"
GUEST_BIN = "/run/current-system/sw/bin"
NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
TASKS = "for f in ~/work/*/task.json; do tr -d '\\n' < \"$f\"; echo; done"
TASK_FIELDS = frozenset({"schema", "id", "repo", "issue", "branch", "base", "pr", "check", "harness", "session", "host",
                         "slot", "state", "paused_reason"})
TASK_STATES = frozenset({"working", "paused", "moving", "done"})


class Pane(enum.Enum):
    WORKING = "working"
    IDLE = "idle"
    DONE = "done"
    USAGE_LIMIT = "usage_limit"
    PROMPT = "prompt"
    UNKNOWN = "unknown"


class Power(enum.Enum):
    OPEN = "open"
    CLOSED = "closed"


class Action(enum.Enum):
    NONE = "none"
    FREEZE_GUEST = "freeze-guest"
    THAW_GUEST = "thaw-guest"


@dataclasses.dataclass(frozen=True)
class Slot:
    pane: Pane
    seconds: int
    power: Power
    frozen: bool


def decide(slot: Slot) -> Action:
    if slot.power == Power.CLOSED or slot.pane != Pane.USAGE_LIMIT:
        return Action.NONE
    reset = slot.seconds >= RESET_AFTER
    if slot.frozen:
        return Action.THAW_GUEST if reset else Action.NONE
    return Action.NONE if reset else Action.FREEZE_GUEST


def guest_action(asked: list[Action]) -> Action:
    """The guest's action: the one every pane asks for, else none."""
    return asked[0] if asked and len(set(asked)) == 1 else Action.NONE


@dataclasses.dataclass(frozen=True)
class Window:
    days: frozenset[int]
    wake: int
    off: int

    @staticmethod
    def parse(entry: dict[str, object]) -> Window:
        """From fleet.nix's wake and off OnCalendar specs, `Mon-Fri HH:MM` or `*-*-* HH:MM`."""
        def spec(text: object) -> tuple[frozenset[int], int]:
            m = re.fullmatch(r"(\S+) (\d\d):(\d\d)", str(text))
            if m is None or m.group(1) not in DAYS:
                raise ValueError(f"unsupported power spec {text!r}")
            return DAYS[m.group(1)], int(m.group(2)) * 60 + int(m.group(3))
        days, wake = spec(entry["wake"])
        return Window(days=days, wake=wake, off=spec(entry["off"])[1])


def power_at(window: Window | None, now: datetime.datetime) -> Power:
    if window is None:
        return Power.OPEN
    minute = now.hour * 60 + now.minute
    inside = now.weekday() in window.days and window.wake <= minute < window.off
    return Power.OPEN if inside else Power.CLOSED


def pane_state(status: str, tail: str) -> Pane:
    """Herdr's agent_status and the pane's recent text as one state: a usage limit shows only in the text."""
    if status == "working":
        return Pane.WORKING
    if status not in ("idle", "done", "blocked"):
        return Pane.UNKNOWN
    if USAGE_LIMIT.search("\n".join([line for line in tail.splitlines() if line.strip()][-TAIL_LINES:])):
        return Pane.USAGE_LIMIT
    return {"idle": Pane.IDLE, "done": Pane.DONE}.get(status, Pane.PROMPT)


@dataclasses.dataclass(frozen=True)
class Record:
    seq: int
    since: int


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_json(text: str | None) -> object:
    try:
        return json.loads(text or "")
    except ValueError:
        return None


def parse_records(text: str | None) -> dict[str, Record]:
    raw = parse_json(text)
    if not isinstance(raw, dict):
        return {}
    return {str(key): Record(seq=value["seq"], since=value["since"]) for key, value in raw.items()
            if isinstance(value, dict) and is_int(value.get("seq")) and is_int(value.get("since"))}


@dataclasses.dataclass(frozen=True)
class Task:
    """The slot's task, from a task.json in the skills#257 contract: only its id and state are observed."""

    id: str
    state: str

    @staticmethod
    def parse(raw: object) -> Task | None:
        if not isinstance(raw, dict) or set(raw) != TASK_FIELDS or raw["schema"] != 1:
            return None
        task_id = raw["id"]
        if not (isinstance(task_id, str) and NAME.fullmatch(task_id) and raw["branch"] == f"pool/{task_id}"
                and raw["state"] in TASK_STATES):
            return None
        return Task(id=task_id, state=str(raw["state"]))


@dataclasses.dataclass(frozen=True)
class Host:
    name: str
    target: str
    window: Window | None

    @staticmethod
    def parse(entry: dict[str, object]) -> Host:
        window = entry["window"]
        return Host(name=str(entry["name"]), target=str(entry["target"]),
                    window=Window.parse(window) if isinstance(window, dict) else None)


@dataclasses.dataclass(frozen=True)
class Config:
    hosts: list[Host]
    state: pathlib.Path
    apply: bool


def command(action: Action, host: Host, guest: str) -> list[str] | None:
    verb = {Action.FREEZE_GUEST: "freeze", Action.THAW_GUEST: "thaw"}.get(action)
    if verb is None:
        return None
    return [*SSH, f"deploy@{host.target}", f"sudo -n systemctl {verb} {shlex.quote(f'container@{guest}.service')}"]


def run(argv: list[str], timeout: int = 60) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


class Remote:
    """Every call that reaches a host, each made only while the host's window is open at that moment."""

    def __init__(self, host: Host, clock: Callable[[], float]) -> None:
        self.host = host
        self.clock = clock

    def is_open(self) -> bool:
        return power_at(self.host.window, datetime.datetime.fromtimestamp(self.clock())) == Power.OPEN

    def call(self, argv: list[str]) -> str | None:
        return run(argv) if self.is_open() else None

    def herdr(self, *args: str) -> str | None:
        return self.call(["herdr", "--machine", self.host.name, *args])

    def ssh(self, cmd: str) -> str | None:
        return self.call([*SSH, f"deploy@{self.host.target}", cmd])

    def in_guest(self, guest: str, script: str) -> str | None:
        return self.ssh(f"sudo -n systemd-run -q --wait --pipe -M {shlex.quote(guest)} --uid=lukas "
                        f"--setenv=PATH={GUEST_BIN} {GUEST_BIN}/bash -c {shlex.quote(script)}")

    def agent(self, pane: str) -> tuple[str, int | None]:
        got = parse_json(self.herdr("agent", "get", pane))
        return agent_fields(got.get("result", {}).get("agent") if isinstance(got, dict) else None)


def agent_fields(agent: object) -> tuple[str, int | None]:
    fields = agent if isinstance(agent, dict) else {}
    seq = fields.get("state_change_seq")
    return str(fields.get("agent_status")), seq if is_int(seq) else None


@dataclasses.dataclass(frozen=True)
class Seen:
    pane: str
    guest: str
    status: str
    seq: int | None
    state: Pane


@dataclasses.dataclass(frozen=True)
class Observed:
    panes: list[Seen]
    frozen: dict[str, bool]
    tasks: dict[str, Task | None]
    exporter: dict[str, Record]


def freezer_states(remote: Remote, names: set[str]) -> dict[str, bool] | None:
    out = remote.ssh("systemctl show -p Id -p LoadState -p FreezerState "
                     + " ".join(shlex.quote(f"container@{n}.service") for n in sorted(names)))
    if out is None:
        return None
    frozen = {}
    for block in out.split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = props.get("Id", "").removeprefix("container@").removesuffix(".service")
        if name in names and props.get("LoadState") == "loaded":
            frozen[name] = props.get("FreezerState") == "frozen"
    return frozen


def task_of(remote: Remote, guest: str) -> Task | None:
    lines = [line for line in (remote.in_guest(guest, TASKS) or "").splitlines() if line.strip()]
    return Task.parse(parse_json(lines[0])) if len(lines) == 1 else None


def observe(remote: Remote) -> Observed | None:
    """Host's guest panes and what else the policy reads of it, or None when Herdr or systemd cannot be read."""
    listed = parse_json(remote.herdr("agent", "list"))
    agents = listed.get("result", {}).get("agents") if isinstance(listed, dict) else None
    if not isinstance(agents, list):
        return None
    named = [a for a in agents if isinstance(a, dict) and a.get("name") and a.get("pane_id")]
    if not named:
        return Observed(panes=[], frozen={}, tasks={}, exporter={})
    frozen = freezer_states(remote, {str(a["name"]) for a in named})
    if frozen is None:
        return None
    panes = []
    for agent in sorted(named, key=lambda a: str(a["pane_id"])):
        guest, pane = str(agent["name"]), str(agent["pane_id"])
        if guest not in frozen:
            continue
        status, seq = agent_fields(agent)
        tail = "" if status == "working" else remote.herdr("pane", "read", pane, "--source", "recent-unwrapped",
                                                           "--lines", "40")
        state = Pane.UNKNOWN if seq is None or tail is None else pane_state(status, tail)
        panes.append(Seen(pane=pane, guest=guest, status=status, seq=seq, state=state))
    exporter = parse_records(remote.ssh(f"cat {EXPORTER_STATE}")) if panes else {}
    tasks = {guest: task_of(remote, guest) for guest in sorted({p.guest for p in panes})}
    return Observed(panes=panes, frozen=frozen, tasks=tasks, exporter=exporter)


def pane_since(kept: Record | None, theirs: Record | None, seq: int, now: int) -> Record:
    """The pane's clock: kept while its seq holds, restarted on a new one, and never later than herdr-metrics' start
    of the same seq."""
    since = kept.since if kept is not None and kept.seq == seq else now
    if theirs is not None and theirs.seq == seq:
        since = min(since, theirs.since)
    return Record(seq=seq, since=since)


def save(path: pathlib.Path, records: dict[str, Record]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}")
    tmp.write_text(json.dumps({key: dataclasses.asdict(record) for key, record in sorted(records.items())}))
    tmp.replace(path)


def act(remote: Remote, guest: str, panes: list[Seen], action: Action) -> str:
    """Take action on the guest unless the window closed or any of its panes moved since the read; the outcome."""
    for seen in panes:
        now = remote.agent(seen.pane)
        if now != (seen.status, seen.seq):
            return f"skipped, pane {seen.pane} moved since the read ({now[0]} seq {now[1]}):"
    argv = command(action, remote.host, guest)
    if argv is None or not remote.is_open():
        return "skipped, no longer in its power window:"
    try:
        rc = subprocess.run(argv, timeout=ACTION_TIMEOUT, check=False).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    return "took" if rc == 0 else f"FAILED (exit {rc})"


def describe(action: Action, host: Host, guest: str, slots: list[tuple[Seen, Slot]], task: Task | None) -> str:
    panes = ", ".join(f"{seen.pane} {slot.pane.value} {slot.seconds} s" for seen, slot in slots)
    frozen = "yes" if slots and slots[0][1].frozen else "no"
    power = slots[0][1].power.value if slots else Power.OPEN.value
    what = f"task {task.id} {task.state}" if task else "task unknown"
    return f"{action.value} {host.name} {guest} (panes {panes}, power {power}, frozen {frozen}, {what})"


def tick_host(cfg: Config, remote: Remote, previous: dict[str, Record], records: dict[str, Record],
              log: Callable[[str], object]) -> int:
    """One host: its records in records replaced from previous, each guest decided and acted on; the failures."""
    host = remote.host
    if not remote.is_open():
        log(f"{host.name}: outside its power window, not contacted")
        return 0
    observed = observe(remote)
    if observed is None:
        log(f"{host.name}: its Herdr panes or guests could not be read, nothing decided")
        return 0
    for key in [k for k in records if k.startswith(f"{host.name}/")]:
        del records[key]
    failed = 0
    for guest in sorted(observed.frozen):
        slots = []
        for seen in (p for p in observed.panes if p.guest == guest):
            now = int(remote.clock())
            seconds = 0
            if seen.seq is not None:
                key = f"{host.name}/{seen.pane}"
                records[key] = pane_since(previous.get(key), observed.exporter.get(seen.pane), seen.seq, now)
                seconds = now - records[key].since
            power = Power.OPEN if remote.is_open() else Power.CLOSED
            slots.append((seen, Slot(pane=seen.state, seconds=seconds, power=power, frozen=observed.frozen[guest])))
        action = guest_action([decide(slot) for _, slot in slots])
        what = describe(action, host, guest, slots, observed.tasks.get(guest))
        if action == Action.NONE:
            log(f"observed: {what}")
            continue
        if not cfg.apply:
            log(f"dry run: would {what}")
            continue
        outcome = act(remote, guest, [seen for seen, _ in slots], action)
        log(f"{outcome} {what}")
        failed += outcome.startswith("FAILED")
        save(cfg.state, records)
    return failed


def tick(cfg: Config, clock: Callable[[], float], log: Callable[[str], object]) -> int:
    previous = parse_records(cfg.state.read_text() if cfg.state.exists() else None)
    records = dict(previous)
    failed = sum(tick_host(cfg, Remote(host, clock), previous, records, log) for host in cfg.hosts)
    save(cfg.state, records)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="worker-lifecycle")
    p.add_argument("--hosts", required=True)
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--apply", action="store_true", help="take the actions; without it they are only logged")
    a = p.parse_args(argv)
    cfg = Config(hosts=[Host.parse(h) for h in json.loads(a.hosts)], state=a.state, apply=a.apply)
    return tick(cfg, time.time, print)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
