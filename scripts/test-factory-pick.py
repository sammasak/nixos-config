"""pkgs/factory-pick against a fake gh and a fake herdr first on PATH, each serving a seeded world and recording its argv:
the dry run prints the plan and changes nothing; --apply swaps the labels, posts `Slot: <host>-<slot>` / `Job: <kind>`
and sends the slot's pane exactly `work on o/r#N` and Enter; triage, ready, review and fix candidates, oldest first,
one item per slot; reason labels, other authors, PRs and non-pool branches are no triage or review candidates; a slot
with a claim and no later `Done:` is busy; a `Done:` is reaped by its `Next:` line, a missing or unknown one left
running; WIP at 2, a missing or stale textfile skip fix and ready; a closed window or no pane skips the slot; a slot
does not grade the PR it claimed last; a PR graded three times is not fixed again; a failing gh or herdr read, or a
failing claim step, takes no further action and exits non-zero.
Run: python3 scripts/test-factory-pick.py FACTORY_PICK"""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from datetime import datetime

from gate_probe import check, finish

NOW = "2026-12-22T12:00:00+00:00"
NOW_TS = 1797940800
ALL = ["triage", "fix", "review", "ready"]
PI = ["triage", "review"]
HEAD = "abcdef0123456789abcdef0123456789abcdef01"
OLD_HEAD = "1234567890abcdef1234567890abcdef12345678"
FAKE = r'''
import json, os, sys
world = json.load(open(os.environ["FP_WORLD"]))
args = sys.argv[1:]
with open(os.environ["FP_LOG"], "a") as f:
    f.write(json.dumps([TOOL, *args]) + "\n")
if any(s in " ".join(args) for s in world.get("fail", {}).get(TOOL, [])):
    print(TOOL + ": stubbed failure", file=sys.stderr)
    sys.exit(1)

def pages(items):
    chunks = [items[i:i + 2] for i in range(0, len(items), 2)] or [[]]
    sys.stdout.write("".join(json.dumps(c) for c in chunks))

if TOOL == "gh":
    method = args[args.index("-X") + 1] if "-X" in args else "GET"
    path = next(a for a in args if a.startswith("repos/"))
    parts = path.split("?")[0].split("/")
    repo = parts[1] + "/" + parts[2]
    if method != "GET":
        print("{}")
    elif parts[3:] == ["issues"]:
        prs = [{**p, "pull_request": {}} for p in world.get("pulls", {}).get(repo, [])]
        pages(world.get("issues", {}).get(repo, []) + prs)
    elif parts[3:] == ["pulls"]:
        pages(world.get("pulls", {}).get(repo, []))
    elif parts[3] == "issues" and parts[5:] == ["comments"]:
        pages(world.get("comments", {}).get(f"{repo}#{parts[4]}", []))
    else:
        sys.exit(2)
else:
    host = args[args.index("--machine") + 1]
    rest = args[args.index("--machine") + 2:]
    h = world["herdr"][host]
    if rest[:2] == ["pane", "list"]:
        print(json.dumps({"id": "cli:pane:list", "result": {"panes": [{"pane_id": p, "workspace_id": p.split(":")[0]}
                                                                    for p in h["procs"]]}}))
    elif rest[:2] == ["pane", "process-info"]:
        pane = rest[rest.index("--pane") + 1]
        print(json.dumps({"id": "cli:pane:process_info", "result": {"type": "pane_process_info", "process_info": {
            "pane_id": pane, "foreground_processes": h["procs"][pane]}}}))
    elif rest[:2] in (["pane", "send-text"], ["pane", "send-keys"]):
        print(json.dumps({"result": {"type": "ok"}}))
    else:
        sys.exit(2)
'''


