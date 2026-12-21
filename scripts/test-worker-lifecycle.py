"""pkgs/worker-lifecycle: the decision table (every combination of pane state, time in it, PR, clean tree, power
window, freeze and due deploy maps to one action, by the rows below and the never-kill invariants); commands()' exact
argv per action; the power window from fleet.nix's wake and off; the pane state from Herdr's status and tail; and
tick() in-process against fake herdr, ssh, gh, git and systemctl whose every call is logged: a host outside its window
gets no call at all, the window is read again before an action, a dry run makes only allowlisted reads, an --apply run
makes exactly commands()' argv, a pane retires only when its guest repo is clean and a merged PR's headRefOid is its
HEAD, a pane whose state moved since the read or that has no seq gets nothing, and a skipped host keeps its records.
Run: python3 scripts/test-worker-lifecycle.py WORKER_LIFECYCLE_PY"""

import datetime
import importlib.machinery
import importlib.util
import itertools
import json
import os
import pathlib
import sys
import tempfile

from gate_probe import check, finish

loader = importlib.machinery.SourceFileLoader("worker_lifecycle", sys.argv[1])
spec = importlib.util.spec_from_loader("worker_lifecycle", loader)
wl = importlib.util.module_from_spec(spec)
sys.modules["worker_lifecycle"] = wl
loader.exec_module(wl)
P, W, R, A = wl.Pane, wl.Power, wl.PR, wl.Action
H = 3600


def slot(pane, seconds=0, pr=R.UNKNOWN, clean=False, power=W.OPEN, frozen=False, deploy_due=False):
    return wl.Slot(pane=pane, seconds=seconds, pr=pr, clean=clean, power=power, frozen=frozen,
                   deploy_due=deploy_due)


ROWS = [
    ("a closed window is never touched", slot(P.USAGE_LIMIT, power=W.CLOSED), A.NONE),
    ("a closed window is never touched, even when retirable",
     slot(P.DONE, 3 * H, R.MERGED, True, W.CLOSED), A.NONE),
    ("an unknown pane is never acted on", slot(P.UNKNOWN, 9 * H, R.MERGED, True, deploy_due=True), A.NONE),
    ("a working pane is left alone", slot(P.WORKING, 9 * H), A.NONE),
    ("a done pane, merged at its head and clean, retires at 2 h", slot(P.DONE, 2 * H, R.MERGED, True), A.CLOSE_PANE),
    ("a done pane, merged and clean, waits under 2 h", slot(P.DONE, 2 * H - 1, R.MERGED, True), A.NONE),
    ("a done pane with a dirty tree never retires", slot(P.DONE, 9 * H, R.MERGED, False), A.NONE),
    ("a done pane not merged at its head stays", slot(P.DONE, 9 * H, R.OPEN, True), A.NONE),
    ("a done pane with an unknown PR stays", slot(P.DONE, 9 * H, R.UNKNOWN, True), A.NONE),
    ("a frozen guest's done pane is not closed", slot(P.DONE, 9 * H, R.MERGED, True, frozen=True), A.NONE),
    ("a retirable pane retires before a due deploy", slot(P.DONE, 2 * H, R.MERGED, True, deploy_due=True),
     A.CLOSE_PANE),
    ("a usage limit freezes the guest", slot(P.USAGE_LIMIT, 0), A.FREEZE_GUEST),
    ("a frozen usage limit waits for the reset", slot(P.USAGE_LIMIT, 5 * H - 1, frozen=True), A.NONE),
    ("a frozen usage limit thaws at the reset", slot(P.USAGE_LIMIT, 5 * H, frozen=True), A.THAW_GUEST),
    ("a thawed usage limit gets no keys and no second freeze", slot(P.USAGE_LIMIT, 5 * H), A.NONE),
    ("a prompt waits for a human", slot(P.PROMPT, 9 * H), A.NONE),
    ("an idle pane is left alone", slot(P.IDLE, 9 * H), A.NONE),
    ("an operator freeze is never thawed", slot(P.IDLE, 9 * H, frozen=True), A.NONE),
    ("an operator freeze of a prompt is never thawed", slot(P.PROMPT, 9 * H, frozen=True), A.NONE),
    ("a due deploy snapshots and stops an idle guest", slot(P.IDLE, deploy_due=True), A.SNAPSHOT_THEN_STOP),
    ("a due deploy snapshots and stops a usage limit", slot(P.USAGE_LIMIT, deploy_due=True), A.SNAPSHOT_THEN_STOP),
    ("a due deploy snapshots and stops a frozen guest", slot(P.USAGE_LIMIT, frozen=True, deploy_due=True),
     A.SNAPSHOT_THEN_STOP),
    ("a due deploy snapshots and stops a prompt", slot(P.PROMPT, deploy_due=True), A.SNAPSHOT_THEN_STOP),
    ("a due deploy never stops a working pane", slot(P.WORKING, deploy_due=True), A.NONE),
    ("a closing window snapshots and stops a done pane", slot(P.DONE, power=W.CLOSING), A.SNAPSHOT_THEN_STOP),
    ("a closing window never stops a working pane", slot(P.WORKING, power=W.CLOSING), A.NONE),
    ("a frozen working pane is not stopped either", slot(P.WORKING, frozen=True, deploy_due=True), A.NONE),
]
for what, s, want in ROWS:
    got = wl.decide(s)
    check(got == want, f"{what}: {want.value} (got {got.value})")

