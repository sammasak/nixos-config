"""pkgs/worker-lifecycle: the decision table (every combination of pane state, time in it, PR, power window, freeze,
deploy due and an earlier prompt maps to one action, by the rows below and the never-kill invariants), the power
window from fleet.nix's wake and off, the pane state from Herdr's status and tail, and one dry run against fake
herdr, ssh, gh, git and systemctl that logs a freeze and runs no mutating command.
Run: python3 scripts/test-worker-lifecycle.py WORKER_LIFECYCLE_PY"""

import datetime
import importlib.machinery
import importlib.util
import itertools
import json
import os
import pathlib
import subprocess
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


def slot(pane, seconds=0, pr=R.UNKNOWN, power=W.OPEN, frozen=False, deploy_due=False, prompted=False):
    return wl.Slot(pane=pane, seconds=seconds, pr=pr, power=power, frozen=frozen, deploy_due=deploy_due,
                   prompted=prompted)


ROWS = [
    ("a closed window is never touched", slot(P.USAGE_LIMIT, power=W.CLOSED), A.NONE),
    ("a closed window is never touched, even when retirable", slot(P.DONE, 3 * H, R.MERGED, W.CLOSED), A.NONE),
    ("an unknown pane is never acted on", slot(P.UNKNOWN, 9 * H, R.MERGED, deploy_due=True), A.NONE),
    ("a working pane is left alone", slot(P.WORKING, 9 * H), A.NONE),
    ("a done pane with a merged PR retires at 2 h", slot(P.DONE, 2 * H, R.MERGED), A.CLOSE_PANE),
    ("a done pane with a merged PR waits under 2 h", slot(P.DONE, 2 * H - 1, R.MERGED), A.NONE),
    ("a done pane with an open PR stays", slot(P.DONE, 9 * H, R.OPEN), A.NONE),
    ("a done pane with an unknown PR stays", slot(P.DONE, 9 * H, R.UNKNOWN), A.NONE),
    ("a frozen guest's done pane is not closed", slot(P.DONE, 9 * H, R.MERGED, frozen=True), A.NONE),
    ("a retirable pane retires before a due deploy", slot(P.DONE, 2 * H, R.MERGED, deploy_due=True), A.CLOSE_PANE),
    ("a usage limit freezes the guest", slot(P.USAGE_LIMIT, 0), A.FREEZE_GUEST),
    ("a frozen usage limit waits for the reset", slot(P.USAGE_LIMIT, 5 * H - 1, frozen=True), A.NONE),
    ("a frozen usage limit thaws at the reset", slot(P.USAGE_LIMIT, 5 * H, frozen=True), A.THAW_GUEST),
    ("a thawed usage limit gets one continue", slot(P.USAGE_LIMIT, 5 * H), A.PROMPT_CONTINUE),
    ("a usage limit already prompted gets no second", slot(P.USAGE_LIMIT, 6 * H, prompted=True), A.NONE),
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
everything = [wl.Slot(pane=p, seconds=t, pr=r, power=w, frozen=f, deploy_due=d, prompted=q)
              for p, t, r, w, f, d, q in itertools.product(P, SECONDS, R, W, *[(False, True)] * 3)]
decided = [(s, wl.decide(s)) for s in everything]
check(len(decided) == len(P) * len(SECONDS) * len(R) * len(W) * 8 and all(isinstance(a, A) for _, a in decided),
      f"every one of the {len(decided)} combinations maps to an action")
check(all(a == A.NONE for s, a in decided if s.power == W.CLOSED), "a closed power window is never acted on")
check(all(a == A.NONE for s, a in decided if s.pane == P.UNKNOWN), "an unknown pane is never acted on")
check(all(a in (A.NONE,) for s, a in decided if s.pane == P.WORKING),
      "a working pane is never closed, frozen, stopped or prompted: nothing is killed")
check(all(s.pane == P.DONE and s.pr == R.MERGED and not s.frozen and s.seconds >= wl.RETIRE_AFTER
          for s, a in decided if a == A.CLOSE_PANE), "a pane closes only done, merged, unfrozen and 2 h on")
check(all(not s.frozen and s.pane == P.USAGE_LIMIT for s, a in decided if a == A.FREEZE_GUEST),
      "only a running guest at a usage limit is frozen")
check(all(s.frozen and s.pane == P.USAGE_LIMIT and s.seconds >= wl.RESET_AFTER for s, a in decided
          if a == A.THAW_GUEST), "only a guest the policy froze is thawed, and only after the reset")
check(all(not s.frozen and not s.prompted and s.pane == P.USAGE_LIMIT for s, a in decided
          if a == A.PROMPT_CONTINUE), "a continue goes once, only to a running pane at a usage limit")
check(all((s.deploy_due or s.power == W.CLOSING) for s, a in decided if a == A.SNAPSHOT_THEN_STOP),
      "a guest is stopped only for a due deploy or a closing window")
check({a for _, a in decided} == set(A), "every action is reachable")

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
    if args[2:4] == ["agent", "list"]:
        print(json.dumps({"result": {"agents": w["agents"]}}))
    elif args[2:4] == ["pane", "read"]:
        print(w["tail"])
elif name == "ssh":
    cmd = args[-1]
    if "systemctl show" in cmd:
        print("Id=container@dev1.service\nLoadState=loaded\nFreezerState=running\n")
    elif "task.json" in cmd:
        print(json.dumps({"schema": 1, "branch": "pool/x", "repo": "sammasak/nixos-config", "state": "working"}))
elif name == "gh":
    print("[]")
elif name == "git":
    print("a" * 40 + "\trefs/heads/main")
elif name == "systemctl":
    print("@" + str(2 ** 31))
'''
with tempfile.TemporaryDirectory() as tmp:
    t = pathlib.Path(tmp)
    (t / "bin").mkdir()
    for name in ("herdr", "ssh", "gh", "git", "systemctl"):
        exe = t / "bin" / name
        exe.write_text(f"#!{sys.executable}\n{FAKE}")
        exe.chmod(0o755)
    (t / "world.json").write_text(json.dumps({
        "agents": [{"agent": "claude", "agent_status": "idle", "name": "dev1", "pane_id": "w1:p1",
                    "state_change_seq": 7},
                   {"agent": "claude", "agent_status": "working", "pane_id": "w2:p1", "state_change_seq": 3}],
        "tail": LIMIT}))
    hosts = {"acer-swift": {"target": "acer-swift", "machine": "acer-swift", "window": None}}
    env = {**os.environ, "PATH": f"{t / 'bin'}:{os.environ['PATH']}", "WORLD": str(t / "world.json"),
           "LOG": str(t / "log")}
    out = subprocess.run([sys.executable, sys.argv[1], "--hosts", json.dumps(hosts), "--state", str(t / "state.json"),
                          "--deploy-state", str(t / "deploy"), "--repo", "git@github.com:sammasak/nixos-config.git"],
                         env=env, capture_output=True, text=True, check=False)
    calls = [json.loads(line) for line in (t / "log").read_text().splitlines()]
    mutating = [c for c in calls if any(w in " ".join(c[1]) for w in ("freeze", "thaw", "close", "send-", "stop"))]
    check(out.returncode == 0, f"the dry run exits 0 (rc {out.returncode}: {out.stderr.strip()[-300:]})")
    check("dry run: would freeze-guest acer-swift dev1 (pane w1:p1, usage_limit" in out.stdout,
          f"the dry run logs the freeze it would take ({out.stdout.strip()[-300:]})")
    check(mutating == [], f"the dry run runs no mutating command ({mutating})")
    check(not any(c[0] == "herdr" and "w2:p1" in c[1] for c in calls),
          "a host pane without a slot name is not read: it is not a guest")
    state = json.loads((t / "state.json").read_text())
    check(state.get("acer-swift/w1:p1", {}).get("seq") == 7, "the pane's state clock is kept by its seq")

finish()
