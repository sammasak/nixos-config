#!/usr/bin/env python3
"""Dispatch a sammasak/herman issue to a free dev slot on acer, from lenovo, with no keypress after it (#1688 gap 1).

Usage: factory-dispatch ISSUE   (`just dispatch ISSUE`)

The factory-loop's dispatch steps (sammasak/skills#265), each done by the piece that already owns it:

1. The issue must be open and labelled ready-for-agent; pool/herman-ISSUE must not exist on GitHub, and no dev slot may
   hold a work dir for herman-ISSUE: a second dispatch of an issue is refused, never run as a second copy.
2. The first dev slot in acer's /etc/worker-assign.json that no Herdr pane runs, whose running generation has
   worker-task-trust (a slot started before #1726 lacks it until it restarts) and that `worker-assign --wait 0` accepts
   gets the task.json: state working, a new Claude session. With no such slot it exits 75 and writes nothing.
3. As the slot user (systemd-run -M): a clone of herman on pool/herman-ISSUE at main's head, and the first HANDOFF.md.
4. The factory-loop step 4 launch on acer's Herdr, with worker-task-trust before claude so no trust dialog opens; once
   claude shows its prompt the brief goes in, and the dispatch succeeds when the agent starts working.

A failure after step 2 leaves the task assigned; the message says so and what is left.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import time
import uuid
from collections.abc import Container
from typing import Any

REPO = "sammasak/herman"
HOST = "acer-swift"
CHECK = "devenv tasks run rust:ci"
LABEL = "ready-for-agent"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"deploy@{HOST}"]
HERDR = ["herdr", "--machine", HOST]
SW = "/run/current-system/sw/bin"
HOME = "/home/lukas"
TRUST = "worker-task-trust"
READY = "bypass permissions on"
DEV = re.compile(r"dev([0-9]+)")
TEMPFAIL = 75
ANY = range(256)

HANDOFF = """# {id}
Issue: {repo}#{issue}  Branch: {branch}  Head: {base}  Pushed: no
## Done
## Next step (one command or one edit)
Read {repo}#{issue} and write its failing test.
## Check command and its last result
{check}: not run yet
## Blocked on / open questions
## Not in git (untracked files that matter)
"""

BRIEF = """You are {slot} on {host}, a factory worker. Task {id} is {repo}#{issue}: read it with \
`gh api repos/{repo}/issues/{issue}`. You are in its clone, ~/work/{id}/repo, on {branch} from main at {short}; \
../task.json and ../HANDOFF.md are the task's own files.
- Run `devenv shell -- true` once before your first commit: a fresh clone has no git hooks.
- Write the failing test first. The check is `{check}`, and the pre-push hook runs it.
- Push {branch}, then open the PR by REST, since gh pr create is refused in a guest: \
`gh api repos/{repo}/pulls -f head={branch} -f base=main -f title=<title> -F body=@<file>`. The body says \
`Closes #{issue}` and ends with the lines `Harness: claude` and `Model: <your model ID>`.
- Reply with the PR and its head sha, then wait: another slot reviews it and the coordinator merges.
- Before any planned stop, fill in ../HANDOFF.md under its headings and post it as a comment on the issue.
- The owner wrote on 22 Dec 2026: "we want claude harness to use subagents and workflows when they implement and \
review etc." Implement independent parts with Opus subagents; a Workflow may run multi-part work. No merge, deploy or \
owner-only step runs in either.
- Once the PR has merged, delete ~/work/{id}/repo and its target dir, never task.json or HANDOFF.md."""


class Failed(Exception):
    """A step failed; the message names it."""


def run(argv: list[str], data: str = "", ok: Container[int] = (0,), timeout: float = 120
        ) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(argv, input=data, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{shlex.join(argv)[:200]}: {e}") from e
    if done.returncode not in ok:
        said = (done.stderr.strip() or done.stdout.strip())[-600:]
        raise Failed(f"{shlex.join(argv)[:200]} exited {done.returncode}: {said}")
    return done


def acer(*commands: list[str], data: str = "", ok: Container[int] = (0,), timeout: float = 120
         ) -> subprocess.CompletedProcess[str]:
    return run([*SSH, " && ".join(shlex.join(c) for c in commands)], data, ok, timeout)


def in_slot(slot: str, *argv: str) -> list[str]:
    return ["sudo", "-n", "systemd-run", "-M", slot, "--uid=lukas", "--wait", "--pipe", "--quiet", f"{SW}/{argv[0]}",
            *argv[1:]]


def herdr(*argv: str, timeout: float = 60) -> dict[str, Any]:
    out = run([*HERDR, *argv], timeout=timeout).stdout
    try:
        result = json.loads(out)["result"]
    except (ValueError, KeyError, TypeError) as e:
        raise Failed(f"herdr {' '.join(argv[:2])} printed no result: {out[:200]!r}") from e
    if not isinstance(result, dict):
        raise Failed(f"herdr {' '.join(argv[:2])} printed no result: {out[:200]!r}")
    return result


def github(path: str) -> Any:
    return json.loads(run(["gh", "api", path]).stdout)


def occupied() -> set[str]:
    slots = set()
    for pane in herdr("pane", "list").get("panes", []):
        procs = herdr("pane", "process-info", "--pane", pane["pane_id"]).get("process_info", {})
        for proc in procs.get("foreground_processes", []):
            argv = proc.get("argv") or []
            if proc.get("name") == "machinectl" and "shell" in argv:
                slots |= {a.removeprefix("lukas@") for a in argv if isinstance(a, str) and a.startswith("lukas@")}
    return slots


def dev_slots(tid: str) -> list[str]:
    try:
        config = json.loads(acer(["cat", "/etc/worker-assign.json"]).stdout)
        state, slots = config["stateDir"], sorted((s for s in config["slots"] if DEV.fullmatch(s)),
                                                  key=lambda s: int(s[3:]))
    except (ValueError, KeyError, TypeError) as e:
        raise Failed(f"{HOST}'s /etc/worker-assign.json is unreadable: {e}") from e
    if not slots:
        raise Failed(f"{HOST} declares no dev slot")
    absent = [w for s in slots for w in ("-a", "!", "-e", f"{state}/{s}/home/work/{tid}")][1:]
    if acer(["sudo", "-n", "test", *absent], ok=(0, 1)).returncode:
        raise Failed(f"a dev slot on {HOST} already holds work/{tid}, or the check could not run: nothing dispatched")
    return slots


def assign(task: dict[str, Any], slots: list[str]) -> str | None:
    busy = occupied()
    for slot in slots:
        if slot in busy:
            print(f"{slot}: a Herdr pane runs it")
            continue
        probe = acer(["sudo", "-n", "systemctl", "start", f"container@{slot}"],
                     in_slot(slot, "test", "-x", f"{SW}/{TRUST}"), ["echo", "usable"], ok=ANY)
        if probe.stdout.split() != ["usable"]:
            print(f"{slot}: not started, or its generation has no {TRUST} (restart container@{slot} while it holds "
                  f"no working task): {probe.stderr.strip()[-200:]}")
            continue
        body = json.dumps({**task, "slot": slot})
        done = acer(["sudo", "-n", "worker-assign", "--wait", "0", slot], data=body, ok=(0, TEMPFAIL))
        if done.returncode == 0:
            return slot
        print(f"{slot}: {done.stderr.strip()}")
    return None


def launch(slot: str, tid: str, session: str, brief: str) -> str:
    pane = herdr("workspace", "create", "--label", slot, "--cwd", HOME, "--no-focus").get("root_pane", {}).get("pane_id")
    if not isinstance(pane, str):
        raise Failed("herdr workspace create named no pane")
    inner = (f"{TRUST} {tid} >/dev/null; and cd {HOME}/work/{tid}/repo; "
             f"and claude --dangerously-skip-permissions --session-id {session}")
    herdr("pane", "run", pane, f"bash -c 'exec -a claude machinectl shell lukas@{slot} {SW}/fish -l -c \"{inner}\"'")
    deadline = time.monotonic() + 60
    while run([*HERDR, "agent", "get", pane], ok=ANY).returncode:
        if time.monotonic() > deadline:
            raise Failed(f"pane {pane} shows no agent 60 s after the launch")
        time.sleep(1)
    run([*HERDR, "agent", "rename", pane, slot], ok=ANY)
    if run([*HERDR, "pane", "wait-output", pane, "--match", READY, "--timeout", "180000"], ok=ANY,
           timeout=200).returncode:
        tail = run([*HERDR, "pane", "read", pane, "--lines", "20"], ok=ANY).stdout.strip()
        raise Failed(f"claude in pane {pane} showed no prompt within 180 s; the pane ends:\n{tail}")
    herdr("agent", "prompt", pane, brief, "--wait", "--until", "working", "--timeout", "60000", timeout=90)
    return pane


def dispatch(issue: int) -> int:
    tid, branch = f"herman-{issue}", f"pool/herman-{issue}"
    found = github(f"repos/{REPO}/issues/{issue}")
    labels = {label.get("name") for label in found.get("labels", []) if isinstance(label, dict)}
    if "pull_request" in found or found.get("state") != "open" or LABEL not in labels:
        raise Failed(f"{REPO}#{issue} is not an open issue labelled {LABEL}: nothing dispatched")
    if any(r.get("ref") == f"refs/heads/{branch}" for r in github(f"repos/{REPO}/git/matching-refs/heads/{branch}")):
        raise Failed(f"{branch} exists on GitHub: {tid} was dispatched before, so resume it instead")
    base = str(github(f"repos/{REPO}/commits/main").get("sha"))
    session = str(uuid.uuid4())
    task = {"schema": 1, "id": tid, "repo": REPO, "issue": issue, "branch": branch, "base": base, "pr": None,
            "check": CHECK, "harness": "claude", "session": session, "host": HOST, "slot": None, "state": "working",
            "paused_reason": None}
    slot = assign(task, dev_slots(tid))
    if slot is None:
        print(f"factory-dispatch: no free dev slot on {HOST}: {tid} not dispatched, nothing written", file=sys.stderr)
        return TEMPFAIL
    fields = {"id": tid, "repo": REPO, "issue": issue, "branch": branch, "base": base, "short": base[:12],
              "check": CHECK, "slot": slot, "host": HOST}
    repo = f"{HOME}/work/{tid}/repo"
    try:
        acer(in_slot(slot, "git", "clone", "-q", f"https://github.com/{REPO}", repo), timeout=900)
        acer(in_slot(slot, "git", "-C", repo, "switch", "-q", "-c", branch, base))
        acer(in_slot(slot, "tee", f"{HOME}/work/{tid}/HANDOFF.md"), data=HANDOFF.format(**fields))
        pane = launch(slot, tid, session, BRIEF.format(**fields))
    except Failed as e:
        raise Failed(f"{e}\n{tid} is assigned to {slot} on {HOST} (task.json working, session {session}); finish it "
                     "from the factory-loop's dispatch steps, since dispatching it again is refused") from e
    print(f"{tid}: {REPO}#{issue} is working in {slot} on {HOST}, Herdr pane {pane}, session {session}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not re.fullmatch(r"[1-9][0-9]{0,6}", argv[1]):
        print("usage: factory-dispatch ISSUE   (a sammasak/herman issue number)", file=sys.stderr)
        return 2
    try:
        return dispatch(int(argv[1]))
    except Failed as e:
        print(f"factory-dispatch: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