SECONDS = sorted({0, 1, 2 * H - 1, 2 * H, 5 * H - 1, 5 * H, 9 * H})
everything = [wl.Slot(pane=p, seconds=t, pr=r, clean=c, power=w, frozen=f, deploy_due=d)
              for p, t, r, c, w, f, d in itertools.product(P, SECONDS, R, *[(False, True)], W, *[(False, True)] * 2)]
decided = [(s, wl.decide(s)) for s in everything]
check(len(decided) == len(P) * len(SECONDS) * len(R) * len(W) * 8 and all(isinstance(a, A) for _, a in decided),
      f"every one of the {len(decided)} combinations maps to an action")
check(all(a == A.NONE for s, a in decided if s.power == W.CLOSED), "a closed power window is never acted on")
check(all(a == A.NONE for s, a in decided if s.pane == P.UNKNOWN), "an unknown pane is never acted on")
check(all(a == A.NONE for s, a in decided if s.pane == P.WORKING),
      "a working pane is never closed, frozen or stopped: nothing is killed")
check(all(s.pane == P.DONE and s.pr == R.MERGED and s.clean and not s.frozen and s.seconds >= wl.RETIRE_AFTER
          for s, a in decided if a == A.CLOSE_PANE), "a pane closes only done, merged at its head, clean, unfrozen, 2 h on")
check(all(not s.frozen and s.pane == P.USAGE_LIMIT and s.seconds < wl.RESET_AFTER
          for s, a in decided if a == A.FREEZE_GUEST), "only a running guest at a fresh usage limit is frozen")
check(all(s.frozen and s.pane == P.USAGE_LIMIT and s.seconds >= wl.RESET_AFTER for s, a in decided
          if a == A.THAW_GUEST), "only a guest the policy froze is thawed, and only after the reset")
check(all((s.deploy_due or s.power == W.CLOSING) for s, a in decided if a == A.SNAPSHOT_THEN_STOP),
      "a guest is stopped only for a due deploy or a closing window")
check({a.value for a in A} == {"none", "close-pane", "freeze-guest", "thaw-guest", "snapshot-then-stop"},
      "the actions are none, close-pane, freeze-guest, thaw-guest and snapshot-then-stop: no keys are ever sent")
check({a for _, a in decided} == set(A), "every action is reachable")

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes", "deploy@msi-ms7758"]
msi_host = wl.Host(name="msi-ms7758", target="msi-ms7758", window=None)
SNAP = ("[ \"$(systemctl show -P Type worker-snapshot@dev1.service)\" = oneshot ] && sudo -n systemctl start "
        "worker-snapshot@dev1.service && sudo -n systemctl stop container@dev1.service")
