#!/usr/bin/env python3
"""The worker lifecycle policy on the deployer (#1688 PR 8): one tick reads each worker host's Herdr panes, guest
freezer states, the slot's task.json and guest repo, its PR, the host's power window and its next deploy, decides one
action per guest pane with decide(), and takes it, or with no --apply only logs it.

worker-lifecycle --hosts JSON --state FILE --repo URL --owner OWNER [--deploy-state DIR] [--apply]
    JSON is a list of {"name": Herdr machine label and deploy unit host, "target": ssh host, "window": null or
    {"wake": OnCalendar, "off": OnCalendar, "powersOff": bool}}. A host outside its window gets no call at all, and
    the window is read again before each action. A pane is a guest's when Herdr names it after a loaded
    container@<name> on its host; its time in a state is kept in FILE by Herdr's state_change_seq (no seq, no clock,
    no action), its start taken from herdr-metrics' state file when that has the same seq. task.json and the guest
    repo are read as the guest's user inside the guest. The pane is read again before an action, which runs only if
    its status and seq have not moved. Nothing is killed and no keys are sent: a working pane never gets an action."""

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

RETIRE_AFTER = 2 * 3600
RESET_AFTER = 5 * 3600
CLOSING_MINUTES = 20
DEPLOY_LEAD = 30 * 60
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


class Pane(enum.Enum):
    WORKING = "working"
    IDLE = "idle"
    DONE = "done"
    USAGE_LIMIT = "usage_limit"
    PROMPT = "prompt"
    UNKNOWN = "unknown"


class Power(enum.Enum):
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


class PR(enum.Enum):
    MERGED = "merged"
    OPEN = "open"
    UNKNOWN = "unknown"


class Action(enum.Enum):
    NONE = "none"
    CLOSE_PANE = "close-pane"
    FREEZE_GUEST = "freeze-guest"
    THAW_GUEST = "thaw-guest"
    SNAPSHOT_THEN_STOP = "snapshot-then-stop"


@dataclasses.dataclass(frozen=True)
class Slot:
    """One guest pane: its state and seconds in it, whether a PR merged at the guest repo's HEAD, whether that repo is
    clean, its host's power window and due deploy, and whether its guest is frozen."""

    pane: Pane
    seconds: int
    pr: PR
    clean: bool
    power: Power
    frozen: bool
    deploy_due: bool


def decide(s: Slot) -> Action:
    """The one action for a slot this tick."""
    if s.power == Power.CLOSED or s.pane in (Pane.UNKNOWN, Pane.WORKING):
        return Action.NONE
    if (s.pane == Pane.DONE and s.pr == PR.MERGED and s.clean and not s.frozen
            and s.seconds >= RETIRE_AFTER):
        return Action.CLOSE_PANE
    if s.deploy_due or s.power == Power.CLOSING:
        return Action.SNAPSHOT_THEN_STOP
    if s.pane != Pane.USAGE_LIMIT:
        return Action.NONE
    reset = s.seconds >= RESET_AFTER
    if s.frozen:
        return Action.THAW_GUEST if reset else Action.NONE
    return Action.NONE if reset else Action.FREEZE_GUEST


@dataclasses.dataclass(frozen=True)
class Window:
    """A fleet power window: the wake's days, wake and off as minutes of the day, and whether the host powers off."""

    days: frozenset[int]
    wake: int
    off: int
    powers_off: bool

    @staticmethod
    def parse(entry: dict[str, object]) -> Window:
        """From fleet.nix's wake and off OnCalendar specs, `Mon-Fri HH:MM` or `*-*-* HH:MM`."""
        def spec(text: object) -> tuple[frozenset[int], int]:
            m = re.fullmatch(r"(\S+) (\d\d):(\d\d)", str(text))
            if m is None or m.group(1) not in DAYS:
                raise ValueError(f"unsupported power spec {text!r}")
            return DAYS[m.group(1)], int(m.group(2)) * 60 + int(m.group(3))
        days, wake = spec(entry["wake"])
        return Window(days=days, wake=wake, off=spec(entry["off"])[1], powers_off=bool(entry["powersOff"]))


def power_at(window: Window | None, now: datetime.datetime) -> Power:
    """Open, closing (its last CLOSING_MINUTES before a power-off) or closed at now."""
    if window is None:
        return Power.OPEN
    minute = now.hour * 60 + now.minute
    if now.weekday() not in window.days or not window.wake <= minute < window.off:
        return Power.CLOSED
    return Power.CLOSING if window.powers_off and window.off - minute <= CLOSING_MINUTES else Power.OPEN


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
class Host:
    """A worker host: its Herdr machine label and deploy unit name, its ssh target and its power window."""

    name: str
    target: str
    window: Window | None

    @staticmethod
    def parse(entry: dict[str, object]) -> Host:
        """From one --hosts entry."""
        window = entry["window"]
        return Host(name=str(entry["name"]), target=str(entry["target"]),
                    window=Window.parse(window) if isinstance(window, dict) else None)

    def power(self, clock: Callable[[], float]) -> Power:
        """The window at the clock's now."""
        return power_at(self.window, datetime.datetime.fromtimestamp(clock()))


