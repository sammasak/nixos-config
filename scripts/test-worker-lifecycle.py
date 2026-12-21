"""pkgs/worker-lifecycle, observe and freeze/thaw only (#1693 scope cut): the decision table per pane and the never-kill
invariants; a guest-level action only when every pane of the guest agrees; command()'s exact argv; the power window;
the pane state from Herdr's status and tail; the typed Record parse; and tick() in-process against fake herdr and ssh
whose every call is logged and held to an exact-argv allowlist: the window is read before every remote call, reads
included, a working sibling pane blocks a freeze, the act re-reads every pane, a seq change restarts a pane's clock,
the exporter's earlier start counts only at the same seq, and task.json is observed against the skills#257 contract.
Run: python3 scripts/test-worker-lifecycle.py WORKER_LIFECYCLE_PY"""

import datetime
import importlib.machinery
import importlib.util
import itertools
import json
import os
import pathlib
import shlex
import sys
import tempfile

from gate_probe import check, finish

loader = importlib.machinery.SourceFileLoader("worker_lifecycle", sys.argv[1])
spec = importlib.util.spec_from_loader("worker_lifecycle", loader)
wl = importlib.util.module_from_spec(spec)
sys.modules["worker_lifecycle"] = wl
loader.exec_module(wl)
P, W, A = wl.Pane, wl.Power, wl.Action
H = 3600


def slot(pane, seconds=0, power=W.OPEN, frozen=False):
    return wl.Slot(pane=pane, seconds=seconds, power=power, frozen=frozen)


ROWS = [
    ("a closed window is never touched", slot(P.USAGE_LIMIT, power=W.CLOSED), A.NONE),
    ("a closed window never thaws either", slot(P.USAGE_LIMIT, 9 * H, W.CLOSED, True), A.NONE),
    ("an unknown pane is never acted on", slot(P.UNKNOWN, 9 * H, frozen=True), A.NONE),
    ("a working pane is left alone", slot(P.WORKING, 9 * H), A.NONE),
    ("a usage limit freezes the guest", slot(P.USAGE_LIMIT, 0), A.FREEZE_GUEST),
    ("a frozen usage limit waits for the reset", slot(P.USAGE_LIMIT, 5 * H - 1, frozen=True), A.NONE),
    ("a frozen usage limit thaws at the reset", slot(P.USAGE_LIMIT, 5 * H, frozen=True), A.THAW_GUEST),
    ("a thawed usage limit gets no keys and no second freeze", slot(P.USAGE_LIMIT, 5 * H), A.NONE),
    ("a prompt waits for a human", slot(P.PROMPT, 9 * H), A.NONE),
    ("an idle pane is left alone", slot(P.IDLE, 9 * H), A.NONE),
    ("a done pane is left alone", slot(P.DONE, 9 * H), A.NONE),
    ("an operator freeze is never thawed", slot(P.IDLE, 9 * H, frozen=True), A.NONE),
    ("an operator freeze of a prompt is never thawed", slot(P.PROMPT, 9 * H, frozen=True), A.NONE),
]
for what, s, want in ROWS:
    got = wl.decide(s)
    check(got == want, f"{what}: {want.value} (got {got.value})")

SECONDS = sorted({0, 1, 5 * H - 1, 5 * H, 9 * H})
everything = [wl.Slot(pane=p, seconds=t, power=w, frozen=f)
              for p, t, w, f in itertools.product(P, SECONDS, W, (False, True))]
decided = [(s, wl.decide(s)) for s in everything]
check(all(a == A.NONE for s, a in decided if s.power == W.CLOSED), "a closed power window is never acted on")
check(all(a == A.NONE for s, a in decided if s.pane in (P.UNKNOWN, P.WORKING)),
      "a working or unknown pane is never frozen or thawed: nothing is killed")
check(all(not s.frozen and s.pane == P.USAGE_LIMIT and s.seconds < wl.RESET_AFTER
          for s, a in decided if a == A.FREEZE_GUEST), "only a running guest at a fresh usage limit is frozen")
check(all(s.frozen and s.pane == P.USAGE_LIMIT and s.seconds >= wl.RESET_AFTER for s, a in decided
          if a == A.THAW_GUEST), "only a guest the policy froze is thawed, and only after the reset")
check({a.value for a in A} == {"none", "freeze-guest", "thaw-guest"},
      "the actions are none, freeze-guest and thaw-guest: no stop, no close, no keys")