ARGV = {
    A.NONE: None,
    A.FREEZE_GUEST: [*SSH, "sudo -n systemctl freeze container@dev1.service"],
    A.THAW_GUEST: [*SSH, "sudo -n systemctl thaw container@dev1.service"],
    A.SNAPSHOT_THEN_STOP: [*SSH, SNAP],
    A.CLOSE_PANE: ["herdr", "--machine", "msi-ms7758", "pane", "close", "w1:p1"],
}
for action, want in ARGV.items():
    got = wl.command(action, msi_host, "dev1", "w1:p1")
    check(got == want, f"{action.value} runs exactly {want} (got {got})")

weekday = datetime.datetime(2026, 12, 21, 12, 0)
saturday = datetime.datetime(2026, 12, 26, 12, 0)
msi = wl.Window(days=frozenset(range(5)), wake=8 * 60 + 30, off=21 * 60, powers_off=True)
kept_on = wl.Window(days=frozenset(range(5)), wake=8 * 60 + 30, off=21 * 60, powers_off=False)
check(wl.power_at(None, saturday.replace(hour=3)) == W.OPEN, "a host without a window is always open")
check(wl.power_at(msi, weekday) == W.OPEN, "inside the window on a weekday: open")
check(wl.power_at(msi, weekday.replace(hour=8, minute=29)) == W.CLOSED, "before the wake: closed")
check(wl.power_at(msi, weekday.replace(hour=8, minute=30)) == W.OPEN, "at the wake: open")
check(wl.power_at(msi, weekday.replace(hour=20, minute=40)) == W.CLOSING, "20 min before the off: closing")
check(wl.power_at(msi, weekday.replace(hour=20, minute=39)) == W.OPEN, "21 min before the off: open")
check(wl.power_at(msi, weekday.replace(hour=21)) == W.CLOSED, "at the off: closed")
check(wl.power_at(msi, saturday) == W.CLOSED, "a weekend day is outside a Mon-Fri window")
check(wl.power_at(kept_on, weekday.replace(hour=20, minute=50)) == W.OPEN,
      "a host the owner keeps on is never closing: it does not power off")
check(wl.power_at(kept_on, weekday.replace(hour=22)) == W.CLOSED,
      "a host the owner keeps on is still not contacted outside its window")