@dataclasses.dataclass(frozen=True)
class Config:
    """One tick's settings, from the command line."""

    hosts: list[Host]
    state: pathlib.Path
    deploy_state: pathlib.Path
    repo: str
    owner: str
    apply: bool


def command(action: Action, host: Host, slot: str, pane: str) -> list[str] | None:
    """The one argv that takes action on host's slot and pane; None for no action."""
    unit = shlex.quote(f"container@{slot}.service")
    snapshot = shlex.quote(f"worker-snapshot@{slot}.service")
    ssh = [*SSH, f"deploy@{host.target}"]
    snapshot_then_stop = (f"[ \"$(systemctl show -P Type {snapshot})\" = oneshot ] && sudo -n systemctl start "
                          f"{snapshot} && sudo -n systemctl stop {unit}")
    return {
        Action.NONE: None,
        Action.FREEZE_GUEST: [*ssh, f"sudo -n systemctl freeze {unit}"],
        Action.THAW_GUEST: [*ssh, f"sudo -n systemctl thaw {unit}"],
        Action.SNAPSHOT_THEN_STOP: [*ssh, snapshot_then_stop],
        Action.CLOSE_PANE: ["herdr", "--machine", host.name, "pane", "close", pane],
    }[action]


def run(argv: list[str], timeout: int = 60) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def ssh(host: Host, cmd: str) -> str | None:
    return run([*SSH, f"deploy@{host.target}", cmd])


def in_guest(host: Host, slot: str, script: str) -> str | None:
    return ssh(host, f"sudo -n systemd-run -q --wait --pipe -M {shlex.quote(slot)} --uid=lukas "
                     f"--setenv=PATH={GUEST_BIN} {GUEST_BIN}/bash -c {shlex.quote(script)}")


def parse_json(text: str | None) -> object:
    try:
        return json.loads(text or "")
    except ValueError:
        return None


def parse_state(text: str | None) -> dict[str, dict[str, int]]:
    state = parse_json(text)
    return state if isinstance(state, dict) else {}


@dataclasses.dataclass(frozen=True)
class Seen:
    pane: str
    slot: str
    status: str
    seq: int
    state: Pane


def agent_fields(agent: object) -> tuple[str, int | None]:
    a = agent if isinstance(agent, dict) else {}
    seq = a.get("state_change_seq")
    return str(a.get("agent_status")), seq if isinstance(seq, int) and not isinstance(seq, bool) else None


def guests(host: Host) -> tuple[list[Seen], dict[str, bool]] | None:
    """Host's guest panes and their guests' freezer states, or None when Herdr or systemd cannot be read."""
    listed = parse_json(run(["herdr", "--machine", host.name, "agent", "list"]))
    agents = listed.get("result", {}).get("agents") if isinstance(listed, dict) else None
    if not isinstance(agents, list):
        return None
    named = {str(a["name"]): a for a in agents if isinstance(a, dict) and a.get("name") and a.get("pane_id")}
    if not named:
        return [], {}
    out = ssh(host, "systemctl show -p Id -p LoadState -p FreezerState "
              + " ".join(shlex.quote(f"container@{n}.service") for n in sorted(named)))
    if out is None:
        return None
    frozen = {}
    for block in out.split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = props.get("Id", "").removeprefix("container@").removesuffix(".service")
        if name in named and props.get("LoadState") == "loaded":
            frozen[name] = props.get("FreezerState") == "frozen"
    seen = []
    for name in sorted(frozen):
        pane = str(named[name]["pane_id"])
        status, seq = agent_fields(named[name])
        tail = "" if status == "working" else run(
            ["herdr", "--machine", host.name, "pane", "read", pane, "--source", "recent-unwrapped", "--lines", "40"])
        state = Pane.UNKNOWN if seq is None or tail is None else pane_state(status, tail)
        seen.append(Seen(pane=pane, slot=name, status=status, seq=-1 if seq is None else seq, state=state))
    return seen, frozen


def retirable(host: Host, slot: str, owner: str) -> tuple[PR, bool]:
    """Whether the slot's one task has a PR merged at the guest repo's HEAD, and whether that repo is clean."""
    lines = (in_guest(host, slot, TASKS) or "").splitlines()
    tasks = [parse_json(line) for line in lines if line.strip()]
    task = tasks[0] if len(tasks) == 1 and isinstance(tasks[0], dict) else {}
    tid, repo, branch = str(task.get("id", "")), str(task.get("repo", "")), str(task.get("branch", ""))
    if (not NAME.fullmatch(tid) or branch != f"pool/{tid}"
            or not re.fullmatch(rf"{re.escape(owner)}/[A-Za-z0-9_.-]+", repo)):
        return PR.UNKNOWN, False
    repo_out = in_guest(host, slot, f"cd ~/work/{tid}/repo && git rev-parse HEAD && git status --porcelain") or ""
    head, *dirty = repo_out.splitlines() or [""]
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return PR.UNKNOWN, False
    merged = parse_json(run(["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "merged",
                             "--json", "headRefOid"]))
    if not isinstance(merged, list):
        return PR.UNKNOWN, not any(dirty)
    at_head = any(isinstance(p, dict) and p.get("headRefOid") == head for p in merged)
    return PR.MERGED if at_head else PR.OPEN, not any(dirty)