GUEST_ROWS = [
    ("one pane at a usage limit freezes its guest", [A.FREEZE_GUEST], A.FREEZE_GUEST),
    ("two panes at a usage limit freeze the guest once", [A.FREEZE_GUEST, A.FREEZE_GUEST], A.FREEZE_GUEST),
    ("a sibling pane that is working (none) blocks the freeze", [A.FREEZE_GUEST, A.NONE], A.NONE),
    ("panes that disagree get nothing", [A.FREEZE_GUEST, A.THAW_GUEST], A.NONE),
    ("a guest with no pane gets nothing", [], A.NONE),
]
for what, actions, want in GUEST_ROWS:
    got = wl.guest_action(actions)
    check(got == want, f"{what}: {want.value} (got {got.value})")

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes"]
check(wl.command(A.FREEZE_GUEST, wl.Host(name="msi-ms7758", target="msi-ms7758", window=None), "dev1")
      == [*SSH, "deploy@msi-ms7758", "sudo -n systemctl freeze container@dev1.service"], "freeze runs exactly one argv")
check(wl.command(A.THAW_GUEST, wl.Host(name="msi-ms7758", target="msi-ms7758", window=None), "dev1")
      == [*SSH, "deploy@msi-ms7758", "sudo -n systemctl thaw container@dev1.service"], "thaw runs exactly one argv")
check(wl.command(A.NONE, wl.Host(name="msi-ms7758", target="msi-ms7758", window=None), "dev1") is None,
      "no action runs nothing")

weekday = datetime.datetime(2026, 12, 21, 12, 0)
saturday = datetime.datetime(2026, 12, 26, 12, 0)
msi = wl.Window(days=frozenset(range(5)), wake=8 * 60 + 30, off=21 * 60)
check(wl.power_at(None, saturday.replace(hour=3)) == W.OPEN, "a host without a window is always open")
check(wl.power_at(msi, weekday) == W.OPEN, "inside the window on a weekday: open")
check(wl.power_at(msi, weekday.replace(hour=8, minute=29)) == W.CLOSED, "before the wake: closed")
check(wl.power_at(msi, weekday.replace(hour=8, minute=30)) == W.OPEN, "at the wake: open")
check(wl.power_at(msi, weekday.replace(hour=20, minute=59)) == W.OPEN, "a minute before the off: open")
check(wl.power_at(msi, weekday.replace(hour=21)) == W.CLOSED, "at the off: closed")
check(wl.power_at(msi, saturday) == W.CLOSED, "a weekend day is outside a Mon-Fri window")
check(wl.Window.parse({"wake": "Mon-Fri 08:30", "off": "*-*-* 21:00"}) == msi,
      "fleet.nix's wake and off specs parse; the wake's days are the window's days")

LIMIT = "Claude usage limit reached. Your limit will reset at 5pm (Europe/Stockholm).\n\n> "
check(wl.pane_state("working", LIMIT) == P.WORKING, "a working pane is working, whatever its text")
check(wl.pane_state("idle", LIMIT) == P.USAGE_LIMIT, "an idle pane under the limit dialog is at a usage limit")
check(wl.pane_state("blocked", LIMIT) == P.USAGE_LIMIT, "a blocked pane under the limit text is at a usage limit")
check(wl.pane_state("blocked", "Do you want to proceed?\n 1. Yes") == P.PROMPT, "another block is a prompt")
check(wl.pane_state("done", "all done\n> ") == P.DONE, "done is done")
check(wl.pane_state("idle", "> ") == P.IDLE, "idle is idle")
check(wl.pane_state("mystery", "") == P.UNKNOWN, "a status Herdr never documented is unknown")
check(wl.pane_state("done", "\n".join([LIMIT] + ["x"] * 20)) == P.DONE, "only the last 15 lines are read")

R = wl.Record
check(wl.parse_records('{"a": {"seq": 1, "since": 5}, "b": {"seq": 2, "since": "x"}, "c": {"seq": true, "since": 1},'
                       ' "d": [], "e": {"seq": 3}}') == {"a": R(seq=1, since=5)},
      "parse_records keeps only well-typed records and drops the rest")
check(wl.parse_records("not json") == {} and wl.parse_records(None) == {} and wl.parse_records("[1]") == {},
      "parse_records of no file, bad JSON or a non-object is empty")