check(wl.Window.parse({"wake": "Mon-Fri 08:30", "off": "*-*-* 21:00", "powersOff": True}) == msi,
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

FAKE = r'''import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
w = json.load(open(os.environ["WORLD"]))
with open(os.environ["LOG"], "a") as f:
    f.write(json.dumps([name, args]) + "\n")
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
        sys.exit(w.get("rc", 0))
elif name == "ssh":
    target, cmd = args[-2].split("@")[1], args[-1]
    if cmd.startswith("systemctl show -p Id"):
        for slot, frozen in w["slots"].get(target, {}).items():
            print(f"Id=container@{slot}.service\nLoadState=loaded\nFreezerState={'frozen' if frozen else 'running'}\n")
    elif cmd.startswith("cat /var/lib/herdr-metrics/"):
        print(json.dumps(w.get("exporter", {})))
    elif cmd.startswith("sudo -n systemd-run ") and "task.json" in cmd:
        print("\n".join(json.dumps(t) for t in w.get("tasks", [])))
    elif cmd.startswith("sudo -n systemd-run ") and "rev-parse" in cmd:
        print(w.get("git", ""), end="")
    else:
        sys.exit(w.get("rc", 0))
elif name == "gh":
    print(json.dumps(w.get("merged", [])))
elif name == "git":
    print("a" * 40 + "\trefs/heads/main")
elif name == "systemctl":
    print(w.get("next", {}).get(args[-1], ""))
'''
READS = {("herdr", "agent", "list"), ("herdr", "agent", "get"), ("herdr", "pane", "read")}


def read_only(call):
    name, args = call
    if name == "herdr":
        return (name, *args[2:4]) in READS
    if name == "ssh":
        cmd = args[-1]
        return (cmd.startswith(("systemctl show -p Id ", "cat /var/lib/herdr-metrics/state.json"))
                or (cmd.startswith("sudo -n systemd-run ") and "systemctl" not in cmd))
    if name == "gh":
        return args[:2] == ["pr", "list"]
    if name == "git":
        return args[:1] == ["ls-remote"]
    return name == "systemctl" and args[:1] == ["show"]


HEAD = "b" * 40
TASK = {"id": "x-task", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/x-task",
        "base_sha": "c" * 40, "harness": "claude", "session_id": "s-1", "state": "running"}
ACER = {"name": "acer-swift", "target": "acer-swift", "window": None}
MSI = {"name": "msi-ms7758", "target": "msi-ms7758",
       "window": {"wake": "Mon-Fri 08:30", "off": "Mon-Fri 21:00", "powersOff": True}}
NOON = weekday.timestamp()


def agent(pane, status, seq, name="dev1"):
    return {"agent": "claude", "agent_status": status, "name": name, "pane_id": pane, "state_change_seq": seq}


def tick(world, hosts=(ACER,), apply=False, clock=None, state=None):
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        (t / "bin").mkdir()
        for name in ("herdr", "ssh", "gh", "git", "systemctl"):
            exe = t / "bin" / name
            exe.write_text(f"#!{sys.executable}\n{FAKE}")
            exe.chmod(0o755)
        (t / "world.json").write_text(json.dumps(world))
        if state is not None:
            (t / "state.json").write_text(json.dumps(state))
        saved = dict(os.environ)
        os.environ.update(PATH=f"{t / 'bin'}:{saved['PATH']}", WORLD=str(t / "world.json"), LOG=str(t / "log"))
        times = iter(clock or [])
        last = [NOON]

        def now():
            last[0] = next(times, last[0])
            return last[0]
        out = []
        try:
            cfg = wl.Config(hosts=[wl.Host.parse(h) for h in hosts], state=t / "state.json", deploy_state=t / "deploy",
                            repo="git@github.com:sammasak/nixos-config.git", owner="sammasak", apply=apply)
            rc = wl.tick(cfg, now, out.append)
        finally:
            os.environ.clear()
            os.environ.update(saved)
        log = (t / "log").read_text().splitlines() if (t / "log").exists() else []
        kept = json.loads((t / "state.json").read_text()) if (t / "state.json").exists() else {}
        return rc, [json.loads(line) for line in log], "\n".join(out), kept


limit = {"agents": {"acer-swift": [agent("w1:p1", "idle", 7), agent("w2:p1", "working", 3) | {"name": None}],
                    "msi-ms7758": [agent("w9:p1", "idle", 4)]},
         "slots": {"acer-swift": {"dev1": False}, "msi-ms7758": {"dev1": False}}, "tail": LIMIT}

rc, calls, out, kept = tick(limit, hosts=(ACER, MSI), clock=[saturday.timestamp()])
contact = [c for c in calls if c[0] in ("herdr", "ssh", "gh") and "msi-ms7758" in " ".join(c[1])]
check(contact == [], f"a host outside its power window gets no herdr, ssh or gh call ({contact})")
check(any(c[0] == "herdr" and "acer-swift" in c[1] for c in calls), "a host without a window is still read")

rc, calls, out, kept = tick(limit, hosts=(ACER, MSI), clock=[NOON, NOON, NOON, NOON, NOON, NOON, NOON, NOON])
check(rc == 0 and "dry run: would freeze-guest acer-swift dev1 (pane w1:p1, usage_limit" in out,
      f"the dry run logs the freeze it would take ({out[-300:]})")
check(all(read_only(c) for c in calls), f"the dry run makes only allowlisted reads ({[c for c in calls if not read_only(c)]})")
check(not any(c[0] == "herdr" and "w2:p1" in c[1] for c in calls),
      "a host pane without a slot name is not read: it is not a guest")
check(kept.get("acer-swift/w1:p1", {}).get("seq") == 7, "the pane's state clock is kept by its seq")

rc, calls, out, kept = tick(limit, apply=True)
done = [c for c in calls if not read_only(c)]
freeze = wl.command(A.FREEZE_GUEST, wl.Host.parse(ACER), "dev1", "w1:p1")
check(done == [[freeze[0], freeze[1:]]], f"--apply runs exactly command()'s freeze and nothing else ({done})")
check(rc == 0 and "took freeze-guest acer-swift dev1" in out, f"--apply reports the action it took ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"rc": 1}, apply=True)
check(rc == 1 and "FAILED (exit 1) freeze-guest" in out, "a failed action fails the tick and says so")

closing = datetime.datetime(2026, 12, 21, 20, 30).timestamp()
rc, calls, out, kept = tick(limit | {"agents": {"msi-ms7758": limit["agents"]["msi-ms7758"]}}, hosts=(MSI,),
                            apply=True, clock=[closing] * 3 + [datetime.datetime(2026, 12, 21, 21, 1).timestamp()])
check([c for c in calls if not read_only(c)] == [] and "no longer in its power window" in out,
      f"the window is read again before an action: none after the off ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"get": {"w1:p1": agent("w1:p1", "working", 8)}}, apply=True)
check([c for c in calls if not read_only(c)] == [] and "moved since" in out,
      f"a pane whose status or seq moved since the read gets no action ({out[-200:]})")

rc, calls, out, kept = tick(limit | {"agents": {"acer-swift": [agent("w1:p1", "idle", None)]}}, apply=True)
check([c for c in calls if not read_only(c)] == [], "a pane without a state_change_seq has no clock: no freeze")

old = {"msi-ms7758/w9:p1": {"seq": 4, "since": 1}}
rc, calls, out, kept = tick(limit, hosts=(ACER, MSI), clock=[saturday.timestamp()], state=old)
check(kept.get("msi-ms7758/w9:p1") == old["msi-ms7758/w9:p1"], "a host skipped this tick keeps its records")

since = {"acer-swift/w1:p1": {"seq": 7, "since": int(NOON) - 3 * H}}
retire = {"agents": {"acer-swift": [agent("w1:p1", "done", 7)]}, "slots": {"acer-swift": {"dev1": False}},
          "tail": "all done\n> ", "tasks": [TASK], "git": f"{HEAD}\n", "merged": [{"headRefOid": HEAD}]}
close = [wl.command(A.CLOSE_PANE, wl.Host.parse(ACER), "dev1", "w1:p1")]


def mutations(world):
    return [[c[0], *c[1]] for c in tick(world, apply=True, state=since)[1] if not read_only(c)]


check(mutations(retire) == close, f"a done pane merged at its guest HEAD with a clean tree retires ({mutations(retire)})")
check(mutations(retire | {"git": f"{HEAD}\n M README.md\n"}) == [], "a dirty guest tree never retires")
check(mutations(retire | {"merged": [{"headRefOid": "d" * 40}]}) == [],
      "a merged PR whose headRefOid is not the guest HEAD (an unpushed or later head) does not retire")
check(mutations(retire | {"git": ""}) == [], "an unreadable guest HEAD does not retire")
check(mutations(retire | {"tasks": [TASK | {"branch": "pool/other"}]}) == [], "a branch that is not pool/<id> does not retire")
check(mutations(retire | {"tasks": [TASK | {"repo": "someone/else"}]}) == [], "a repo outside the owner does not retire")
check(mutations(retire | {"tasks": [TASK, TASK | {"id": "y"}]}) == [], "two tasks in one slot do not retire")

due = {"next": {"deploy-acer-swift.timer": f"@{int(NOON) + 600}", "deploy-msi-ms7758.timer": f"@{int(NOON) + 900}"},
       "agents": {"acer-swift": [agent("w1:p1", "idle", 7)], "msi-ms7758": [agent("w9:p1", "idle", 4)]},
       "slots": {"acer-swift": {"dev1": False}, "msi-ms7758": {"dev1": False}}, "tail": "> "}
rc, calls, out, kept = tick(due, hosts=(ACER, MSI), apply=True, clock=[NOON] * 20)
stops = [c for c in calls if not read_only(c)]
check(len(stops) == 1 and "deploy@acer-swift" in stops[0][1],
      f"only the earliest due host's guests are snapshotted and stopped: one host at a time ({stops})")

finish()