def due_host(cfg: Config, now: float) -> str | None:
    """The one host whose deploy of a new main fires soonest within DEPLOY_LEAD: one host at a time."""
    out = (run(["git", "ls-remote", cfg.repo, "refs/heads/main"]) or "").split()
    head = out[0] if out and re.fullmatch(r"[0-9a-f]{40}", out[0]) else None
    if head is None:
        return None
    soon = []
    for h in cfg.hosts:
        sha = cfg.deploy_state / f"{h.name}.sha"
        if sha.exists() and sha.read_text().strip() == head:
            continue
        nxt = (run(["systemctl", "show", "--timestamp=unix", "-P", "NextElapseUSecRealtime",
                    f"deploy-{h.name}.timer"]) or "").strip()
        if nxt.startswith("@") and nxt[1:].isdigit() and 0 <= int(nxt[1:]) - now <= DEPLOY_LEAD:
            soon.append((int(nxt[1:]), h.name))
    return min(soon)[1] if soon else None


def save(path: pathlib.Path, state: dict[str, dict[str, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def act(host: Host, seen: Seen, action: Action, clock: Callable[[], float]) -> str:
    """Take action unless the window closed or the pane moved since it was read; what happened, for the log."""
    if host.power(clock) == Power.CLOSED:
        return "skipped, no longer in its power window:"
    got = parse_json(run(["herdr", "--machine", host.name, "agent", "get", seen.pane]))
    status, seq = agent_fields(got.get("result", {}).get("agent") if isinstance(got, dict) else None)
    if (status, seq) != (seen.status, seen.seq):
        return f"skipped, the pane moved since the read ({status} seq {seq}):"
    argv = command(action, host, seen.slot, seen.pane) or []
    try:
        rc = subprocess.run(argv, timeout=ACTION_TIMEOUT, check=False).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    return "took" if rc == 0 else f"FAILED (exit {rc})"


def tick(cfg: Config, clock: Callable[[], float], log: Callable[[str], object]) -> int:
    """One pass over every host; 1 when an action failed."""
    state = parse_state(cfg.state.read_text() if cfg.state.exists() else None)
    due = due_host(cfg, clock())
    failed = 0
    for host in cfg.hosts:
        power = host.power(clock)
        if power == Power.CLOSED:
            log(f"{host.name}: outside its power window, not contacted")
            continue
        read = guests(host)
        if read is None:
            log(f"{host.name}: its Herdr panes or guests could not be read, nothing decided")
            continue
        seen, frozen = read
        exporter = parse_state(ssh(host, f"cat {EXPORTER_STATE}")) if seen else {}
        previous, state = state, {k: v for k, v in state.items() if not k.startswith(f"{host.name}/")}
        for s in seen:
            key, now = f"{host.name}/{s.pane}", int(clock())
            old = previous.get(key)
            rec = dict(old) if isinstance(old, dict) and old.get("seq") == s.seq else {"seq": s.seq, "since": now}
            theirs = exporter.get(s.pane, {})
            if isinstance(theirs, dict) and theirs.get("seq") == s.seq and isinstance(theirs.get("since"), int):
                rec["since"] = min(rec["since"], theirs["since"])
            ready = s.state == Pane.DONE and not frozen[s.slot]
            pr, clean = retirable(host, s.slot, cfg.owner) if ready else (PR.UNKNOWN, False)
            slot = Slot(pane=s.state, seconds=now - rec["since"], pr=pr, clean=clean, power=power,
                        frozen=frozen[s.slot], deploy_due=due == host.name)
            action = decide(slot)
            what = (f"{action.value} {host.name} {s.slot} (pane {s.pane}, {s.state.value} {slot.seconds} s, pr "
                    f"{pr.value}, clean {'yes' if clean else 'no'}, power {power.value}, frozen "
                    f"{'yes' if slot.frozen else 'no'}, deploy due {'yes' if slot.deploy_due else 'no'})")
            state[key] = rec
            if action == Action.NONE:
                continue
            if not cfg.apply:
                log(f"dry run: would {what}")
                continue
            outcome = act(host, s, action, clock)
            log(f"{outcome} {what}")
            failed += outcome.startswith("FAILED")
            save(cfg.state, state)
    save(cfg.state, state)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="worker-lifecycle")
    p.add_argument("--hosts", required=True)
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--deploy-state", type=pathlib.Path, default=pathlib.Path("/var/lib/deploy"))
    p.add_argument("--repo", required=True)
    p.add_argument("--owner", required=True)
    p.add_argument("--apply", action="store_true", help="take the actions; without it they are only logged")
    a = p.parse_args(argv)
    cfg = Config(hosts=[Host.parse(h) for h in json.loads(a.hosts)], state=a.state, deploy_state=a.deploy_state,
                 repo=a.repo, owner=a.owner, apply=a.apply)
    return tick(cfg, time.time, print)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
