"""pkgs/factory-pick against a fake gh and a fake herdr first on PATH, each serving a seeded world and recording its argv.
Every tick is derived from the open sammasak items, their sammasak comments and the hosts' panes: triage, implement,
review and fix jobs, Pi slots first, oldest first; links, stop labels, in-flight claims and your own PR; parking after
three rounds; the claim's comment, label swap and launch line; the reap's /exit; WIP by day and night; per-host and
per-write failures. With a second argument, lenovo's factory-pick ExecStart, it also checks the unit.
Run: python3 scripts/test-factory-pick.py FACTORY_PICK [EXECSTART_FILE]"""

import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile

from gate_probe import check, finish

NOW = "2026-12-22T12:00:00+00:00"
NOW_TS = 1797940800
NIGHT = "21:00-08:30"
ALL = ["triage", "implement", "review", "fix"]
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

def pages(items, query):
    if "state=open" in query:
        items = [i for i in items if i.get("state", "open") == "open"]
    print(json.dumps(items if "--paginate" in args else items[:2]))

if TOOL == "gh":
    method = args[args.index("-X") + 1] if "-X" in args else "GET"
    path = next(a for a in args if a.startswith("repos/"))
    route, _, query = path.partition("?")
    parts = route.split("/")
    repo = parts[1] + "/" + parts[2]
    if method != "GET":
        print("{}")
    elif parts[3:] == ["issues"]:
        prs = [{**p, "pull_request": {}} for p in world.get("pulls", {}).get(repo, [])]
        pages(world.get("issues", {}).get(repo, []) + prs, query)
    elif parts[3:] == ["pulls"]:
        pages(world.get("pulls", {}).get(repo, []), query)
    elif parts[3] == "issues" and parts[5:] == ["comments"]:
        pages(world.get("comments", {}).get(f"{repo}#{parts[4]}", []), query)
    else:
        sys.exit(2)
else:
    host = args[args.index("--machine") + 1]
    rest = args[args.index("--machine") + 2:]
    h = world["herdr"][host]
    if isinstance(h, str):
        print(h)
    elif rest[:2] == ["pane", "list"]:
        print(json.dumps({"id": "cli:pane:list", "result": {"panes": [{"pane_id": p, "workspace_id": p.split(":")[0]}
                                                                    for p in h["procs"]]}}))
    elif rest[:2] == ["workspace", "list"]:
        print(json.dumps({"id": "cli:workspace:list", "result": {"type": "workspace_list", "workspaces": [
            {"workspace_id": w, "label": label} for w, label in h["spaces"].items()]}}))
    elif rest[:2] == ["pane", "process-info"]:
        pane = rest[rest.index("--pane") + 1]
        print(json.dumps({"id": "cli:pane:process_info", "result": {"type": "pane_process_info", "process_info": {
            "pane_id": pane, "foreground_processes": h["procs"][pane]}}}))
    elif rest[:2] == ["workspace", "create"]:
        print(json.dumps({"result": {"workspace": {"workspace_id": "w9"}, "tab": {"tab_id": "w9:t1"},
                                     "root_pane": {"pane_id": "w9:p1"}}}))
    elif rest[:2] == ["pane", "run"]:
        print(json.dumps({"result": {"type": "ok"}}))
    else:
        sys.exit(2)