def load(path):
    loader = importlib.machinery.SourceFileLoader("factory_pick", path)
    spec = importlib.util.spec_from_loader("factory_pick", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["factory_pick"] = mod
    loader.exec_module(mod)
    return mod


def labels(*names):
    return [{"name": n} for n in names]


def issue(n, day, *names, user="sammasak"):
    return {"number": n, "created_at": f"2026-12-{day:02d}T00:00:00Z", "labels": labels(*names), "user": {"login": user}}


def pull(n, day, *names, ref="pool/x", sha=HEAD, user="sammasak"):
    return {**issue(n, day, *names, user=user), "head": {"ref": ref, "sha": sha}}


def comment(i, body, hour=1):
    return {"id": i, "body": body, "created_at": f"2026-12-20T{hour:02d}:00:00Z"}


def proc(slot, name="machinectl", argv0="claude"):
    return [{"argv": [argv0, "shell", f"lukas@{slot}", "/run/current-system/sw/bin/fish", "-l", "-c", "claude"],
             "cmdline": "", "name": name, "pid": 1}]


PANES = {"acer-swift": {"procs": {"w1:p1": proc("dev1"), "w2:p1": proc("pi1", argv0="pi"), "w3:p1": [
    {"argv": ["fish"], "name": "fish", "pid": 2}], "w4:p1": proc("pi2", argv0="pi")}}}


def slot(name, kinds, window=None, host="acer-swift"):
    return {"host": host, "slot": name, "kinds": kinds, "window": window}


def prom(pairs=(), last=NOW_TS, extra=""):
    lines = [f'factory_pr_awaiting_live_timestamp_seconds{{host="{h}",model="m",pr="{p}",repo="{r}",task="none"}} 1'
             for r, p, h in pairs]
    if last is not None:
        lines.append(f"factory_outcomes_last_run_timestamp_seconds {last}")
    return "\n".join(["# HELP x y", *lines, extra]) + "\n"


class Run:
    def __init__(self, rc, out, err, calls):
        self.rc, self.err, self.calls = rc, err, calls
        try:
            self.plan = [json.loads(line) for line in out.splitlines() if line.strip()]
        except ValueError:
            self.plan = [{"unparsable": out}]

    def mutations(self):
        return [c for c in self.calls if (c[0] == "gh" and "-X" in c)
                or (c[0] == "herdr" and ("send-text" in c or "send-keys" in c))]

    def claims(self):
        return [(p["slot"], p["item"], p["job"]) for p in self.plan if p.get("do") == "comment" and p["job"] != "reap"]

    def ghwrites(self):
        out = []
        for c in self.mutations():
            if c[0] == "gh":
                method, path = c[c.index("-X") + 1], next(a for a in c if a.startswith("repos/"))
                fields = [c[i + 1] for i, a in enumerate(c) if a == "-f"]
                out.append((method, path, *fields))
        return out


def run(tmp, world, slots=None, wip=None, args=("--repo", "o/r"), now=NOW):
    w, log = tmp / "world.json", tmp / "calls.jsonl"
    world.setdefault("herdr", PANES)
    w.write_text(json.dumps(world))
    log.write_text("")
    sf = tmp / "slots.json"
    sf.write_text(json.dumps(slots if slots is not None else [slot("dev1", ALL), slot("pi1", PI)]))
    wf = tmp / "factory.prom"
    if wip is False:
        wf.unlink(missing_ok=True)
    else:
        wf.write_text(prom() if wip is None else wip)
    env = {**os.environ, "FP_WORLD": str(w), "FP_LOG": str(log), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
           "TZ": "UTC"}
    r = subprocess.run([sys.executable, EXE, "--slots", str(sf), "--wip-file", str(wf), "--now", now, *args],
                       capture_output=True, text=True, env=env, timeout=60)
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return Run(r.returncode, r.stdout, r.stderr, calls)


def check_window(fp):
    if not callable(getattr(fp, "in_window", None)):
        check(False, "the program defines in_window(slot, now)")
        return
    tue = datetime.fromisoformat("2026-12-22T10:00:00+00:00")
    work = {"days": [0, 1, 2, 3, 4], "start": "08:30", "end": "21:00"}
    got = [fp.in_window({"window": None}, tue), fp.in_window({"window": work}, tue),
           fp.in_window({"window": work}, tue.replace(hour=22)), fp.in_window({"window": work}, tue.replace(hour=8)),
           fp.in_window({"window": {**work, "days": [5, 6]}}, tue)]
    check(got == [True, True, False, False, False],
          f"in_window: null is always open; days, start and end bound it (Tue 10:00 in, 22:00 and 08:00 out, a weekend window shut) ({got})")


def check_dry_and_apply(tmp):
    world = {"issues": {"o/r": [issue(5, 3)]}}
    r = run(tmp, world)
    steps = [(p["do"], p.get("label") or p.get("body") or p.get("text") or p.get("keys")) for p in r.plan]
    want = [("label", "agent:pool-running"), ("comment", "Slot: acer-swift-dev1\nJob: triage"),
            ("send-text", "work on o/r#5"), ("send-keys", "enter")]
    check(r.rc == 0 and steps == want and not r.mutations(),
          f"the dry run (the default) prints the claim's steps as JSON lines and changes nothing (rc {r.rc}, {steps}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, world, args=("--repo", "o/r", "--apply"))
    sends = [c for c in r.mutations() if c[0] == "herdr"]
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/5/labels", "labels[]=agent:pool-running"),
                                          ("POST", "repos/o/r/issues/5/comments", "body=Slot: acer-swift-dev1\nJob: triage")],
          f"--apply adds agent:pool-running, then posts the Slot:/Job: claim (rc {r.rc}, {r.ghwrites()}, {r.err[-300:]})")
    check(sends == [["herdr", "--machine", "acer-swift", "pane", "send-text", "w1:p1", "work on o/r#5"],
                    ["herdr", "--machine", "acer-swift", "pane", "send-keys", "w1:p1", "enter"]]
          and r.mutations()[-2:] == sends,
          f"the slot's pane receives exactly `work on o/r#5`, then Enter, after the claim ({sends})")