TASK = {"schema": 1, "id": "x-task", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/x-task",
        "base": "c" * 40, "pr": None, "check": "worker-lifecycle", "harness": "claude",
        "session": "0b6a7c3e-1f2d-4e5a-9b8c-7d6e5f4a3b2c", "host": "acer-swift", "slot": "dev1", "state": "working",
        "paused_reason": None}
check(wl.Task.parse(TASK) == wl.Task(id="x-task", state="working"), "a skills#257 task.json parses")
for what, bad in [("an unknown state", TASK | {"state": "running"}), ("a branch other than pool/<id>",
                  TASK | {"branch": "pool/other"}), ("a bad id", TASK | {"id": "X Y", "branch": "pool/X Y"}),
                  ("a missing field", {k: v for k, v in TASK.items() if k != "paused_reason"}),
                  ("an extra field", TASK | {"base_sha": "c" * 40}), ("schema 2", TASK | {"schema": 2})]:
    check(wl.Task.parse(bad) is None, f"{what} is not a task")

TASKS = "for f in ~/work/*/task.json; do tr -d '\\n' < \"$f\"; echo; done"
FAKE = r'''import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
w = json.load(open(os.environ["WORLD"]))
with open(os.environ["LOG"], "a") as f:
    f.write(json.dumps([name, *args]) + "\n")
if name == "herdr":
    machine, sub = args[1], args[2:]
    agents = w["agents"].get(machine, [])
    if sub[:2] == ["agent", "list"]:
        print(json.dumps({"result": {"agents": agents}}))
    elif sub[:2] == ["agent", "get"]:
        got = w.get("get", {}).get(sub[2]) or next(a for a in agents if a["pane_id"] == sub[2])
        print(json.dumps({"result": {"agent": got}}))
    elif sub[:2] == ["pane", "read"]:
        print(w["tail"])
    else:
        sys.exit(97)
elif name == "ssh":
    target, cmd = args[-2].split("@")[1], args[-1]
    if cmd.startswith("systemctl show -p Id -p LoadState -p FreezerState "):
        for slot, frozen in w["slots"].get(target, {}).items():
            print(f"Id=container@{slot}.service\nLoadState=loaded\nFreezerState={'frozen' if frozen else 'running'}\n")
    elif cmd == "cat /var/lib/herdr-metrics/state.json":
        print(json.dumps(w.get("exporter", {})))
    elif "task.json" in cmd:
        print("\n".join(json.dumps(t) for t in w.get("tasks", [])))
    else:
        sys.exit(w.get("rc", 0))
else:
    sys.exit(98)
'''


def reads(host, guests, panes):
    """Every read a tick may make of host: the exact argv, no prefix."""
    target = f"deploy@{host}"
    out = [["herdr", "--machine", host, "agent", "list"],
           [*SSH, target, "systemctl show -p Id -p LoadState -p FreezerState "
            + " ".join(f"container@{g}.service" for g in sorted(guests))],
           [*SSH, target, "cat /var/lib/herdr-metrics/state.json"]]
    for g in guests:
        out.append([*SSH, target, f"sudo -n systemd-run -q --wait --pipe -M {g} --uid=lukas "
                    f"--setenv=PATH=/run/current-system/sw/bin /run/current-system/sw/bin/bash -c {shlex.quote(TASKS)}"])
    for p in panes:
        out += [["herdr", "--machine", host, "agent", "get", p],
                ["herdr", "--machine", host, "pane", "read", p, "--source", "recent-unwrapped", "--lines", "40"]]
    return out


def actions(host, guest):
    return [[*SSH, f"deploy@{host}", f"sudo -n systemctl {verb} container@{guest}.service"] for verb in ("freeze", "thaw")]


ACER = {"name": "acer-swift", "target": "acer-swift", "window": None}
MSI = {"name": "msi-ms7758", "target": "msi-ms7758", "window": {"wake": "Mon-Fri 08:30", "off": "Mon-Fri 21:00"}}
ALLOWED = (reads("acer-swift", ["dev1"], ["w1:p1", "w2:p1"]) + reads("msi-ms7758", ["dev1"], ["w9:p1"])
           + actions("acer-swift", "dev1") + actions("msi-ms7758", "dev1"))
MUTATING = actions("acer-swift", "dev1") + actions("msi-ms7758", "dev1")
NOON = weekday.timestamp()


