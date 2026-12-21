#!/usr/bin/env python3
"""The worker lifecycle policy on the deployer (#1688 PR 8): one tick reads each worker host's Herdr panes, guest
freezer states, the slot's task.json and its PR, the host's power window and its next deploy, decides one action per
guest pane with decide(), and takes it, or with no --apply only logs it.

worker-lifecycle --hosts JSON --state FILE --deploy-state DIR --repo URL [--apply]
    JSON maps a Herdr machine label to {"target": ssh host, "machine": Herdr label, "window": null or
    {"wake": OnCalendar, "off": OnCalendar, "powersOff": bool}}. A host outside its window is not contacted at all.
    A pane is a guest's when Herdr names it after a loaded container@<name> on its host. Its time in its state is
    kept in FILE by Herdr's state_change_seq, the start taken from herdr-metrics' state file on the host when that
    has the same seq. Actions are plain commands: systemctl freeze, thaw, start worker-snapshot@ then stop
    container@ over ssh as deploy, herdr pane close and herdr pane send-text plus Enter. Nothing is killed: a working
    pane never gets an action."""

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

RETIRE_AFTER = 2 * 3600
RESET_AFTER = 5 * 3600
CLOSING_MINUTES = 20
DEPLOY_LEAD = 30 * 60
TAIL_LINES = 15
USAGE_LIMIT = re.compile(
    r"(?:hit|reached) your (?:\w+ )?(?:usage )?limit|usage limit reached|limit will reset|out of extra usage",
    re.IGNORECASE)
DAYS = {"Mon-Fri": frozenset(range(5)), "*-*-*": frozenset(range(7))}
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
EXPORTER_STATE = "/var/lib/herdr-metrics/state.json"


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
    PROMPT_CONTINUE = "prompt-continue"


@dataclasses.dataclass(frozen=True)
class Slot:
    """One guest pane as the policy sees it: its state and seconds in it, its task's PR, its host's power window and
    due deploy, whether its guest is frozen and whether this state already got its continue."""

    pane: Pane
    seconds: int
    pr: PR
    power: Power
    frozen: bool
    deploy_due: bool
    prompted: bool


def decide(s: Slot) -> Action:
    """The one action for a slot this tick."""
    if s.power == Power.CLOSED or s.pane in (Pane.UNKNOWN, Pane.WORKING):
        return Action.NONE
    if s.pane == Pane.DONE and s.pr == PR.MERGED and not s.frozen and s.seconds >= RETIRE_AFTER:
        return Action.CLOSE_PANE
    if s.deploy_due or s.power == Power.CLOSING:
        return Action.SNAPSHOT_THEN_STOP
    if s.pane != Pane.USAGE_LIMIT:
        return Action.NONE
    reset = s.seconds >= RESET_AFTER
    if s.frozen:
        return Action.THAW_GUEST if reset else Action.NONE
    if not reset:
        return Action.FREEZE_GUEST
    return Action.NONE if s.prompted else Action.PROMPT_CONTINUE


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