def check_selection(tmp):
    world = {"issues": {"o/r": [issue(9, 10), issue(7, 2), issue(8, 5), issue(6, 1, "epic"), issue(4, 1, "needs-owner"),
                                issue(3, 1, user="someone"), issue(2, 1, "agent:pool-hold")]},
             "pulls": {"o/r": [pull(1, 1, ref="feature/x")]}}
    r = run(tmp, world)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#7", "triage"), ("acer-swift-pi1", "o/r#8", "triage")],
          f"triage takes the oldest unlabelled issue per slot, each once; a reason label, another author, an agent:pool-* label, a non-pool PR are skipped ({r.claims()}, {r.err[-300:]})")
    for reason in ["epic", "question", "needs-owner", "needs-decision", "blocked", "tracking"]:
        r = run(tmp, {"issues": {"o/r": [issue(6, 1, reason)]}})
        check(r.rc == 0 and r.claims() == [], f"the reason label {reason} keeps an issue out of triage ({r.claims()})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 2, "agent:pool-ready"), issue(8, 1)]}}, slots=[slot("pi1", PI), slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#8", "triage"), ("acer-swift-dev1", "o/r#7", "ready")],
          f"a Pi slot takes no ready issue; a dev slot takes it ({r.claims()}, {r.err[-300:]})")
    ready = [(p["do"], p["label"]) for p in r.plan if p.get("item") == "o/r#7" and p["do"] in ("label", "unlabel")] if r.rc == 0 else []
    check(ready == [("unlabel", "agent:pool-ready"), ("label", "agent:pool-running")],
          f"a claim removes the item's other agent:pool-* label before adding agent:pool-running ({ready})")
    r = run(tmp, {"issues": {"o/r": [issue(8, 2)]}, "pulls": {"o/r": [pull(11, 3), pull(12, 4, user="someone")]}},
            slots=[slot("dev1", ALL), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#8", "triage"), ("acer-swift-pi1", "o/r#11", "review")],
          f"an ungraded pool/* PR is a review job, oldest first across kinds; another author's PR is none ({r.claims()}, {r.err[-300:]})")


def check_grades(tmp):
    short = HEAD[:7]
    world = {"pulls": {"o/r": [pull(11, 3), pull(12, 4), pull(13, 5), pull(14, 6)]}, "comments": {
        "o/r#11": [comment(1, f"Review\nGrade: 6/10 (head {short})\nEvidence: x")],
        "o/r#12": [comment(1, f"Grade: 9/10 (head {HEAD})")],
        "o/r#13": [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})")],
        "o/r#14": [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})"), comment(2, f"Grade: 6/10 (head {OLD_HEAD[:8]})", 2),
                   comment(3, f"Grade: 7/10 (head {short})", 3)]}}
    r = run(tmp, world, slots=[slot("dev1", ALL), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#11", "fix"), ("acer-swift-pi1", "o/r#13", "review")],
          f"a grade under 9 on the head (7-char prefix) is a fix job, a grade on an old head a review job; 9 on the head and a third round are neither ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {"pulls": {"o/r": [pull(14, 6)]}, "comments": {"o/r#14": world["comments"]["o/r#14"]}},
            slots=[slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [],
          f"a PR with three grade comments, the latest under 9 on its head, is not fixed a fourth time ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {"pulls": {"o/r": [pull(14, 6)]}, "comments": {"o/r#14": world["comments"]["o/r#14"][1:]}},
            slots=[slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#14", "fix")],
          f"two rounds under 9 still get a fix ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {"pulls": {"o/r": [pull(11, 3)]}, "comments": {"o/r#11": [comment(1, f"> Grade: 6/10 (head {short})")]}},
            slots=[slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#11", "review")],
          f"a quoted Grade: line is no grade ({r.claims()})")
    claimed = {"o/r#11": [comment(1, "Slot: acer-swift-pi1\nJob: review"), comment(2, "Done: acer-swift-pi1\nNext: review", 2),
                          comment(3, "Slot: acer-swift-dev1\nJob: fix", 3), comment(4, "Done: acer-swift-dev1\nNext: review", 4)]}
    r = run(tmp, {"pulls": {"o/r": [pull(11, 3)]}, "comments": claimed}, slots=[slot("dev1", ALL), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#11", "review")],
          f"the slot named in the PR's latest Slot: claim does not grade it; a different slot does ({r.claims()}, {r.err[-300:]})")


def check_busy_and_reap(tmp):
    base = [issue(8, 1)]
    running = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), *base]},
               "comments": {"o/r#20": [comment(1, "Done: acer-swift-dev1\nNext: ready"), comment(2, "Slot: acer-swift-dev1\nJob: ready", 2),
                                       comment(3, "Done: acer-swift-pi1\nNext: hold", 3)]}}
    r = run(tmp, running, slots=[slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [] and not any(p["do"] == "unlabel" for p in r.plan),
          f"a slot whose latest claim has no later Done: of its own is busy; an earlier Done: or another slot's does not free it ({r.plan}, {r.err[-300:]})")
    for nxt, add in [("ready", ["agent:pool-ready"]), ("hold", ["agent:pool-hold"]), ("parked", ["agent:pool-parked"]),
                     ("none", []), ("review", [])]:
        world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), *base]},
                 "comments": {"o/r#20": [comment(1, "Slot: acer-swift-dev1\nJob: triage"),
                                         comment(2, f"Done: acer-swift-dev1\nSummary: x\nNext: {nxt}", 2)]}}
        r = run(tmp, world, slots=[slot("dev1", ALL)], args=("--repo", "o/r", "--apply"))
        want = [("DELETE", "repos/o/r/issues/20/labels/agent%3Apool-running")] + [
            ("POST", "repos/o/r/issues/20/labels", f"labels[]={a}") for a in add]
        check(r.rc == 0 and r.ghwrites()[:len(want)] == want and r.claims() == [("acer-swift-dev1", "o/r#8", "triage")],
              f"Next: {nxt} reaps: agent:pool-running off{', ' + add[0] + ' on' if add else ', nothing added'}, and the slot takes a new job ({r.ghwrites()}, {r.claims()}, {r.err[-300:]})")
    for body in ["Done: acer-swift-dev1\nSummary: x", "Done: acer-swift-dev1\nNext: merged"]:
        world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
                 "comments": {"o/r#20": [comment(1, "Slot: acer-swift-dev1"), comment(2, body, 2)]}}
        r = run(tmp, world, slots=[slot("dev1", ALL)], args=("--repo", "o/r", "--apply"))
        check(r.rc == 0 and r.ghwrites() == [] and "o/r#20" in r.err,
              f"a Done: with {'no' if 'Next' not in body else 'an unknown'} Next: line leaves the item running and reports it ({r.ghwrites()}, {r.err[-300:]})")