def agent(pane, status, seq, name="dev1"):
    return {"agent": "claude", "agent_status": status, "name": name, "pane_id": pane, "state_change_seq": seq}


def tick(world, hosts=(ACER,), apply=False, clock=None, state=None):
    """One tick against the fakes; clock(calls so far) gives now. Returns rc, calls, log text and the kept state."""
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        (t / "bin").mkdir()
        for name in ("herdr", "ssh", "gh", "git", "systemctl", "sudo", "systemd-run"):
            exe = t / "bin" / name
            exe.write_text(f"#!{sys.executable}\n{FAKE}")
            exe.chmod(0o755)
        (t / "world.json").write_text(json.dumps(world))
        if state is not None:
            (t / "state.json").write_text(json.dumps(state))
        log_file = t / "log"
        saved = dict(os.environ)
        os.environ.update(PATH=f"{t / 'bin'}:{saved['PATH']}", WORLD=str(t / "world.json"), LOG=str(log_file))

        def now():
            made = len(log_file.read_text().splitlines()) if log_file.exists() else 0
            return clock(made) if clock else NOON
        out = []
        try:
            cfg = wl.Config(hosts=[wl.Host.parse(h) for h in hosts], state=t / "state.json", apply=apply)
            rc = wl.tick(cfg, now, out.append)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        calls = [json.loads(line) for line in log_file.read_text().splitlines()] if log_file.exists() else []
        kept = json.loads((t / "state.json").read_text()) if (t / "state.json").exists() else {}
        return rc, calls, "\n".join(out), kept


def outside(calls, allowed=ALLOWED):
    return [c for c in calls if c not in allowed]


limit = {"agents": {"acer-swift": [agent("w1:p1", "idle", 7), agent("w5:p1", "working", 3) | {"name": None}],
                    "msi-ms7758": [agent("w9:p1", "idle", 4)]},
         "slots": {"acer-swift": {"dev1": False}, "msi-ms7758": {"dev1": False}}, "tail": LIMIT, "tasks": [TASK]}

rc, calls, out, kept = tick(limit, hosts=(ACER, MSI), clock=lambda _: saturday.timestamp())
contact = [c for c in calls if "msi-ms7758" in " ".join(c)]
check(contact == [], f"a host outside its power window gets no call at all ({contact})")
check(["herdr", "--machine", "acer-swift", "agent", "list"] in calls, "a host without a window is still read")

rc, calls, out, kept = tick(limit, hosts=(ACER, MSI))
check(rc == 0 and "dry run: would freeze-guest acer-swift dev1 (panes w1:p1 usage_limit" in out,
      f"the dry run logs the freeze it would take ({out[-300:]})")
check(outside(calls, ALLOWED) == [] and not any(c in MUTATING for c in calls),
      f"the dry run makes only the exact allowlisted reads ({outside(calls)})")
check(not any("w5:p1" in c for c in calls), "a host pane without a slot name is not read: it is not a guest")
check("task x-task working" in out, f"the slot's skills#257 task.json is observed ({out[-300:]})")
check(kept.get("acer-swift/w1:p1") == {"seq": 7, "since": int(NOON)}, f"the pane's clock is kept by its seq ({kept})")

open_calls = len(tick(limit, hosts=(MSI,), apply=True)[1])
crossed = []
for n in range(open_calls):
    calls = tick(limit, hosts=(MSI,), apply=True,
                 clock=lambda made, n=n: NOON if made < n else datetime.datetime(2026, 12, 21, 21, 1).timestamp())[1]
    if len(calls) > n:
        crossed.append((n, calls[n]))
check(open_calls >= 5 and crossed == [],
      f"the window is read before every remote call, reads included: none after 21:00 ({crossed})")

rc, calls, out, kept = tick(limit, apply=True)
check(outside(calls) == [] and [c for c in calls if c in MUTATING] == [actions("acer-swift", "dev1")[0]],
      f"--apply runs exactly the freeze and only allowlisted reads ({outside(calls)}, {calls})")