'''


def issue(n, day, *names, user="sammasak", state="open", body=""):
    return {"number": n, "created_at": f"2026-12-{day:02d}T00:00:00Z", "labels": [{"name": x} for x in names],
            "user": {"login": user}, "state": state, "body": body}


def pull(n, day, *names, ref="pool/r-20", sha=HEAD, user="sammasak", body=""):
    return {**issue(n, day, *names, user=user, body=body), "head": {"ref": ref, "sha": sha}}


def comment(i, body, user="sammasak"):
    return {"id": i, "body": body, "user": {"login": user}}


def claim(i, sid, job, head=None):
    return comment(i, f"Slot: acer-swift-{sid}\nJob: {job}" + (f"\nHead: {head}" if head else ""))


SHELL = [{"argv": ["fish"], "name": "fish", "pid": 2}]


def proc(slot, name="machinectl", argv0="claude", verb="shell"):
    return [{"argv": [argv0, verb, f"lukas@{slot}", "/run/current-system/sw/bin/fish", "-l", "-c", "x"],
             "name": name, "pid": 1}]


def herdr(**busy):
    procs = {"w1:p1": SHELL, "w2:p1": SHELL, "w3:p1": SHELL}
    procs.update({pane: proc(slot) for slot, pane in busy.items()})
    return {"procs": procs, "spaces": {"w1": "dev1", "w2": "pi1", "w3": "dev2"}}


def slot(name, kinds=None, host="acer-swift"):
    return {"host": host, "slot": name, "kinds": kinds or (PI if name.startswith("pi") else ALL)}


def prom(pairs=(), last=NOW_TS):
    lines = ["# HELP factory_pr_awaiting_live_timestamp_seconds x",
             "# TYPE factory_pr_awaiting_live_timestamp_seconds gauge"]
    lines += [f'factory_pr_awaiting_live_timestamp_seconds{{host="{h}",model="m",pr="{p}",repo="{r}",task="none"}} 1'
              for r, p, h in pairs]
    lines += ['factory_pr_live_timestamp_seconds{host="acer-swift",model="m",pr="90",repo="x",task="none"} 1',
              'factory_pr_deployed_timestamp_seconds{host="acer-swift",model="m",pr="91",repo="x",task="none"} 1',
              'factory_pr_awaiting_live_timestamp_seconds{model="m",pr="92",repo="x",task="none"} 1']
    if last is not None:
        lines += ["# TYPE factory_outcomes_last_run_timestamp_seconds gauge",
                  f"factory_outcomes_last_run_timestamp_seconds {last}"]
    return "\n".join(lines) + "\n"


class Run:
    def __init__(self, rc, out, err, calls):
        self.rc, self.err, self.calls = rc, err, calls
        try:
            self.plan = [json.loads(line) for line in out.splitlines() if line.strip()]
        except ValueError:
            self.plan = [{"unparsable": out}]

    def mutations(self):
        return [c for c in self.calls if (c[0] == "gh" and "-X" in c)
                or (c[0] == "herdr" and ("run" in c or "create" in c))]

    def claims(self):
        return [(p["slot"], p["item"], p["job"]) for p in self.plan if p.get("do") == "comment"]

    def ghwrites(self):
        out = []
        for c in self.mutations():
            if c[0] == "gh":
                method, path = c[c.index("-X") + 1], next(a for a in c if a.startswith("repos/"))
                out.append((method, path, *[c[i + 1] for i, a in enumerate(c) if a == "-f"]))
        return out

    def herdrwrites(self):
        return [c[1:] for c in self.mutations() if c[0] == "herdr"]

    def comment_reads(self):
        return [c for c in self.calls if c[0] == "gh" and "-X" not in c and any("/comments" in a for a in c)]


def run(tmp, world, slots=None, wip=None, args=("--repo", "o/r"), now=NOW, argv=None):
    w, log = tmp / "world.json", tmp / "calls.jsonl"
    world.setdefault("herdr", {"acer-swift": herdr()})
    w.write_text(json.dumps(world))
    log.write_text("")
    sf = tmp / "slots.json"
    sf.write_text(json.dumps(slots if slots is not None else [slot("dev1"), slot("pi1")]))
    wf = tmp / "factory.prom"
    if wip is False:
        wf.unlink(missing_ok=True)
    else:
        wf.write_text(prom() if wip is None else wip)
    env = {**os.environ, "FP_WORLD": str(w), "FP_LOG": str(log), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
           "TZ": "UTC"}
    argv = argv or [sys.executable, EXE, "--slots", str(sf), "--wip-file", str(wf), "--night", NIGHT, "--now", now,
                    *args]
    r = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60)
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return Run(r.returncode, r.stdout, r.stderr, calls)


def launch(sid, repo, n, m, agent="claude", start=True):
    cmd = "claude --dangerously-skip-permissions" if agent == "claude" else "pi --model homelab/local"
    root = "set -l root (worker-start \\$argv[1] \\$argv[2]); and cd -- \\$root; and " if start else ""
    return (f"bash -c 'exec -a {agent} machinectl shell lukas@{sid} /run/current-system/sw/bin/fish -l -c "
            f"\"{root}exec {cmd} \\$argv[3]\" \"$@\"' bash {repo} {n} 'work on {repo}#{m}'")


APPLY = ("--repo", "o/r", "--apply")


def check_modes(tmp):
    world = {"issues": {"o/r": [issue(5, 3)]}}
    for args in [("--repo", "o/r"), ("--repo", "o/r", "--dry-run")]:
        r = run(tmp, world, slots=[slot("dev1")], args=args)
        check(r.rc == 0 and [p["do"] for p in r.plan] == ["comment", "launch"] and not r.mutations(),
              f"{args[2:] or 'the default'} is a dry run: it prints the claim's steps and changes nothing "
              f"(rc {r.rc}, {r.plan}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, world, args=("--repo", "o/r", "--dry-run", "--apply"))
    check(r.rc != 0 and not r.calls, f"--dry-run with --apply is refused before any call ({r.rc})")
    for args in [(), ("--repo", "o/r;rm")]:
        r = run(tmp, world, args=args)
        check(r.rc != 0 and not r.calls, f"--repo {args[1:] or 'missing'} is refused before any call ({r.rc})")


def check_claims(tmp):
    r = run(tmp, {"issues": {"o/r": [issue(5, 3)]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/5/comments", "body=Slot: acer-swift-dev1\nJob: triage")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 5, 5, start=False)]],
          f"triage: the Slot:/Job: comment, then the slot workspace's pane runs a fresh session with no worker-start "
          f"({r.ghwrites()}, {r.herdrwrites()}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 3, "agent:pool-ready", "size:s", "risk:low")]}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/7/comments", "body=Slot: acer-swift-dev1\nJob: implement"),
                                         ("POST", "repos/o/r/issues/7/labels", "labels[]=agent:pool-running"),
                                         ("DELETE", "repos/o/r/issues/7/labels/agent%3Apool-ready")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 7, 7)]]
          and [c[0] for c in r.mutations()] == ["gh", "herdr", "gh", "gh"],
          f"implement: comment, launch with worker-start, then add agent:pool-running before removing agent:pool-ready "
          f"and nothing else ({r.mutations()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
             "comments": {"o/r#21": [comment(1, f"Grade: 6/10 (head {HEAD[:7]})")]}}
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/21/comments",
                                          f"body=Slot: acer-swift-dev1\nJob: fix\nHead: {HEAD}")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 20, 21)]],
          f"fix: the claim names the head, the checkout is the linked issue's, the prompt the PR "
          f"({r.ghwrites()}, {r.herdrwrites()}, {r.err[-300:]})")
    world["comments"] = {}
    r = run(tmp, world, slots=[slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w2:p1",
                                             launch("pi1", "o/r", 20, 21, agent="pi")]],
          f"a Pi slot launches pi on homelab/local ({r.herdrwrites()}, {r.err[-300:]})")
    world["herdr"] = {"acer-swift": {**herdr(), "spaces": {}}}
    r = run(tmp, world, slots=[slot("pi1")], args=APPLY)
    check(r.rc == 0 and [c[:4] for c in r.herdrwrites()] == [["--machine", "acer-swift", "workspace", "create"],
                                                             ["--machine", "acer-swift", "pane", "run"]]
          and r.herdrwrites()[0][4:] == ["--label", "pi1", "--cwd", "/home/lukas", "--no-focus"]
          and r.herdrwrites()[1][4] == "w9:p1",
          f"with no workspace labelled after the slot, one is created and its root pane runs the session ({r.herdrwrites()})")
    world["herdr"] = {"acer-swift": {**herdr(), "procs": {**herdr()["procs"], "w2:p1": [
        {"argv": ["claude"], "name": "claude", "pid": 4}]}}}
    r = run(tmp, world, slots=[slot("pi1")], args=APPLY)
    check(r.rc == 0 and not r.mutations() and "pi1" in r.err,
          f"a slot workspace whose pane runs something other than a shell is not typed into ({r.mutations()}, {r.err[-200:]})")


def check_selection(tmp):
    world = {"issues": {"o/r": [issue(9, 3, "agent:pool-ready"), issue(8, 2), issue(7, 1), issue(6, 1, state="closed")]}}
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#7", "triage"), ("acer-swift-dev1", "o/r#8", "triage")],
          f"Pi slots fill first, each takes the oldest open job its kinds allow ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2)]}}
    r = run(tmp, world, slots=[slot("pi1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#8", "triage")],
          f"a Pi slot takes no implement job even when it is the oldest ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#8", "triage"), ("acer-swift-dev1", "o/r#7", "implement")],
          f"a dev slot takes it ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/s": [issue(3, 1)], "o/r": [issue(4, 1), issue(2, 1)]}}
    r = run(tmp, world, slots=[slot("pi1"), slot("dev1"), slot("dev2")], args=("--repo", "o/s", "--repo", "o/r"),
            wip=prom())
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#2", "triage"), ("acer-swift-dev1", "o/r#4", "triage"),
                                       ("acer-swift-dev2", "o/s#3", "triage")],
          f"equal ages are ordered by repository, then number ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(n, 10 + n) for n in range(1, 6)]},
             "comments": {"o/r#5": [comment(1, "x"), comment(2, "x"), claim(3, "dev1", "triage")]}}
    world["issues"]["o/r"].reverse()
    r = run(tmp, world, slots=[slot("pi1")], wip=prom())
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#1", "triage")],
          f"every page of issues is read: the oldest, on the last page, is taken ({r.claims()}, {r.err[-300:]})")
    world["herdr"] = {"acer-swift": herdr(dev1="w1:p1")}
    world["issues"]["o/r"] = [issue(5, 1), issue(6, 2)]
    r = run(tmp, world, slots=[slot("pi1"), slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#6", "triage")],
          f"every page of comments is read: a claim on the second page keeps the item in flight ({r.claims()}, {r.err[-300:]})")


def check_stops(tmp):
    stops = ["agent:pool-hold", "agent:pool-parked", "epic", "question", "needs-owner", "blocked", "tracking",
             "duplicate", "wontfix"]
    r = run(tmp, {"issues": {"o/r": [issue(n, 1, lb) for n, lb in enumerate(stops, 1)]
                             + [issue(n, 2, lb, "agent:pool-ready") for n, lb in enumerate(stops, 11)]}})
    check(r.rc == 0 and r.claims() == [], f"an issue with any stop label is neither triaged nor implemented ({r.claims()})")
    r = run(tmp, {"issues": {"o/r": [issue(5, 1, "needs-decision")]}}, slots=[slot("pi1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#5", "triage")],
          f"needs-decision is no stop label ({r.claims()})")
    prs = [pull(21, 1, "agent:pool-hold", ref="pool/r-20"), pull(22, 1, "agent:pool-parked", ref="pool/r-20"),
           pull(23, 1, "needs-owner", ref="pool/r-20"), pull(24, 1, ref="pool/r-30")]
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(30, 1, "agent:pool-running", "blocked")]},
             "pulls": {"o/r": prs},
             "comments": {f"o/r#{n}": [comment(1, f"Grade: 5/10 (head {HEAD[:7]})")] for n in (21, 22)}}
    r = run(tmp, world)
    check(r.rc == 0 and r.claims() == [] and not [p for p in r.plan if p.get("label") == "agent:pool-parked"],
          f"a PR with a hold, parked or reason label, or whose issue has one, is no review or fix job ({r.plan})")


def check_links(tmp):
    prs = [pull(31, 1, ref="pool/x"), pull(32, 1, ref="pool/factory-pick"), pull(33, 1, ref="pool/nixpkgs-2026-W52"),
           pull(34, 1, ref="pool/r-99", body="Closes #98"), pull(35, 1, ref="pool/r-40"),
           pull(36, 1, ref="pool/r-41", body="Closes #42")]
    world = {"issues": {"o/r": [issue(40, 1, user="someone"), issue(41, 1, "agent:pool-running", state="closed"),
                                issue(42, 1, "agent:pool-running", user="github-actions[bot]")]},
             "pulls": {"o/r": prs}}
    r = run(tmp, world)
    check(r.rc == 0 and r.claims() == [],
          f"a PR not linked to an open sammasak issue (pool/x, pool/factory-pick, pool/nixpkgs-*, a closed or foreign "
          f"issue) is no job ({r.claims()}, {r.err[-300:]})")
    for ref, body in [("pool/r-20", ""), ("feature/y", "Fixes #20"), ("feature/y", "x\ncloses #20\n"),
                      ("feature/y", "Resolves #20"), ("feature/y", "REFS #20")]:
        r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
                      "pulls": {"o/r": [pull(21, 2, ref=ref, body=body)]}}, slots=[slot("pi1")])
        check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#21", "review")],
              f"a PR on {ref} with body {body!r} is linked and reviewed ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-ready"), issue(25, 1)]},
             "pulls": {"o/r": [pull(21, 3, ref="feature/y", body="Closes #20"), pull(26, 4, ref="pool/r-25")]},
             "comments": {"o/r#21": [comment(1, f"Grade: 9/10 (head {HEAD})")]}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#26", "review")],
          f"an issue with a linked open PR is no triage or implement job ({r.claims()}, {r.err[-300:]})")


def check_two_ticks(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-ready")]}}
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#20", "implement")],
          f"tick 1: dev1 implements #20 ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement")]}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.plan == [] and not r.mutations(), f"tick 2: #20 is in flight, nothing to do ({r.plan})")
    world["pulls"] = {"o/r": [pull(21, 2, ref="pool/r-20", body="Closes #20")]}
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", "/exit"]],
          f"tick 3: the PR is open, dev1 is reaped, and the PR waits while dev1 still runs ({r.plan}, {r.herdrwrites()})")
    world["herdr"] = {"acer-swift": herdr()}
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#21", "review")],
          f"tick 4: the PR is reviewed by another slot, and #20 is not triaged or implemented again ({r.claims()})")
    world["comments"]["o/r#21"] = [comment(2, f"Grade: 9/10 (head {HEAD})")]
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [], f"tick 5: graded 9 on its head, nothing is planned ({r.claims()})")


def check_own_pr(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement")]}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [], f"the slot whose only claim is the issue's implement claim does not review the PR ({r.claims()})")
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", "review")], f"another slot does ({r.claims()})")
    world["comments"] = {"o/r#21": [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:7]})"), claim(2, "dev2", "fix", OLD_HEAD)]}
    r = run(tmp, world, slots=[slot("dev2"), slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#21", "review")],
          f"nor does the slot that fixed it ({r.claims()})")


def check_grades(tmp):
    def one(comments, slots=None):
        return run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                         "comments": {"o/r#21": comments}}, slots=slots or [slot("dev1")])
    for comments, want, what in [
            ([comment(1, f"Grade: 9/10 (head {HEAD[:7]})")], [], "9/10 on the head is no job"),
            ([comment(1, f"Grade: 10/10 (head {HEAD})")], [], "10/10 on the head is no job"),
            ([comment(1, f"Review\nGrade: 8/10 (head {HEAD[:7]})\nEvidence: x")], [("acer-swift-dev1", "o/r#21", "fix")],
             "8/10 on the head in round 1 is a fix"),
            ([comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})")], [("acer-swift-dev1", "o/r#21", "review")],
             "a grade on an old head is a review"),
            ([comment(1, f"> Grade: 6/10 (head {HEAD[:7]})")], [("acer-swift-dev1", "o/r#21", "review")],
             "a quoted grade is no grade"),
            ([comment(1, f"Grade: {'9' * 5000}/10 (head {HEAD[:7]})")], [("acer-swift-dev1", "o/r#21", "review")],
             "an oversized grade is no grade"),
            ([comment(1, f"Grade: 3/10 (head {HEAD[:7]})", user="stranger")], [("acer-swift-dev1", "o/r#21", "review")],
             "a stranger's grade is ignored"),
            ([comment(1, f"Grade: 9/10 (head {HEAD[:7]})"), comment(2, f"Grade: 4/10 (head {HEAD[:7]})", user="stranger")], [],
             "a stranger's later grade is ignored"),
            ([comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})"), comment(2, f"Grade: 7/10 (head {HEAD[:7]})")],
             [("acer-swift-dev1", "o/r#21", "fix")], "round 2 under 9 is still a fix")]:
        r = one(comments)
        check(r.rc == 0 and r.claims() == want and not [p for p in r.plan if p["do"] == "label"],
              f"{what} ({r.claims()}, {r.err[-300:]})")
    three = [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})"), comment(2, f"Grade: 6/10 (head {OLD_HEAD[:8]})"),
             comment(3, f"Grade: 7/10 (head {HEAD[:7]})")]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                  "comments": {"o/r#21": three}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [("POST", "repos/o/r/issues/21/labels", "labels[]=agent:pool-parked")]
          and not r.herdrwrites() and "o/r#21" in r.err,
          f"round 3 under 9 parks the PR, logged, with no claim and no fix again ({r.ghwrites()}, {r.err[-200:]})")


def check_third_party(tmp):
    bots = ["sammasak-bot", "github-actions[bot]"]
    world = {"issues": {"o/r": [issue(5, 1, "size:s", "risk:low", user=bots[0]),
                                issue(6, 1, "size:s", "risk:low", "agent:pool-ready", user=bots[1])]},
             "pulls": {"o/r": [pull(7, 1, ref="pool/r-5", body="Closes #5", user=bots[0])]}}
    r = run(tmp, world, args=APPLY)
    check(r.rc == 0 and r.plan == [] and not r.mutations() and not r.comment_reads(),
          f"bot-authored items with size:/risk: labels, one ready, and their pool/* PR: no plan, no write, no comment "
          f"read ({r.plan}, {r.mutations()}, {r.comment_reads()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(8, 1)]}, "comments": {"o/r#8": [claim(1, "dev1", "triage") | {"user": {"login": "x"}}]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, world, slots=[slot("pi1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#8", "triage")],
          f"a stranger's Slot: claim naming a busy slot does not put the item in flight ({r.claims()})")


def check_busy(tmp):
    world = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}
    for procs, want, what in [
            (proc("dev1"), [("acer-swift-pi1", "o/r#7", "triage")], "a pane running machinectl shell lukas@dev1 makes dev1 busy"),
            (proc("dev10"), [("acer-swift-pi1", "o/r#7", "triage"), ("acer-swift-dev1", "o/r#8", "triage")],
             "lukas@dev10 is not dev1"),
            (proc("dev1", verb="login"), [("acer-swift-pi1", "o/r#7", "triage"), ("acer-swift-dev1", "o/r#8", "triage")],
             "machinectl login is no slot session"),
            (proc("dev1", name="ssh", argv0="ssh"), [("acer-swift-pi1", "o/r#7", "triage"), ("acer-swift-dev1", "o/r#8", "triage")],
             "an ssh process is no slot session")]:
        h = herdr()
        h["procs"]["w5:p1"] = procs
        r = run(tmp, {**world, "herdr": {"acer-swift": h}})
        check(r.rc == 0 and r.claims() == want, f"{what} ({r.claims()}, {r.err[-300:]})")
    h = herdr(dev1="w1:p1")
    h["procs"]["w5:p1"] = proc("dev1")
    r = run(tmp, {**world, "herdr": {"acer-swift": h}})
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#7", "triage")], f"two panes on dev1 keep it busy ({r.claims()})")


def check_reap(tmp):
    pr = [pull(21, 2, body="Closes #20")]
    cases = [
        ("triage, labelled", {"issues": {"o/r": [issue(20, 1, "agent:pool-ready")]}, "comments": {"o/r#20": [claim(5, "dev1", "triage")]}}),
        ("triage, wontfix", {"issues": {"o/r": [issue(20, 1, "wontfix")]}, "comments": {"o/r#20": [claim(5, "dev1", "triage")]}}),
        ("triage, a Triage: comment", {"issues": {"o/r": [issue(20, 1)]},
                                       "comments": {"o/r#20": [claim(5, "dev1", "triage"), comment(6, "Triage: needs a split")]}}),
        ("implement, a linked PR", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": pr},
                                    "comments": {"o/r#20": [claim(5, "dev1", "implement")]}}),
        ("implement, a stop label", {"issues": {"o/r": [issue(20, 1, "agent:pool-running", "needs-owner")]},
                                     "comments": {"o/r#20": [claim(5, "dev1", "implement")]}}),
        ("review, a grade", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": pr},
                             "comments": {"o/r#21": [claim(5, "dev1", "review"), comment(6, f"Grade: 9/10 (head {HEAD})")]}}),
        ("fix, a new head", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": pr},
                             "comments": {"o/r#21": [comment(4, f"Grade: 5/10 (head {OLD_HEAD[:7]})"), claim(5, "dev1", "fix", OLD_HEAD)]}})]
    for what, world in cases:
        world["issues"]["o/r"].append(issue(40, 9, "agent:pool-running"))
        world["comments"]["o/r#40"] = [claim(7, "dev2", "implement")]
        world["herdr"] = {"acer-swift": herdr(dev1="w1:p1", dev2="w3:p1")}
        r = run(tmp, world, slots=[slot("dev1"), slot("dev2")], args=APPLY)
        check(r.rc == 0 and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", "/exit"]],
              f"reap on {what}: /exit goes to dev1's pane only ({r.herdrwrites()}, {r.err[-300:]})")
    unfinished = [
        ("triage", {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": [comment(4, "Triage: old"), claim(5, "dev1", "triage")]}}),
        ("implement", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "comments": {"o/r#20": [claim(5, "dev1", "implement")]}}),
        ("review", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": pr},
                    "comments": {"o/r#21": [comment(4, f"Grade: 5/10 (head {HEAD})"), claim(5, "dev1", "review"),
                                            comment(6, f"Grade: 9/10 (head {HEAD})", user="stranger")]}}),
        ("fix", {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": pr},
                 "comments": {"o/r#21": [claim(5, "dev1", "fix", HEAD)]}}),
        ("an older finished claim", {"issues": {"o/r": [issue(20, 1, "agent:pool-ready"), issue(22, 1, "agent:pool-running")]},
                                     "comments": {"o/r#20": [claim(5, "dev1", "triage")], "o/r#22": [claim(6, "dev1", "implement")]}})]
    for what, world in unfinished:
        world["herdr"] = {"acer-swift": herdr(dev1="w1:p1")}
        r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.mutations(), f"no reap for an unfinished {what} ({r.mutations()}, {r.err[-300:]})")


def check_wip(tmp):
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2)]}}
    slots = [slot("dev1"), slot("dev2")]
    one = prom([("nixos-config", "1", "acer-swift"), ("nixos-config", "1", "black-pi")], last=NOW_TS - 19 * 60)
    two = prom([("nixos-config", "1", "acer-swift"), ("nixos-config", "2", "black-pi")])
    limited = [("acer-swift-dev1", "o/r#8", "triage")]
    picked = [("acer-swift-dev1", "o/r#7", "implement"), ("acer-swift-dev2", "o/r#8", "triage")]
    for what, wip, now, want in [
            ("1 by day (one PR on two hosts, series without a host or of another name uncounted)", one, NOW, picked),
            ("2 by day", two, NOW, limited),
            ("1 at 23:00", prom([("x", "1", "a")], last=NOW_TS + 11 * 3600), "2026-12-22T23:00:00+00:00", limited),
            ("1 at 07:00, the night wrapping past midnight", prom([("x", "1", "a")], last=NOW_TS - 5 * 3600),
             "2026-12-22T07:00:00+00:00", limited),
            ("0 at 07:00", prom(last=NOW_TS - 5 * 3600), "2026-12-22T07:00:00+00:00", picked),
            ("missing", False, NOW, limited), ("stale", prom(last=NOW_TS - 21 * 60), NOW, limited),
            ("without a last run", prom(last=None), NOW, limited), ("with a NaN last run", prom(last="NaN"), NOW, limited),
            ("with an infinite last run", prom(last="+Inf"), NOW, limited)]:
        r = run(tmp, world, slots=slots, wip=wip, now=now)
        check(r.rc == 0 and r.claims() == want, f"WIP {what}: {r.claims()} ({r.err[-200:]})")


def check_failures(tmp):
    world = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]},
             "herdr": {"acer-swift": herdr(), "msi-ms7758": herdr()}}
    slots = [slot("dev1", host="msi-ms7758"), slot("dev1")]
    for what, override in [("a failing pane list", {"fail": {"herdr": ["msi-ms7758 pane list"]}}),
                           ("a failing process-info", {"fail": {"herdr": ["msi-ms7758 pane process-info"]}}),
                           ("unparsable output", {"herdr": {**world["herdr"], "msi-ms7758": "not json"}}),
                           ("JSON of another shape", {"herdr": {**world["herdr"], "msi-ms7758": "{}"}})]:
        r = run(tmp, {**world, **override}, slots=slots, args=APPLY)
        check(r.rc == 1 and r.claims() == [("acer-swift-dev1", "o/r#7", "triage")]
              and not [c for c in r.herdrwrites() if "msi-ms7758" in c] and "msi-ms7758" in r.err,
              f"{what} on one host skips its slots only; the others claim and the run exits 1 ({r.rc}, {r.claims()}, {r.err[-200:]})")
    r = run(tmp, {**world, "fail": {"gh": ["issues/7/comments -f"]}}, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 1 and r.claims() == [("acer-swift-dev1", "o/r#7", "triage"), ("acer-swift-dev2", "o/r#8", "triage")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w3:p1", launch("dev2", "o/r", 8, 8, start=False)]],
          f"a failed claim comment skips that claim only, with no launch; the next one goes ahead; exit 1 "
          f"({r.rc}, {r.herdrwrites()}, {r.err[-200:]})")
    r = run(tmp, {**world, "fail": {"herdr": ["pane run"]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 1 and "'pane', 'run', 'w1:p1'" in r.err, f"a failed launch exits 1 and logs its argv ({r.rc}, {r.err[-300:]})")
    world["comments"] = {"o/r#7": [claim(1, "dev1", "triage")]}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#7", "triage")],
          f"the next tick, with no session on the slot, takes the item again ({r.claims()}, {r.err[-300:]})")
    pr = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]}}
    for kind, world2, item, prior in [
            ("implement", {"issues": {"o/r": [issue(7, 1, "agent:pool-ready")]}}, "o/r#7", [claim(1, "dev1", "implement")]),
            ("review", pr, "o/r#21", [claim(1, "dev1", "review")]),
            ("fix", pr, "o/r#21", [comment(1, f"Grade: 5/10 (head {HEAD[:7]})"), claim(2, "dev1", "fix", HEAD)])]:
        if kind == "fix":
            world2 = {**pr, "comments": {"o/r#21": prior[:1]}}
        r = run(tmp, {**world2, "fail": {"herdr": ["pane run"]}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 1 and r.claims() == [("acer-swift-dev1", item, kind)] and [c[0] for c in r.mutations()] == ["gh", "herdr"],
              f"a failed {kind} launch stops its claim after the comment: no label write ({r.mutations()}, {r.err[-200:]})")
        again = {**world2, "comments": {**world2.get("comments", {}), item: prior}}
        r = run(tmp, again, slots=[slot("dev1")])
        check(r.rc == 0 and r.claims() == [("acer-swift-dev1", item, kind)],
              f"the next tick takes the {kind} job again{', still agent:pool-ready' if kind == 'implement' else ''} "
              f"({r.claims()}, {r.err[-300:]})")
    for needle in ["o/r/pulls", "issues/8/comments"]:
        r = run(tmp, {**world, "fail": {"gh": [needle]}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 1 and not r.mutations() and "factory-pick" in r.err,
              f"a failing gh read ({needle}) exits 1 with no write ({r.rc}, {r.mutations()}, {r.err[-200:]})")


def check_unit(tmp, path):
    argv = shlex.split(pathlib.Path(path).read_text())
    check("--dry-run" in argv and "--apply" not in argv, f"lenovo's ExecStart passes --dry-run and no --apply ({argv})")
    check(argv[argv.index("--night") + 1] == NIGHT, f"the unit's night is the fleet's {NIGHT} ({argv})")
    slots = json.loads(pathlib.Path(argv[argv.index("--slots") + 1]).read_text())
    kinds = {(s["slot"].rstrip("0123456789"), tuple(s["kinds"])) for s in slots}
    check(kinds == {("pi", tuple(PI)), ("dev", tuple(ALL))} and {s["host"] for s in slots} >= {"acer-swift"},
          f"the unit's slots: pi takes triage and review, dev all four ({slots})")
    hosts = {s["host"]: herdr() for s in slots}
    r = run(tmp, {"issues": {argv[argv.index("--repo") + 1]: [issue(5, 1)]}, "herdr": hosts}, argv=argv)
    check(r.rc == 0 and r.claims() and not r.mutations(),
          f"the unit's own command plans a claim and writes nothing ({r.rc}, {r.claims()}, {r.mutations()}, {r.err[-300:]})")


def main():
    global EXE
    EXE = sys.argv[1]
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        (tmp / "bin").mkdir()
        for tool in ("gh", "herdr"):
            f = tmp / "bin" / tool
            f.write_text(f"#!{sys.executable} -IS\nTOOL = {tool!r}\n" + FAKE)
            f.chmod(0o755)
        for test in (check_modes, check_claims, check_selection, check_stops, check_links, check_two_ticks,
                     check_own_pr, check_grades, check_third_party, check_busy, check_reap, check_wip, check_failures):
            test(tmp)
        if len(sys.argv) > 2:
            check_unit(tmp, sys.argv[2])
    finish()


if __name__ == "__main__":
    main()