def check_third_party(tmp):
    other = "someone"
    world = {"issues": {"o/r": [issue(5, 1, user=other), issue(6, 1, "agent:pool-ready", user=other),
                                issue(20, 1, "agent:pool-running", user=other)]},
             "pulls": {"o/r": [pull(11, 1, user=other), pull(12, 1, "agent:pool-running", user=other)]},
             "comments": {"o/r#20": [comment(1, "Slot: acer-swift-dev1"), comment(2, "Done: acer-swift-dev1\nNext: ready", 2)],
                          "o/r#11": [comment(1, f"Grade: 5/10 (head {HEAD[:7]})")],
                          "o/r#12": [comment(1, "Slot: acer-swift-pi1")]}}
    r = run(tmp, world, args=("--repo", "o/r", "--apply"))
    read = [c for c in r.calls if c[0] == "gh" and any("/comments" in a for a in c)]
    check(r.rc == 0 and r.plan == [] and r.ghwrites() == [] and not r.mutations() and not read,
          f"third-party items (an unlabelled and a ready issue, a pool/* PR, a running issue with a Done: and a running PR) are ignored: no plan line, no gh write, no comment read ({r.plan}, {r.mutations()}, {read}, {r.err[-300:]})")
    world["issues"]["o/r"].append(issue(8, 2))
    r = run(tmp, world, slots=[slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#8", "triage")],
          f"a third-party running PR's claim does not make its slot busy ({r.claims()}, {r.err[-300:]})")


def check_wip(tmp):
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2)]},
             "pulls": {"o/r": [pull(11, 3)]}, "comments": {"o/r#11": [comment(1, f"Grade: 5/10 (head {HEAD[:7]})")]}}
    slots = [slot("dev1", ALL), slot("dev2", ALL)]
    PANES["acer-swift"]["procs"]["w5:p1"] = proc("dev2")
    cases = [("at 2", prom([("nixos-config", "1", "acer-swift"), ("nixos-config", "2", "black-pi")])),
             ("missing", False), ("stale", prom(last=NOW_TS - 21 * 60)), ("without its last-run time", prom(last=None)),
             ("unparsable", "factory_pr_awaiting_live_timestamp_seconds{host=\"a\" 1\nfactory_outcomes_last_run_timestamp_seconds x\n")]
    for what, wip in cases:
        r = run(tmp, world, slots=slots, wip=wip)
        check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#8", "triage")],
              f"WIP {what}: fix and ready are skipped, triage still runs ({r.claims()}, {r.err[-300:]})")
    one = prom([("nixos-config", "1", "acer-swift"), ("nixos-config", "1", "black-pi"), ("skills", "2", "")],
               last=NOW_TS - 19 * 60)
    r = run(tmp, world, slots=slots, wip=one)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#7", "ready"), ("acer-swift-dev2", "o/r#8", "triage")],
          f"WIP 1 (one PR on two hosts, a series without a host uncounted, a 19-minute-old run): ready is picked ({r.claims()}, {r.err[-300:]})")
    del PANES["acer-swift"]["procs"]["w5:p1"]