check(rc == 0 and "took freeze-guest acer-swift dev1" in out, f"--apply reports the action it took ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"rc": 1}, apply=True)
check(rc == 1 and "FAILED (exit 1) freeze-guest" in out, "a failed action fails the tick and says so")

two = limit | {"agents": {"acer-swift": [agent("w1:p1", "idle", 7), agent("w2:p1", "working", 2)]}}
rc, calls, out, kept = tick(two, apply=True)
check([c for c in calls if c in MUTATING] == [] and outside(calls) == [],
      f"a guest with a working pane is never frozen, though its other pane is at a usage limit ({out[-300:]})")
check(set(kept) == {"acer-swift/w1:p1", "acer-swift/w2:p1"}, f"one record per pane, not per guest name ({kept})")

both = limit | {"agents": {"acer-swift": [agent("w1:p1", "idle", 7), agent("w2:p1", "blocked", 2)]}}
rc, calls, out, kept = tick(both, apply=True)
check([c for c in calls if c in MUTATING] == [actions("acer-swift", "dev1")[0]],
      f"a guest whose every pane is at the limit is frozen once ({[c for c in calls if c in MUTATING]})")

rc, calls, out, kept = tick(both | {"get": {"w2:p1": agent("w2:p1", "working", 3)}}, apply=True)
check([c for c in calls if c in MUTATING] == [] and "moved since" in out,
      f"the act re-reads every pane of the guest: a sibling that moved stops the freeze ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"get": {"w1:p1": agent("w1:p1", "working", 8)}}, apply=True)
check([c for c in calls if c in MUTATING] == [] and "moved since" in out,
      f"a pane whose status or seq moved since the read gets no action ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"agents": {"acer-swift": [agent("w1:p1", "idle", None)]}}, apply=True)
check([c for c in calls if c in MUTATING] == [], "a pane without a state_change_seq has no clock: no freeze")

old = {"msi-ms7758/w9:p1": {"seq": 4, "since": 1}}
rc, calls, out, kept = tick(limit, hosts=(ACER, MSI), clock=lambda _: saturday.timestamp(), state=old)
check(kept.get("msi-ms7758/w9:p1") == old["msi-ms7758/w9:p1"], "a host skipped this tick keeps its records")

frozen = limit | {"slots": {"acer-swift": {"dev1": True}}}
rc, calls, out, kept = tick(frozen, apply=True, state={"acer-swift/w1:p1": {"seq": 7, "since": int(NOON) - 5 * H}})
check([c for c in calls if c in MUTATING] == [actions("acer-swift", "dev1")[1]],
      f"a guest frozen at a usage limit is thawed 5 h after the limit began ({out[-200:]})")
rc, calls, out, kept = tick(frozen, apply=True, state={"acer-swift/w1:p1": {"seq": 6, "since": int(NOON) - 5 * H}})
check([c for c in calls if c in MUTATING] == [] and kept["acer-swift/w1:p1"] == {"seq": 7, "since": int(NOON)},
      f"a new seq restarts the pane's clock: the old start does not count ({kept})")

rc, calls, out, kept = tick(limit, state={"acer-swift/w1:p1": {"seq": 7, "since": "x"}})
check(rc == 0 and kept["acer-swift/w1:p1"] == {"seq": 7, "since": int(NOON)},
      f"a malformed record is dropped, not a crash ({rc}, {kept})")

earlier = int(NOON) - 2 * H
rc, calls, out, kept = tick(limit | {"exporter": {"w1:p1": {"seq": 7, "since": earlier}}})
check(kept["acer-swift/w1:p1"] == {"seq": 7, "since": earlier},
      f"herdr-metrics' earlier start of the same seq is the pane's start ({kept})")
rc, calls, out, kept = tick(limit | {"exporter": {"w1:p1": {"seq": 6, "since": earlier}}})
check(kept["acer-swift/w1:p1"] == {"seq": 7, "since": int(NOON)},
      f"herdr-metrics' start of another seq does not count ({kept})")
rc, calls, out, kept = tick(limit | {"exporter": {"w1:p1": {"seq": 7, "since": int(NOON) + 60}}},
                            state={"acer-swift/w1:p1": {"seq": 7, "since": earlier}})
check(kept["acer-swift/w1:p1"] == {"seq": 7, "since": earlier}, f"the earlier of the two starts is kept ({kept})")

for what, tasks in [("a task in a pre-#257 shape", [TASK | {"state": "running"}]), ("two tasks", [TASK, TASK]),
                    ("no task", [])]:
    rc, calls, out, kept = tick(limit | {"tasks": tasks})
    check("task unknown" in out and "task x-task" not in out, f"{what} is observed as unknown ({out[-200:]})")

finish()