def run(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def ssh(target: str, command: str) -> str | None:
    return run([*SSH, f"deploy@{target}", command])


def loaded_slots(target: str, names: list[str]) -> dict[str, bool] | None:
    out = ssh(target, "systemctl show -p Id -p LoadState -p FreezerState "
              + " ".join(shlex.quote(f"container@{n}.service") for n in names))
    if out is None:
        return None
    slots = {}
    for block in out.split("\n\n"):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = props.get("Id", "").removeprefix("container@").removesuffix(".service")
        if name in names and props.get("LoadState") == "loaded":
            slots[name] = props.get("FreezerState") == "frozen"
    return slots


def tasks(target: str, slot: str) -> list[dict[str, object]]:
    out = ssh(target, f"sudo -n find /var/lib/workers/{shlex.quote(slot)}/home/work -mindepth 2 -maxdepth 2 "
                      "-name task.json -exec cat {} +") or ""
    found, pos, decoder = [], 0, json.JSONDecoder()
    while pos < len(out.rstrip()):
        try:
            obj, end = decoder.raw_decode(out, pos)
        except ValueError:
            return []
        if isinstance(obj, dict):
            found.append(obj)
        pos = end
        while pos < len(out) and out[pos].isspace():
            pos += 1
    return found


def pr_of(target: str, slot: str) -> PR:
    found = tasks(target, slot)
    if len(found) != 1 or not found[0].get("branch") or not found[0].get("repo"):
        return PR.UNKNOWN
    out = run(["gh", "pr", "list", "--repo", str(found[0]["repo"]), "--head", str(found[0]["branch"]),
               "--state", "merged", "--json", "number"])
    try:
        merged = json.loads(out) if out is not None else None
    except ValueError:
        merged = None
    if not isinstance(merged, list):
        return PR.UNKNOWN
    return PR.MERGED if merged else PR.OPEN


def deploy_due(host: str, head: str | None, deploy_state: pathlib.Path, now: float) -> bool:
    sha = deploy_state / f"{host}.sha"
    if head is None or (sha.exists() and sha.read_text().strip() == head):
        return False
    nxt = (run(["systemctl", "show", "--timestamp=unix", "-P", "NextElapseUSecRealtime", f"deploy-{host}.timer"])
           or "").strip()
    return nxt.startswith("@") and nxt[1:].isdigit() and 0 <= int(nxt[1:]) - now <= DEPLOY_LEAD


def main_head(repo: str) -> str | None:
    out = (run(["git", "ls-remote", repo, "refs/heads/main"]) or "").split()
    return out[0] if out and re.fullmatch(r"[0-9a-f]{40}", out[0]) else None


def load(path: pathlib.Path | str, text: str | None = None) -> dict[str, dict[str, int]]:
    try:
        state = json.loads(text if text is not None else pathlib.Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def commands(action: Action, target: str, machine: str, slot: str, pane: str) -> list[list[str]]:
    unit = shlex.quote(f"container@{slot}")
    snapshot = shlex.quote(f"worker-snapshot@{slot}")
    return {
        Action.NONE: [],
        Action.FREEZE_GUEST: [[*SSH, f"deploy@{target}", f"sudo -n systemctl freeze {unit}"]],
        Action.THAW_GUEST: [[*SSH, f"deploy@{target}", f"sudo -n systemctl thaw {unit}"]],
        Action.SNAPSHOT_THEN_STOP: [[*SSH, f"deploy@{target}",
                                     f"sudo -n systemctl start {snapshot} && sudo -n systemctl stop {unit}"]],
        Action.CLOSE_PANE: [["herdr", "--machine", machine, "pane", "close", pane]],
        Action.PROMPT_CONTINUE: [["herdr", "--machine", machine, "pane", "send-text", pane, "continue"],
                                 ["herdr", "--machine", machine, "pane", "send-keys", pane, "enter"]],
    }[action]


def tick(a: argparse.Namespace) -> int:
    hosts = json.loads(a.hosts)
    now = time.time()
    clock = datetime.datetime.fromtimestamp(now)
    old = load(a.state)
    kept: dict[str, dict[str, int]] = {}
    head = main_head(a.repo)
    failed = 0
    for host, h in hosts.items():
        power = power_at(Window.parse(h["window"]) if h["window"] else None, clock)
        if power == Power.CLOSED:
            print(f"{host}: outside its power window, not contacted")
            continue
        listed = run(["herdr", "--machine", h["machine"], "agent", "list"])
        try:
            agents = json.loads(listed or "")["result"]["agents"]
        except (ValueError, KeyError, TypeError):
            print(f"{host}: herdr agent list gave no agents, nothing decided")
            continue
        named = {str(x["name"]): x for x in agents if isinstance(x, dict) and x.get("name") and x.get("pane_id")}
        slots = loaded_slots(h["target"], sorted(named)) if named else {}
        if slots is None:
            print(f"{host}: could not read its guests' freezer states, nothing decided")
            continue
        exporter = load("", ssh(h["target"], f"cat {EXPORTER_STATE}") if slots else None)
        due = deploy_due(host, head, a.deploy_state, now) if slots else False
        for name, frozen in sorted(slots.items()):
            agent = named[name]
            pane, status, seq = str(agent["pane_id"]), str(agent.get("agent_status")), agent.get("state_change_seq")
            tail = "" if status == "working" else run(
                ["herdr", "--machine", h["machine"], "pane", "read", pane, "--source", "recent-unwrapped",
                 "--lines", "40"]) or ""
            state = pane_state(status, tail)
            key = f"{host}/{pane}"
            rec = old.get(key) if old.get(key, {}).get("seq") == seq else None
            rec = dict(rec) if rec else {"seq": seq if isinstance(seq, int) else -1, "since": int(now)}
            theirs = exporter.get(pane, {})
            if isinstance(theirs, dict) and theirs.get("seq") == seq and isinstance(theirs.get("since"), int):
                rec["since"] = min(rec["since"], theirs["since"])
            s = Slot(pane=state, seconds=int(now) - rec["since"],
                     pr=pr_of(h["target"], name) if state == Pane.DONE else PR.UNKNOWN, power=power, frozen=frozen,
                     deploy_due=due, prompted=bool(rec.get("prompted")))
            action = decide(s)
            what = (f"{action.value} {host} {name} (pane {pane}, {state.value} {s.seconds} s, pr {s.pr.value}, "
                    f"power {power.value}, frozen {'yes' if frozen else 'no'}, deploy due {'yes' if due else 'no'})")
            if action != Action.NONE and not a.apply:
                print(f"dry run: would {what}")
            elif action != Action.NONE:
                rc = max((subprocess.run(c, check=False).returncode for c in commands(
                    action, h["target"], h["machine"], name, pane)), default=0)
                print(f"{'took' if rc == 0 else f'FAILED (exit {rc})'} {what}")
                failed += rc != 0
                if rc == 0 and action == Action.PROMPT_CONTINUE:
                    rec["prompted"] = 1
            kept[key] = rec
    a.state.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.state.with_name(f".{a.state.name}")
    tmp.write_text(json.dumps(kept))
    tmp.replace(a.state)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="worker-lifecycle")
    p.add_argument("--hosts", required=True)
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--deploy-state", type=pathlib.Path, default=pathlib.Path("/var/lib/deploy"))
    p.add_argument("--repo", required=True)
    p.add_argument("--apply", action="store_true", help="take the actions; without it they are only logged")
    return tick(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