def check_skips(tmp):
    world = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}
    shut = {"days": [5, 6], "start": "08:30", "end": "21:00"}
    r = run(tmp, world, slots=[slot("dev1", ALL, window=shut), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#7", "triage")],
          f"a slot outside its window is skipped ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1", ALL, window=shut, host="msi-ms7758")])
    check(r.rc == 0 and r.claims() == [] and not any("msi-ms7758" in c for c in r.calls),
          f"a host whose slots are all outside their window is never contacted ({[c for c in r.calls if c[0] == 'herdr']})")
    r = run(tmp, world, slots=[slot("dev3", ALL), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#7", "triage")] and "dev3" in r.err,
          f"a slot with no pane running machinectl shell lukas@<slot> is skipped and reported ({r.claims()}, {r.err[-300:]})")
    procs = {"w1:p1": proc("dev1", name="ssh", argv0="ssh"), "w2:p1": [{"argv": ["machinectl", "list"], "name": "machinectl", "pid": 3}]}
    r = run(tmp, {**world, "herdr": {"acer-swift": {"procs": procs}}}, slots=[slot("dev1", ALL)])
    check(r.rc == 0 and r.claims() == [], f"a pane whose foreground is not machinectl shell is no slot pane ({r.claims()})")


def check_failures(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(8, 2)]},
             "comments": {"o/r#20": [comment(1, "Slot: acer-swift-dev1"), comment(2, "Done: acer-swift-dev1\nNext: ready", 2)]}}
    two = ("--repo", "o/r", "--repo", "o/s", "--apply")
    for tool, needle, what in [("gh", "o/s/pulls", "a second repository's PR list"), ("gh", "issues/20/comments", "a comment read"),
                               ("herdr", "pane list", "herdr's pane list"), ("herdr", "process-info", "a pane's process info")]:
        r = run(tmp, {**world, "fail": {tool: [needle]}}, slots=[slot("dev1", ALL)], args=two)
        check(r.rc != 0 and not r.mutations() and "factory-pick" in r.err,
              f"a failing {what} ({tool}) exits non-zero with a stderr line and takes no action, not even the reap ({r.rc}, {r.mutations()}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(8, 2), issue(9, 3)]}, "fail": {"gh": ["body=Slot: acer-swift-dev1"]}},
            args=("--repo", "o/r", "--apply"))
    check(r.rc != 0 and not [c for c in r.mutations() if c[0] == "herdr"] and len(r.ghwrites()) == 2,
          f"a failing claim step stops the pass: no pane prompt and no next slot's claim ({r.rc}, {r.mutations()})")
    r = run(tmp, {"issues": {"o/r": [issue(8, 2)]}}, args=())
    check(r.rc != 0 and not r.calls, f"no --repo is an error before any call ({r.rc}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(8, 2)]}}, slots=[slot("dev1", ["triage", "deploy"])])
    check(r.rc != 0 and not r.mutations(), f"a slot with an unknown kind fails the pass ({r.rc}, {r.err[-200:]})")


def check_pagination(tmp):
    comments = [comment(i, "noise", 1) for i in range(1, 6)] + [comment(9, "Slot: acer-swift-dev1", 9)]
    world = {"issues": {"o/r": [issue(n, n - 20) for n in range(30, 34)] + [issue(20, 1, "agent:pool-running")]},
             "comments": {"o/r#20": comments}}
    r = run(tmp, world, slots=[slot("dev1", ALL), slot("pi1", PI)])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#30", "triage")],
          f"every page is read: a claim on the third page of comments keeps dev1 busy, issues on later pages are seen ({r.claims()}, {r.err[-300:]})")


def main():
    global EXE
    EXE = sys.argv[1]
    os.environ["TZ"] = "UTC"
    time.tzset()
    fp = load(EXE)
    check_window(fp)
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        (tmp / "bin").mkdir()
        for tool in ("gh", "herdr"):
            f = tmp / "bin" / tool
            f.write_text(f"#!{sys.executable} -IS\nTOOL = {tool!r}\n" + FAKE)
            f.chmod(0o755)
        check_dry_and_apply(tmp)
        check_selection(tmp)
        check_grades(tmp)
        check_busy_and_reap(tmp)
        check_third_party(tmp)
        check_wip(tmp)
        check_skips(tmp)
        check_failures(tmp)
        check_pagination(tmp)
    finish()


if __name__ == "__main__":
    main()
