"""pkgs/factory-pick against a fake gh and a fake herdr first on PATH, each serving a seeded world and recording its argv.
Every tick is derived from the open sammasak items, their sammasak comments and the hosts' panes: triage, implement,
review and fix jobs, Pi slots first, --repo order, then oldest first; links, stop labels, in-flight claims and your
own PR; a fix claim closed by a Done: on its linked issue; parking after three rounds; the claim's comment, label swap and launch line; the reap's /exit and the freeing of an exited slot
(snapshot, reset, keep, idle-restart over deploy's sudo); delivery health, per-host memory headroom and one batch at a time at night; per-repo, per-host and
per-write failures; the merge of a PR graded and proved on the current main, each refusal and the re-read before
it, a passing proof kept when main moves, a conflict handed to a fix and an uncomputed one waiting (#2101). --unit checks lenovo's ExecStart and that each slot's host is one of --github-hosts, --skills feeds the skill's closing-comment examples through,
--waits checks the per-unit waits and the tick against the units' timeouts.
A light-review slot reviews only skills PRs and nixos-config PRs whose files, read only for it, are all prose.
The decision cases run the picker's main() in this process with an in-process fake subprocess.run; check_modes,
check_deadline and check_unit run the real binary as a CLI.
Run: python3 scripts/test-factory-pick.py FACTORY_PICK [--unit EXECSTART_FILE --github-hosts HOST,...] [--skills SKILLS_REPO] [--waits JSON]"""

import argparse
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from gate_probe import check, finish

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pkgs" / "factory-outcomes"))
from factory_outcomes import Out  # noqa: E402

NOW = "2026-12-22T12:00:00+00:00"
NOW_TS = 1797940800
NIGHT = "21:00-08:30"
ALL = ["triage", "implement", "review", "fix"]
PI = ["triage", "review"]
HEAD = "abcdef0123456789abcdef0123456789abcdef01"
OLD_HEAD = "1234567890abcdef1234567890abcdef12345678"
MAIN = "0123456789abcdef0123456789abcdef01234567"
LOCAL = "lenovo-21CB001PMX"
OLD_MAIN = "fedcba9876543210fedcba9876543210fedcba98"
FAKE = r'''
import json, os, sys
world = json.load(open(os.environ["FP_WORLD"]))
args = sys.argv[1:]
with open(os.environ["FP_LOG"], "a") as f:
    f.write(json.dumps([TOOL, *args]) + "\n")
if any(s in " ".join(args) for s in world.get("fail", {}).get(TOOL, [])):
    print(TOOL + ": stubbed failure", file=sys.stderr)
    sys.exit(1)
if any(s in " ".join(args) for s in world.get("http404", {}).get(TOOL, [])):
    print(TOOL + ": Label does not exist (HTTP 404)", file=sys.stderr)
    sys.exit(1)

def pages(items, query, route=""):
    n, over = world.get("moved", {}).get(route, [0, None])
    seen = sum(route in [a.partition("?")[0] for a in json.loads(line)] for line in open(os.environ["FP_LOG"]))
    items = over if over is not None and seen >= n else items
    if "state=open" in query:
        items = [i for i in items if i.get("state", "open") == "open"]
    print(json.dumps(items if "--paginate" in args else items[:2]))

def served(route, obj):
    n, over = world.get("moved", {}).get(route, [0, None])
    seen = sum(route in [a.partition("?")[0] for a in json.loads(line)] for line in open(os.environ["FP_LOG"]))
    print(json.dumps({**obj, **over} if over is not None and seen >= n else obj))

if TOOL == "gh" and args[0] == "pr":
    print("")
elif TOOL == "gh":
    method = args[args.index("-X") + 1] if "-X" in args else "GET"
    path = next(a for a in args if a.startswith("repos/"))
    route, _, query = path.partition("?")
    parts = route.split("/")
    repo = parts[1] + "/" + parts[2]
    key = f"{repo}#{parts[4]}" if len(parts) > 4 else ""
    if method == "POST" and parts[5:] == ["comments"]:
        print(json.dumps({"id": world.get("posted", 4242)}))
    elif method != "GET":
        print("{}")
    elif parts[3:] == ["issues"]:
        prs = [{**p, "pull_request": {}} for p in world.get("pulls", {}).get(repo, [])]
        pages(world.get("issues", {}).get(repo, []) + prs, query, route)
    elif parts[3:] == ["pulls"]:
        pages(world.get("pulls", {}).get(repo, []), query)
    elif parts[3] == "issues" and parts[5:] == ["comments"]:
        pages(world.get("comments", {}).get(f"{repo}#{parts[4]}", []), query, route)
    elif parts[3:] == ["commits", "main"]:
        served(route, {"sha": world["main"], "commit": {"committer": {"date": world.get("main_date", "2026-12-22T11:00:00Z")}}})
    elif parts[3] == "commits" and len(parts) == 5:
        print(json.dumps({"sha": parts[4], "parents": [{"sha": p} for p in world.get("parents", {}).get(
            parts[4], ["fedcba9876543210fedcba9876543210fedcba98"])]}))
    elif parts[3] == "compare" and len(parts) == 5:
        print(json.dumps({"status": world.get("compare", {}).get(parts[4].partition("...")[0], "diverged")}))
    elif parts[3] == "pulls" and len(parts) == 5:
        pr = next((p for p in world.get("pulls", {}).get(repo, []) + world.get("closed", {}).get(repo, [])
                   if str(p["number"]) == parts[4]), None)
        if pr is None:
            print("gh: Not Found (HTTP 404)", file=sys.stderr)
            sys.exit(1)
        served(route, {"mergeable": True, "draft": False, "changed_files": len(world.get("files", {}).get(key, [])), **pr})
    elif parts[3] == "pulls" and parts[5:] == ["files"]:
        pages(world.get("files", {}).get(key, []), query)
    elif parts[3] == "pulls" and parts[5:] in (["reviews"], ["comments"]):
        pages(world.get({"reviews": "reviews", "comments": "review_comments"}[parts[5]], {}).get(key, []), query, route)
    elif parts[3] == "issues" and len(parts) == 5:
        served(route, next(i for i in world.get("issues", {}).get(repo, []) if str(i["number"]) == parts[4]))
    elif parts[3] == "commits" and parts[5:] == ["statuses"]:
        pages(world.get("statuses", {}).get(parts[4], []), query, route)
    else:
        sys.exit(2)
elif TOOL == "systemctl":
    pass
elif TOOL == "ssh" and args[0].startswith("deploy@"):
    ended = any('"user.slice"' in line for line in open(os.environ["FP_LOG"]))
    if "show" in args:
        print(world.get("ended" if ended and "ended" in world else "emptied", "ConditionResult=yes\nResult=success"))
elif TOOL == "ssh":
    host, slot = args[0], args[3]
    machines = world.get("machines")
    state = "running" if machines is None else machines.get(f"{host}/{slot}")
    if state is None:
        print(f"Could not get path to machine: No machine '{slot}' known", file=sys.stderr)
        sys.exit(1)
    print(state)
else:
    rest = args[2:] if args[:1] == ["--machine"] else args
    host = args[1] if rest is not args else LOCAL
    if rest is not args and host == LOCAL:
        print(f"error: unknown machine '{host}'; use `herdr machine list`", file=sys.stderr)
        sys.exit(2)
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
        said = open(os.environ["FP_LOG"]).read()
        exited = json.dumps(["herdr", *args[:len(args) - len(rest)], "pane", "run", pane, "/exit"]) in said and (
            pane not in world.get("dialog", []) or f'"send-keys", "{pane}"' in said)
        procs = [{"argv": ["fish"], "name": "fish", "pid": 2}] if exited and not world.get("stays") else h["procs"][pane]
        print(json.dumps({"id": "cli:pane:process_info", "result": {"type": "pane_process_info", "process_info": {
            "pane_id": pane, "foreground_processes": procs}}}))
    elif rest[:2] == ["workspace", "create"]:
        print(json.dumps({"result": {"workspace": {"workspace_id": "w9"}, "tab": {"tab_id": "w9:t1"},
                                     "root_pane": {"pane_id": "w9:p1"}}}))
    elif rest[:2] == ["pane", "read"]:
        print("Background work is running\n1. Exit and stop tasks\n2. Move to background and exit\n3. Stay"
              if rest[2] in world.get("dialog", []) else "> ")
    elif rest[:2] == ["pane", "send-keys"]:
        print(json.dumps({"result": {"type": "ok"}}))
    elif rest[:2] == ["pane", "run"] and rest[2] in world.get("gone", []):
        print(json.dumps({"error": {"code": "pane_not_found", "message": f"pane {rest[2]} not found"}}, separators=(",", ":")), file=sys.stderr)
        sys.exit(1)
    elif rest[:2] in (["pane", "run"], ["pane", "send-keys"]):
        print(json.dumps({"result": {"type": "ok"}}))
    else:
        sys.exit(2)
'''
FAKE_CODE = compile(FAKE, "fake-tool", "exec")


def issue(n, day, *names, user="sammasak", state="open", body=""):
    return {"number": n, "created_at": f"2026-12-{day:02d}T00:00:00Z", "labels": [{"name": x} for x in names],
            "user": {"login": user}, "state": state, "body": body}


def pull(n, day, *names, ref="pool/r-20", sha=HEAD, user="sammasak", body=""):
    return {**issue(n, day, *names, user=user, body=body), "head": {"ref": ref, "sha": sha}}


def comment(i, body, user="sammasak", at=NOW):
    return {"id": i, "body": body, "user": {"login": user}, "created_at": at}


def claim(i, sid, job, at=NOW):
    return comment(i, f"Slot: acer-swift-{sid}\nJob: {job}", at=at)


def reviewed(c, sid="pi2"):
    i = c["id"] * 10
    return [claim(i, sid, "review"), {**c, "id": i + 1, "body": f"{c['body']}\n\n-- acer-swift-{sid}"},
            comment(i + 2, f"Done: acer-swift-{sid}\nNext: review")]


LIVE_OK = " live=ok:e3b0c442"


def status(state="success", main=MAIN, user="sammasak", unknown=False, src="", hosts=" hosts=8/8", live=LIVE_OK,
           failed=""):
    return {"context": "prove/pr-plus-main", "state": state, "creator": {"login": user},
            "description": f"{'UNKNOWN ' if unknown else ''}main={main[:12]} {f'from={src[:12]} ' if src else ''}"
                           f"tree=0123456789ab 612s{hosts}{live}{f' failed={failed}' if failed else ''}"}


MERGE_REPO = "sammasak/nixos-config"
EVIDENCED = f"Review\nGrade: 9/10 (head {HEAD})\nEvidence: nix build .#checks.x86_64-linux.x: ok"


RECORDED = {f"{MERGE_REPO}#21": [[10, "acer-swift-pi2", HEAD]]}
REVIEWER = {**{"host": "acer-swift", "slot": "pi2", "kinds": ["review"]},
            "window": {"days": [], "wake": "08:00", "off": "20:00"}}


IMPLEMENTED = [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})\n\n-- acer-swift-dev1"),
               comment(3, "Freed: acer-swift-dev1")]


def ready(grade=EVIDENCED, files=("modules/homelab/x.nix",), statuses=None, pr=None, issue_labels=(),
          pr_labels=(), comments=None, moved=None):
    return {"issues": {MERGE_REPO: [issue(20, 1, *issue_labels)]},
            "pulls": {MERGE_REPO: [{**pull(21, 2, *pr_labels, ref="pool/nixos-config-20"), **(pr or {})}]},
            "comments": {f"{MERGE_REPO}#20": IMPLEMENTED, f"{MERGE_REPO}#21": comments if comments is not None else [
                *reviewed(comment(1, grade)), comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]},
            "statuses": {HEAD: [status()] if statuses is None else statuses},
            "files": {f"{MERGE_REPO}#21": [f if isinstance(f, dict) else {"filename": f} for f in files]},
            "moved": moved or {}}


NODE_QUERIES = {'up{job="node-exporter"}': ("up", 1), "node_memory_MemAvailable_bytes": ("mem", 8 * 2**30),
                "rate(node_pressure_memory_waiting_seconds_total[5m])": ("psi", 0)}


class Prometheus(BaseHTTPRequestHandler):
    world = None

    def do_GET(self):
        world = json.loads(pathlib.Path(type(self).world).read_text())
        name = parse_qs(urlparse(self.path).query).get("query", [""])[0]
        node = NODE_QUERIES.get(name)
        if node:
            got = world.get(node[0], {n.split("/")[0]: node[1] for n in world.get("work", {}) or {}}
                            if isinstance(world.get("work"), dict) else {})
            if got == "down":
                self.send_response(500)
                self.end_headers()
                return
            body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": [
                {"metric": {"instance": n, "job": "node-exporter", "node": n}, "value": [1797940800.5, str(v)]}
                for n, v in got.items()]}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            return
        work = world.get({"worker_work_entries": "work", "worker_work_entry_info": "named"}.get(name, "locked"), {})
        if work == "down":
            self.send_response(500)
            self.end_headers()
            return
        result = [{"metric": {"__name__": name, "instance": k.split("/")[0], "job": "node", "node": k.split("/")[0],
                              "slot": k.split("/")[1], **({"entry": e} if e is not None else {})},
                   "value": [1797940800.5, "1" if e is not None else str(v)]}
                  for k, v in work.items() for e in (v if isinstance(v, list) else [None])
                  ] if isinstance(work, dict) else []
        body = b"garbage" if work == "garbage" else json.dumps(
            {"status": "success", "data": {"resultType": "vector", "result": result}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


SHELL = [{"argv": ["fish"], "name": "fish", "pid": 2}]


def proc(slot, name="machinectl", argv0="claude", verb="shell", tail=("o/r", "20")):
    return [{"argv": [argv0, verb, f"lukas@{slot}", "/run/current-system/sw/bin/fish", "-l", "-c", "x", *tail],
             "name": name, "pid": 1}]


def herdr(**busy):
    procs = {"w1:p1": SHELL, "w2:p1": SHELL, "w3:p1": SHELL}
    procs.update({pane: proc(slot) for slot, pane in busy.items()})
    return {"procs": procs, "spaces": {"w1": "dev1", "w2": "pi1", "w3": "dev2"}}


def slot(name, kinds=None, host="acer-swift"):
    return {"host": host, "slot": name, "kinds": kinds or (PI if name.startswith("pi") else ALL)}


def prom(pairs=(), last=NOW_TS):
    out = Out()
    lab = {"harness": "claude", "model": 'x", pr=', "task": 'a", pr="9\\'}
    for r, p, h, *at in pairs:
        out.add("factory_pr_awaiting_live_timestamp_seconds", at[0] if at else NOW_TS - 60, **lab, repo=r, pr=p, host=h)
    out.add("factory_pr_live_timestamp_seconds", 1, **lab, repo="x", pr="90", host="acer-swift", result="pass")
    out.add("factory_pr_deployed_timestamp_seconds", 1, **lab, repo="x", pr="91", host="acer-swift")
    out.add("factory_pr_awaiting_live_timestamp_seconds", 1, **lab, repo="x", pr="92")
    out.add("factory_pr_awaiting_live_timestamp_seconds", 1, **lab, repo="x", pr="93", host="")
    if last is not None:
        out.add("factory_outcomes_last_run_timestamp_seconds", float(last))
    return out.text()


class Run:
    def __init__(self, rc, out, err, calls):
        self.rc, self.err, self.calls = rc, err, calls
        try:
            self.plan = [json.loads(line) for line in out.splitlines() if line.strip()]
        except ValueError:
            self.plan = [{"unparsable": out}]

    def mutations(self):
        return [c for c in self.calls if (c[0] == "gh" and "-X" in c)
                or (c[0] == "herdr" and ("run" in c or "create" in c or "send-keys" in c)) or (c[0] == "ssh" and c[1].startswith("deploy@"))]

    def units(self):
        return [c[1:] for c in self.mutations() if c[0] == "ssh"]

    def claims(self):
        return [(p["slot"], p["item"], p["job"]) for p in self.plan if p.get("do") == "comment" and p["job"] not in ("hold", "free", "unparsed", "timeout", "unlinked")]

    def ghwrites(self):
        out = []
        for c in self.mutations():
            if c[0] == "gh":
                method, path = c[c.index("-X") + 1], next(a for a in c if a.startswith("repos/"))
                out.append((method, path, *[c[i + 1] for i, a in enumerate(c) if a == "-f"]))
        return out

    def herdrwrites(self):
        return [c[1:] for c in self.mutations() if c[0] == "herdr"]

    def merges(self):
        return [c[1:] for c in self.calls if c[:3] == ["gh", "pr", "merge"]]

    def comment_reads(self):
        return [c for c in self.calls if c[0] == "gh" and "-X" not in c and any("/comments" in a for a in c)]


TOOLS = ("gh", "herdr", "ssh", "systemctl")
PICK = None


def fake_run(argv, capture_output=True, text=True, timeout=None, check=False):
    if argv[0] not in TOOLS:
        raise FileNotFoundError(argv[0])
    out, err, saved, rc = io.StringIO(), io.StringIO(), sys.argv, 0
    sys.argv = list(argv)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(FAKE_CODE, {"TOOL": argv[0], "LOCAL": LOCAL, "__name__": "fake"})
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 0 if e.code is None else 1
    finally:
        sys.argv = saved
    return subprocess.CompletedProcess(argv, rc, out.getvalue(), err.getvalue())


def in_process(argv, env):
    global PICK
    if PICK is None:
        spec = importlib.util.spec_from_file_location("factory_pick_under_test", os.path.realpath(EXE))
        PICK = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = PICK
        spec.loader.exec_module(PICK)
        PICK.subprocess = types.SimpleNamespace(run=fake_run, TimeoutExpired=subprocess.TimeoutExpired)
        PICK.socket = types.SimpleNamespace(gethostname=lambda: LOCAL)
        here = pathlib.Path(os.path.realpath(EXE)).parent
        found = next(f for f in (here / "factory_machine.py", here.parent / "factory-machine" / "factory_machine.py")
                     if f.exists())
        spec = importlib.util.spec_from_file_location("factory_machine", found)
        machine = importlib.util.module_from_spec(spec)
        sys.modules["factory_machine"] = machine
        spec.loader.exec_module(machine)
        machine.subprocess = types.SimpleNamespace(run=fake_run, TimeoutExpired=subprocess.TimeoutExpired,
                                                   SubprocessError=subprocess.SubprocessError)
    out, err, saved, path, rc = io.StringIO(), io.StringIO(), (sys.argv, dict(os.environ)), list(sys.path), 0
    sys.argv = argv[1:]
    os.environ.update(env)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = PICK.main()
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else 0 if e.code is None else 1
    except Exception:
        rc = 1
        err.write(traceback.format_exc())
    finally:
        sys.argv = saved[0]
        os.environ.clear()
        os.environ.update(saved[1])
        sys.path[:] = path
    return subprocess.CompletedProcess(argv, rc, out.getvalue(), err.getvalue())


def run(tmp, world, slots=None, wip=None, args=("--repo", "o/r"), now=NOW, argv=None, cli=False):
    w, log = tmp / "world.json", tmp / "calls.jsonl"
    world.setdefault("herdr", {"acer-swift": herdr()})
    world.setdefault("main", MAIN)
    slots = slots if slots is not None else [slot("dev1"), slot("pi1")]
    if "work" not in world:
        world = {**world, "work": {f"{s['host']}/{s['slot']}": 0 for s in slots}}
    w.write_text(json.dumps(world))
    log.write_text("")
    sf = tmp / "slots.json"
    sf.write_text(json.dumps(slots))
    rf = tmp / "reviews.json"
    records = world.get("records", RECORDED)
    if records is None:
        rf.unlink(missing_ok=True)
    else:
        rf.write_text(records if isinstance(records, str) else json.dumps(records))
    wf = tmp / "factory.prom"
    if wip is False:
        wf.unlink(missing_ok=True)
    else:
        wf.write_text(prom() if wip is None else wip)
    env = {**os.environ, "FP_WORLD": str(w), "FP_LOG": str(log), "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
           "TZ": "UTC"}
    given = argv is not None
    argv = argv or [sys.executable, EXE, "--slots", str(sf), "--wip-file", str(wf), "--night", NIGHT, "--now", now,
                    "--prometheus", PROM, "--reviews", str(rf), *args]
    r = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60) if given or cli else in_process(
        argv, {k: env[k] for k in ("FP_WORLD", "FP_LOG")})
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return Run(r.returncode, r.stdout, r.stderr, calls)


def launch(sid, repo, n, m, agent="claude", start=True, review=False):
    cmd = "claude --dangerously-skip-permissions" if agent == "claude" else "pi --model homelab/local"
    head = f"bash -c 'HERDR_AGENT={agent} exec -a {agent} machinectl shell lukas@{sid} /run/current-system/sw/bin/fish -l -c "
    if start:
        return head + f"\"exec worker-start {'--review ' if review else ''}\\$argv[1] \\$argv[2] -- {cmd}\" \"$@\"' bash {repo} {n}"
    return head + f"\"exec {cmd} \\$argv[3]\" \"$@\"' bash {repo} {n} 'work on {repo}#{m}'"


APPLY = ("--repo", "o/r", "--apply")


def check_modes(tmp):
    world = {"issues": {"o/r": [issue(5, 3)]}}
    for args in [("--repo", "o/r"), ("--repo", "o/r", "--dry-run")]:
        r = run(tmp, world, slots=[slot("dev1")], args=args, cli=True)
        check(r.rc == 0 and [p["do"] for p in r.plan] == ["comment", "launch"] and not r.mutations(),
              f"{args[2:] or 'the default'} is a dry run: it prints the claim's steps and changes nothing "
              f"(rc {r.rc}, {r.plan}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, world, args=("--repo", "o/r", "--dry-run", "--apply"), cli=True)
    check(r.rc != 0 and not r.calls, f"--dry-run with --apply is refused before any call ({r.rc})")
    for args in [(), ("--repo", "o/r;rm")]:
        r = run(tmp, world, args=args)
        check(r.rc != 0 and not r.calls, f"--repo {args[1:] or 'missing'} is refused before any call ({r.rc})")
    gh = lambda r: sum(c[0] == "gh" for c in r.calls)
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and gh(r) > 1 and r.err.splitlines()[-1] == f"factory-pick: {gh(r)} gh calls this pass, 1 comment reads",
          f"a pass ends with one line naming the gh calls it made ({r.rc}, {gh(r)} calls, {r.err[-300:]})")
    r = run(tmp, {**world, "fail": {"gh": ["issues?state=open"]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 1 and gh(r) > 0 and r.err.splitlines()[-1].endswith(f"pass stopped after {gh(r)} gh calls, 0 comment reads"),
          f"a pass stopped on a failed read names the gh calls it made, the failed one included "
          f"({r.rc}, {gh(r)} calls, {r.err[-300:]})")


def check_claims(tmp):
    r = run(tmp, {"issues": {"o/r": [issue(5, 3)]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/5/comments", "body=Slot: acer-swift-dev1\nJob: triage")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 5, 5, start=False)]],
          f"triage: the Slot:/Job: comment, then the slot workspace's pane runs a fresh session with no worker-start "
          f"({r.ghwrites()}, {r.herdrwrites()}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 3, "agent:pool-ready", "size:s", "risk:low")]}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/7/comments", "body=Slot: acer-swift-dev1\nJob: implement\nTask: r-7"),
                                         ("POST", "repos/o/r/issues/7/labels", "labels[]=agent:pool-running"),
                                         ("DELETE", "repos/o/r/issues/7/labels/agent%3Apool-ready")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 7, 7)]]
          and [c[0] for c in r.mutations()] == ["gh", "herdr", "gh", "gh"],
          f"implement: comment, launch with worker-start, then add agent:pool-running before removing agent:pool-ready "
          f"and nothing else ({r.mutations()}, {r.err[-300:]})")
    for what, stub, rc, writes in [("a 404 on removing a label already gone", {"http404": {"gh": ["labels/agent%3Apool-ready"]}}, 0, 3),
                                   ("a 404 on adding a label", {"http404": {"gh": ["issues/7/labels -f"]}}, 1, 2),
                                   ("another failure on removing a label", {"fail": {"gh": ["labels/agent%3Apool-ready"]}}, 1, 3)]:
        r = run(tmp, {"issues": {"o/r": [issue(7, 3, "agent:pool-ready", "size:s", "risk:low")]}, **stub},
                slots=[slot("dev1")], args=APPLY)
        check(r.rc == rc and len(r.ghwrites()) == writes,
              f"{what} exits {rc} after {writes} writes ({r.rc}, {r.ghwrites()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
             "comments": {"o/r#21": reviewed(comment(1, f"Grade: 6/10 (head {HEAD[:7]})"))}}
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/21/comments",
                                          "body=Slot: acer-swift-dev1\nJob: fix\nTask: r-20")]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 20, 21)]],
          f"fix: worker-start's checkout and prompt are the linked issue's "
          f"({r.ghwrites()}, {r.herdrwrites()}, {r.err[-300:]})")
    world["comments"] = {}
    r = run(tmp, world, slots=[slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w2:p1",
                                             launch("pi1", "o/r", 20, 21, agent="pi", review=True)]],
          f"a Pi slot launches pi on homelab/local, a review with --review ({r.herdrwrites()}, {r.err[-300:]})")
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
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/s#3", "triage"), ("acer-swift-dev1", "o/r#2", "triage"),
                                       ("acer-swift-dev2", "o/r#4", "triage")],
          f"equal ages are ordered by --repo order, then number ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/s": [issue(3, 9, "agent:pool-ready")], "o/r": [issue(4, 1, "agent:pool-ready")],
                        "o/x": [issue(5, 1, "agent:pool-ready")]}}
    r = run(tmp, world, slots=[slot("dev1")], args=("--repo", "o/s", "--repo", "o/r"))
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/s#3", "implement")]
          and not [c for c in r.calls if "repos/o/x" in " ".join(c)],
          f"the first --repo's ready issue is taken before an older one of the next; an unlisted repo is never read "
          f"({r.claims()}, {r.err[-300:]})")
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

    world = {"issues": {"o/s": [issue(3, 1, "agent:pool-ready")], "o/r": [issue(7, 1, "agent:pool-ready"),
                                                                            issue(9, 3, "agent:pool-ready", "hotfix")]}}
    r = run(tmp, world, slots=[slot("dev1")], args=("--repo", "o/s", "--repo", "o/r"))
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#9", "implement")],
          f"a hotfix issue is implemented before older ready issues of every repo ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(9, 3, "hotfix")]},
             "pulls": {"o/r": [pull(21, 2, ref="pool/r-20")]}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#9", "triage")],
          f"a hotfix issue's triage goes before a PR's review ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(30, 2, "agent:pool-running", "hotfix")]},
             "pulls": {"o/r": [pull(21, 2, ref="pool/r-20"), pull(22, 4, ref="pool/r-30")]}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#22", "review")],
          f"a PR linked to a hotfix issue is reviewed before an older PR ({r.claims()}, {r.err[-300:]})")
    world["issues"]["o/r"][1]["labels"] = [{"name": "agent:pool-running"}]
    world["pulls"]["o/r"][1]["labels"] = [{"name": "hotfix"}]
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#22", "review")],
          f"a PR labelled hotfix is reviewed before an older PR ({r.claims()}, {r.err[-300:]})")
    world["pulls"]["o/r"][1]["labels"] = []
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#21", "review")],
          f"without hotfix the older PR is reviewed first ({r.claims()}, {r.err[-300:]})")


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
             "comments": {"o/r#21": reviewed(comment(1, f"Grade: 9/10 (head {HEAD})"))}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#26", "review")],
          f"an issue with a linked open PR is no triage or implement job ({r.claims()}, {r.err[-300:]})")


def check_unlinked(tmp):
    note = ("POST", "repos/o/r/issues/31/comments", "body=Unlinked: no open issue\nAdd Refs #N to the PR body, or name "
            "the branch pool/r-N, so the picker gives it a job")
    world = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(31, 1, ref="pool/x")]}}
    r = run(tmp, world, slots=[], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [note] and r.plan == [{"slot": "", "job": "unlinked", "item": "o/r#31",
                                                                "do": "comment", "body": note[2][5:],
                                                                "edge": ["work-item", "unlinked", "unlinked"]}],
          f"a PR naming no open issue gets one Unlinked: comment ({r.plan}, {r.err[-300:]})")
    world["comments"] = {"o/r#31": [comment(1, "Unlinked: no open issue")]}
    r = run(tmp, world, slots=[], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [], f"a PR already told it is unlinked is not told again ({r.ghwrites()})")
    for ref, body in [("pool/r-20", ""), ("feature/y", "Refs #20")]:
        world = {"issues": {"o/r": [issue(20, 1)]},
                 "pulls": {"o/r": [pull(31, 1, ref=ref, body=body)]}}
        r = run(tmp, world, slots=[], args=APPLY)
        check(r.rc == 0 and r.ghwrites() == [], f"a PR on {ref} with body {body!r} is linked, no Unlinked: ({r.ghwrites()})")
    world = {"pulls": {"o/r": [pull(31, 1, "agent:pool-hold", ref="pool/x"), pull(32, 1, "needs-owner", ref="pool/x")]}}
    r = run(tmp, world, slots=[], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [], f"a PR with a stop label gets no Unlinked: ({r.ghwrites()})")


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
    world["comments"]["o/r#20"].append(comment(2, "Done: acer-swift-dev1\nNext: review\n-- acer-swift dev1"))
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [("DELETE", "repos/o/r/issues/20/labels/agent%3Apool-running"),
                                                               freed_on()]
          and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w1:p1", "/exit"]] and r.units() == IDLE,
          f"tick 3: dev1's Done: removes agent:pool-running, reaps dev1 and frees its empty work dir; the PR waits while "
          f"dev1 still runs ({r.plan}, {r.mutations()}, {r.err[-300:]})")
    world["herdr"] = {"acer-swift": herdr()}
    world["comments"]["o/r#20"].append(comment(3, "Freed: acer-swift-dev1"))
    world["issues"]["o/r"] = [issue(20, 1)]
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#21", "review")],
          f"tick 4: the PR is reviewed by another slot, and #20 is not triaged or implemented again ({r.claims()})")
    world["comments"]["o/r#21"] = reviewed(comment(2, f"Grade: 9/10 (head {HEAD})"))
    r = run(tmp, world, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [], f"tick 5: graded 9 on its head, nothing is planned ({r.claims()})")


def check_own_pr(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement")]}}
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [], f"the slot whose only claim is the issue's implement claim does not review the PR ({r.claims()})")
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", "review")], f"another slot does ({r.claims()})")
    world["comments"] = {"o/r#21": [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:7]})"), claim(2, "dev2", "fix")]}
    r = run(tmp, world, slots=[slot("dev2"), slot("dev1")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#21", "review")],
          f"nor does the slot that fixed it ({r.claims()})")


def check_review_while_author_busy(tmp):
    h = herdr()
    h["procs"]["w1:p1"] = proc("dev1", tail=("o/r", "30"))
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(30, 2, "agent:pool-running")]},
             "pulls": {"o/r": [pull(21, 3, body="Closes #20")]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})"),
                                     comment(3, "Freed: acer-swift-dev1")],
                          "o/r#30": [claim(10, "dev1", "implement")]},
             "herdr": {"acer-swift": h}}
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")])
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", "review")],
          f"a closed claim whose slot is busy on another item does not hold its PR's review ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {**world, "herdr": {"acer-swift": herdr()}}, slots=[slot("dev1")])
    check(r.rc == 0 and r.claims() == [], f"the author slot, once idle, still does not review its own PR ({r.claims()})")


def check_review_first(tmp):
    world = {"issues": {"o/r": [issue(19, 1, "agent:pool-ready"), issue(20, 1, "agent:pool-running")]},
             "pulls": {"o/r": [pull(21, 3, body="Closes #20")]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})"),
                                     comment(3, "Freed: acer-swift-dev1")]}}
    r = run(tmp, world, slots=[slot("dev2")], wip=prom())
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", "review")],
          f"a finished PR's review is taken before an older ready issue's implement ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1")], wip=prom())
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#19", "implement")],
          f"never by the slot that implemented it, which takes the ready issue instead ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")], wip=prom())
    check(r.rc == 0 and sorted(r.claims()) == [("acer-swift-dev1", "o/r#19", "implement"),
                                               ("acer-swift-dev2", "o/r#21", "review")],
          f"in one tick the other slot reviews and the implementer takes new work ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")], wip=prom(), args=APPLY)
    check(r.rc == 0 and sorted(r.herdrwrites()) == [
              ["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 19, 19)],
              ["--machine", "acer-swift", "pane", "run", "w3:p1", launch("dev2", "o/r", 20, 21, review=True)]],
          f"the review launches worker-start --review on the linked issue in the non-author slot, the implement "
          f"plain worker-start ({r.herdrwrites()}, {r.err[-300:]})")


def check_grades(tmp):
    def one(comments, slots=None):
        return run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                         "comments": {"o/r#21": [x for c in comments for x in reviewed(c)]}}, slots=slots or [slot("dev1")])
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
    three = [x for c in [comment(1, f"Grade: 5/10 (head {OLD_HEAD[:8]})"), comment(2, f"Grade: 6/10 (head {OLD_HEAD[:8]})"),
                         comment(3, f"Grade: 7/10 (head {HEAD[:7]})")] for x in reviewed(c)]
    four = [x for k in range(1, 5) for x in reviewed(comment(k, f"Grade: 5/10 (head {HEAD[:7]})"), sid="dev2")]
    for extra, what in [([], "four grades by one review slot park the PR"),
                        ([claim(60, "dev2", "fix")], "a later fix claim by that slot keeps its earlier grades: still parked")]:
        r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                      "comments": {"o/r#21": [*four, *extra]}}, slots=[slot("dev1")])
        check(r.rc == 0 and r.claims() == [] and [p for p in r.plan if p["do"] == "label"] ==
              [{"do": "label", "job": "park", "item": "o/r#21", "label": "agent:pool-parked",
                "edge": ["work-item", "fix", "park"]}], f"{what} ({r.plan}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                  "comments": {"o/r#21": three}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [("POST", "repos/o/r/issues/21/labels", "labels[]=agent:pool-parked")]
          and not r.herdrwrites() and "o/r#21" in r.err,
          f"round 3 under 9 parks the PR, logged, with no claim and no fix again ({r.ghwrites()}, {r.err[-200:]})")


def check_grade_authors(tmp):
    def world(issue_comments, pr_comments):
        return {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                "comments": {"o/r#20": issue_comments, "o/r#21": pr_comments}}
    done = "Done: acer-swift-dev1\nNext: review"
    for what, w, want in [
            ("the implementer's own grade on the head, outside any review claim, is ignored",
             world([claim(1, "dev1", "implement"), comment(2, "Done: acer-swift-dev1\nNext: review")],
                   [comment(3, f"Grade: 9/10 (head {HEAD})")]), "review"),
            ("a grade inside a review claim of the slot that implemented it is ignored",
             world([claim(1, "dev1", "implement"), comment(2, "Done: acer-swift-dev1\nNext: review")],
                   [claim(3, "dev1", "review"), comment(4, f"Grade: 9/10 (head {HEAD})"), comment(5, done)]), "review"),
            ("a grade after the review claim's Done: is ignored",
             world([], [claim(3, "pi2", "review"), comment(4, "Done: acer-swift-pi2\nNext: review"),
                        comment(5, f"Grade: 9/10 (head {HEAD})")]), "review"),
            ("a grade after the next claim is ignored",
             world([], [claim(3, "pi2", "review"), claim(4, "pi1", "triage"), comment(5, f"Grade: 9/10 (head {HEAD})")]), "review"),
            ("a grade before any claim is ignored", world([], [comment(3, f"Grade: 9/10 (head {HEAD})")]), "review"),
            ("a review job's grade of 8 dispatches a fix",
             world([claim(1, "dev1", "implement"), comment(2, "Done: acer-swift-dev1\nNext: review")],
                   [claim(3, "pi2", "review"), comment(4, f"Grade: 8/10 (head {HEAD})"), comment(5, "Done: acer-swift-pi2\nNext: review")]),
             "fix")]:
        r = run(tmp, w, slots=[slot("dev2")])
        check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", want)], f"{what}: {want} ({r.claims()}, {r.err[-200:]})")


def check_bound(tmp):
    def held(n, slots, job="triage", said="no closing comment"):
        why = "".join(f"\n- {s} {job}: {said}" for s in slots)
        return [("POST", f"repos/o/r/issues/{n}/labels", "labels[]=agent:pool-hold"),
                ("POST", f"repos/o/r/issues/{n}/comments",
                 f"body=Held: 3 claims ended with no result\nSlots: {', '.join(slots)}{why}")]
    dead = [claim(1, "dev1", "triage"), claim(2, "dev2", "triage"), claim(3, "pi1", "triage")]
    names = ["acer-swift-dev1", "acer-swift-dev2", "acer-swift-pi1"]
    three = [slot("dev1"), slot("dev2"), slot("pi1")]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": dead}}, slots=three, args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == held(20, names) and not r.herdrwrites(),
          f"three dead triage claims hold the issue: agent:pool-hold, then one Held: comment, no claim ({r.ghwrites()}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                  "comments": {"o/r#21": [claim(1, "dev1", "review"), claim(2, "dev2", "review"), claim(3, "pi1", "review")]}},
            slots=three, args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == held(21, names, "review"),
          f"three dead review claims hold the PR ({r.ghwrites()}, {r.err[-200:]})")
    loop = []
    for k in range(3):
        b = 10 * k
        loop += [claim(b + 1, "pi1", "triage"), comment(b + 2, "Triage: ready"), claim(b + 3, "dev1", "implement"),
                 comment(b + 4, "Done: acer-swift-dev1\nNext: none")]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": loop}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [*held(20, ["acer-swift-dev1"] * 3, "implement", "Done: acer-swift-dev1 / Next: none"), freed_on()],
          f"triage ready, implement, Next: none, three times, holds the issue and frees dev1 ({r.ghwrites()}, {r.err[-200:]})")
    rounds = [x for k in range(3) for x in (claim(10 * k + 1, "pi1", "review"), comment(10 * k + 2, "Done: acer-swift-pi1\nNext: review"))]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                  "comments": {"o/r#21": rounds}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == held(21, ["acer-swift-pi1"] * 3, "review", "Done: acer-swift-pi1 / Next: review"),
          f"three reviews closed with no counted grade hold the PR ({r.ghwrites()}, {r.err[-200:]})")
    fixes = [*reviewed(comment(1, f"Grade: 6/10 (head {HEAD[:7]})")),
             *[x for k in range(3) for x in (claim(20 + 2 * k, "dev1", "fix"), comment(21 + 2 * k, "Done: acer-swift-dev1\nNext: review"))]]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
                  "comments": {"o/r#21": fixes}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [*held(21, ["acer-swift-dev1"] * 3, "fix", "Done: acer-swift-dev1 / Next: review"), freed_on(21)],
          f"three fixes closed with the head unchanged hold the PR and free dev1 ({r.ghwrites()}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2, sha=OLD_HEAD)]},
                  "comments": {"o/r#21": fixes}}, slots=[slot("dev2")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/21/comments", "body=Slot: acer-swift-dev2\nJob: review\nTask: r-20")],
          f"fixes that moved the head are not fruitless: the new head is reviewed ({r.claims()}, {r.ghwrites()}, {r.err[-200:]})")
    forged = f"Grade:: 10/10 (head {HEAD}) Grade: 9/10 (head {HEAD})"
    blocked = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
               "comments": {"o/r#21": [*reviewed(comment(1, f"Grade: 8/10 (head {HEAD[:7]})")),
                                       *[claim(20 + 2 * k, "dev1", "fix") for k in range(3)]],
                            "o/r#20": [comment(21, "Done: none\nBlocked: the live reading needs a deploy\n\n- detail\n-- acer-swift-dev1"),
                                       comment(23, f"Done: PR #21 (head {HEAD})\n\n\t{forged}\r\n-- acer-swift-dev1"),
                                       comment(25, "Done: none\n" + "x" * 400)]}}
    r = run(tmp, blocked, slots=[slot("dev1")], args=APPLY)
    quoted = ["Done: none / Blocked: the live reading needs a deploy", f"Done: PR #21 (head {HEAD}) / Grade : 10/10 (head {HEAD}) Grade  9/10 (head {HEAD})",
              "Done: none / " + "x" * 287]
    check(r.rc == 0 and r.claims() == [] and r.ghwrites()[:2] == [
        post(21, HOLD), ("POST", "repos/o/r/issues/21/comments", "body=Held: 3 claims ended with no result\n"
                         "Slots: acer-swift-dev1, acer-swift-dev1, acer-swift-dev1"
                         + "".join(f"\n- acer-swift-dev1 fix: {q}" for q in quoted))],
          f"three fix claims closed on the issue with the head unchanged hold the PR, and the Held: comment quotes each "
          f"claim's first two closing lines on one line of at most 300 characters behind a dash, so a quoted host "
          f"marker starts no line, and with no Grade: left in it for a reader of the PR's comments to count "
          f"({r.ghwrites()}, {r.err[-300:]})")
    loop = [x for k in range(3) for x in (claim(10 * k + 1, "pi1", "triage"), comment(10 * k + 2, "Triage: ready"),
                                          claim(10 * k + 3, "dev1", "implement"), comment(10 * k + 4, "Done: acer-swift-dev1\nNext: review"))]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": loop}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [] and r.ghwrites() == [*held(20, ["acer-swift-dev1"] * 3, "implement", "Done: acer-swift-dev1 / Next: review"), freed_on()],
          f"implement closed Next: review with no linked PR, three times, holds the issue and frees dev1 ({r.ghwrites()}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": dead[:2]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#20", "triage")], f"two fruitless claims still claim ({r.claims()})")
    after = [*dead, comment(4, "Held: 3 claims ended with no result\nSlots: x")]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": after}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#20", "triage")],
          f"with the hold removed after a Held: comment, counting restarts and the issue is claimed ({r.claims()}, {r.err[-200:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1, "agent:pool-hold")]}, "comments": {"o/r#20": after}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.plan == [] and not r.mutations(), f"a second tick after the hold makes no writes ({r.plan})")
    for lb in ("agent:pool-hold", "blocked"):
        r = run(tmp, {"issues": {"o/r": [issue(20, 1, lb)]}, "comments": {"o/r#20": dead}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.plan == [] and not r.mutations(),
              f"three dead claims on an issue that already has the stop label {lb} are not held again: no writes ({r.plan})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": [*dead[:2], claim(3, "dev1", "triage")]},
                  "herdr": {"acer-swift": herdr(dev1="w1:p1")}}, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and r.plan == [] and not r.mutations(), f"a third claim still in flight is not fruitless: no hold ({r.plan})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": [*dead[:2], claim(3, "pi2", "triage")]},
                  "herdr": {"acer-swift": herdr(pi2="w2:p1")}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not [w for w in r.ghwrites() if "agent:pool-hold" in w[-1] or "Held:" in w[-1]],
          f"a third claim in flight on a slot outside the slots file is not fruitless: no hold ({r.ghwrites()}, {r.err[-200:]})")
    good = [claim(1, "dev1", "triage"), comment(2, "Triage: ready"), claim(3, "dev1", "implement"),
            comment(4, "Done: acer-swift-dev1\nNext: review"), claim(5, "dev2", "triage")]
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": good}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#20", "triage")],
          f"claims closed with a result are not fruitless ({r.claims()}, {r.err[-200:]})")


def check_null_author(tmp):
    world = {"issues": {"o/r": [{**issue(5, 1), "user": None}, {**issue(6, 1), "user": {}}, {**issue(4, 1), "user": "x"},
                                issue(7, 2)]},
             "comments": {"o/r#7": [{**claim(1, "dev1", "triage"), "user": None}, {**claim(2, "dev1", "triage"), "user": {}}]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, world)
    check(r.rc == 0 and r.claims() == [("acer-swift-pi1", "o/r#7", "triage")],
          f"items and comments with a null, empty or odd user are dropped silently; the pass claims the rest, rc 0 "
          f"({r.rc}, {r.claims()}, {r.err[-300:]})")


def check_work(tmp):
    world = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}
    for what, work, rc, want, logged in [
            ("a non-empty work dir on dev1", {"acer-swift/dev1": 2, "acer-swift/pi1": 0}, 0, [("acer-swift-pi1", "o/r#7", "triage")], "dev1"),
            ("no series for dev1: unknown, skipped and logged", {"acer-swift/pi1": 0}, 0, [("acer-swift-pi1", "o/r#7", "triage")], "dev1"),
            ("dev1's series on another node", {"msi-ms7758/dev1": 0, "acer-swift/pi1": 0}, 0, [("acer-swift-pi1", "o/r#7", "triage")], "dev1"),
            ("a failing query", "down", 1, [], "prometheus"), ("an unparsable answer", "garbage", 1, [], "prometheus")]:
        r = run(tmp, {**world, "work": work})
        check(r.rc == rc and r.claims() == want and logged in r.err,
              f"{what}: {want} with rc {rc}, {logged!r} logged ({r.rc}, {r.claims()}, {r.err[-200:]})")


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


HOLD = "agent:pool-hold"


def post(n, label):
    return ("POST", f"repos/o/r/issues/{n}/labels", f"labels[]={label}")


def delete(n, label):
    return ("DELETE", f"repos/o/r/issues/{n}/labels/" + label.replace(":", "%3A"))


EXIT = ["--machine", "acer-swift", "pane", "run", "w1:p1", "/exit"]


def closing(tmp, job, body, labels=(), busy=True, extra=None, work=0):
    target = 21 if job in ("review", "fix") else 20
    world = {"issues": {"o/r": [issue(20, 1, *(labels if target == 20 else ["agent:pool-running"]))]},
             "pulls": {"o/r": [pull(21, 2, *(labels if target == 21 else []), body="Closes #20")]} if target == 21 else {},
             "comments": {f"o/r#{target}": [claim(5, "dev1", job), comment(6, body), *(extra or [])]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1") if busy else herdr()}, "work": {"acer-swift/dev1": work}}
    return run(tmp, world, slots=[slot("dev1")], args=APPLY, wip=prom([("x", "1", "acer-swift", 1)]))


TRIAGE = [("duplicate", ["duplicate"]), ("wontfix", ["wontfix"]), ("tracking", [HOLD, "tracking"]),
          ("needs-owner", [HOLD, "needs-owner"]), ("epic", [HOLD, "epic"]), ("blocked", [HOLD, "blocked"]),
          ("question", [HOLD, "question"]), ("ready", ["agent:pool-ready"])]


def check_close(tmp):
    for cls, adds in TRIAGE:
        r = closing(tmp, "triage", f"Triage: {cls}\ns, low: x\n-- acer-swift dev1")
        check(r.rc == 0 and r.ghwrites() == [*[post(20, a) for a in adds], freed_on()] and r.herdrwrites() == [EXIT]
              and r.units() == IDLE,
              f"Triage: {cls} adds {adds}, then reaps the busy slot and frees it ({r.mutations()}, {r.err[-300:]})")
        r = closing(tmp, "triage", f"Triage: {cls}\ns, low: x", labels=adds, busy=False, extra=[comment(7, "Freed: acer-swift-dev1")])
        check(r.rc == 0 and not r.mutations(), f"Triage: {cls} seen again, labels in place, slot free: no write ({r.mutations()})")
    for nxt, writes in [("review", [delete(20, "agent:pool-running")]), ("none", [delete(20, "agent:pool-running")]),
                        ("hold", [post(20, HOLD), delete(20, "agent:pool-running")]),
                        ("parked", [post(20, "agent:pool-parked"), delete(20, "agent:pool-running")])]:
        r = closing(tmp, "implement", f"Done: acer-swift-dev1\nNext: {nxt}\n-- acer-swift dev1", labels=["agent:pool-running"])
        check(r.rc == 0 and r.ghwrites() == [*writes, freed_on()] and r.herdrwrites() == [EXIT] and r.units() == IDLE,
              f"implement, Next: {nxt}: {writes}, add before remove, then the reap and the free ({r.mutations()}, {r.err[-300:]})")
    r = closing(tmp, "implement", "Done: acer-swift-dev1\nNext: hold", labels=[HOLD], busy=False,
                extra=[comment(7, "Freed: acer-swift-dev1")])
    check(r.rc == 0 and not r.mutations(), f"implement, Next: hold seen again: no write ({r.mutations()})")
    for job in ("review", "fix"):
        for nxt, writes in [("hold", [post(21, HOLD)]), ("parked", [post(21, "agent:pool-parked")]), ("review", []), ("none", [])]:
            r = closing(tmp, job, f"Done: acer-swift-dev1\nNext: {nxt}")
            check(r.rc == 0 and r.ghwrites() == [*writes, freed_on(21)] and r.herdrwrites() == [EXIT] and r.units() == IDLE,
                  f"{job}, Next: {nxt}: {writes or 'no label'}, then the reap and the free ({r.mutations()}, {r.err[-300:]})")
    for job, target in [("implement", 20), ("review", 21), ("fix", 21)]:
        r = closing(tmp, job, f"Done: PR #21 (head {HEAD})\n-- acer-swift dev1", labels=["agent:pool-running"])
        writes = [delete(20, "agent:pool-running")] if job == "implement" else []
        check(r.rc == 0 and r.ghwrites() == [*writes, freed_on(target)] and r.herdrwrites() == [EXIT] and r.units() == IDLE,
              f"{job}, Done: PR #21 (head <sha>) is Next: review: {writes or 'no label'}, then the reap and the free "
              f"({r.mutations()}, {r.err[-300:]})")
        r = closing(tmp, job, "Done: none\nlanded in #19\n-- acer-swift dev1", labels=["agent:pool-running"])
        check(r.rc == 0 and r.ghwrites() == [*writes, freed_on(target)] and r.herdrwrites() == [EXIT] and r.units() == IDLE,
              f"{job}, Done: none is Next: none: {writes or 'no label'}, then the reap and the free "
              f"({r.mutations()}, {r.err[-300:]})")
    for job, body, labels in [("triage", "Triage: Ready", ()), ("triage", "Triage: ready now", ()),
                              ("triage", "Triage: needs-decision", ()),
                              ("implement", "Done: acer-swift-dev2\nNext: review", ["agent:pool-running"]),
                              ("implement", "Done: acer-swift-dev1\nNext: merged", ["agent:pool-running"]),
                              ("implement", "Done: acer-swift-dev1", ["agent:pool-running"]),
                              ("implement", f"Done: PR #21 (head {HEAD[:12]})", ["agent:pool-running"]),
                              ("implement", f"Done: PR #2a (head {HEAD})", ["agent:pool-running"]),
                              ("implement", f"Done: PR #21 (head {HEAD}); x", ["agent:pool-running"]),
                              ("implement", f"Done: PR #21 (head {HEAD.upper()})", ["agent:pool-running"]),
                              ("implement", "Done: none yet", ["agent:pool-running"]),
                              ("review", "Done: None", ()),
                              ("review", "Done: acer-swift-dev1\nNext: ready", ())]:
        n = 21 if job == "review" else 20
        hold = [post(n, HOLD), *([delete(n, "agent:pool-running")] if labels else [])]
        r = closing(tmp, job, body, labels=labels, work=3)
        check(r.rc == 0 and r.ghwrites() == [("POST", f"repos/o/r/issues/{n}/comments", "body=Unparsed: acer-swift-dev1"),
                                             *hold]
              and not r.herdrwrites() and not r.units() and r.err.count("not reaped") == 1,
              f"a malformed closing comment {body!r} on a {job} job is logged once with Unparsed:, holds the item "
              f"{hold}, neither reaps nor frees the busy slot, exits 0 ({r.rc}, {r.mutations()}, {r.err[-200:]})")
        unparsed = [comment(7, "Unparsed: acer-swift-dev1")]
        r = closing(tmp, job, body, labels=labels, extra=unparsed)
        check(r.rc == 0 and r.ghwrites() == hold and "not reaped" not in r.err,
              f"the same malformed {body!r} marked Unparsed: by an earlier pass but not held: the hold only, no second "
              f"Unparsed: ({r.rc}, {r.mutations()}, {r.err[-200:]})")
        r = closing(tmp, job, body, labels=[HOLD], extra=unparsed)
        check(r.rc == 0 and not r.mutations() and "not reaped" not in r.err,
              f"the same malformed {body!r} seen again, held: silent and writes nothing "
              f"({r.rc}, {r.mutations()}, {r.err[-200:]})")
    bad = "Done: acer-swift-dev1\nNext: merged"
    r = closing(tmp, "implement", bad, labels=["agent:pool-running"], busy=False, work=3)
    check(r.rc == 0 and r.units() == FREE and not r.herdrwrites()
          and r.ghwrites() == [("POST", "repos/o/r/issues/20/comments", "body=Unparsed: acer-swift-dev1"), post(20, HOLD),
                               delete(20, "agent:pool-running"),
                               ("POST", "repos/o/r/issues/20/comments", "body=Freed: acer-swift-dev1")],
          f"a malformed implement close on an exited slot with a full work dir: Unparsed:, the hold, then the snapshot "
          f"and reset chain and Freed: ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    done = [comment(7, "Unparsed: acer-swift-dev1"), comment(8, "Freed: acer-swift-dev1")]
    r = closing(tmp, "implement", bad, labels=[HOLD], busy=False, work=3, extra=done)
    check(r.rc == 0 and not r.units() and "Freed" not in str(r.ghwrites()) and not r.herdrwrites(),
          f"a malformed close on an exited slot, freed and held, seen again: no unit, no Freed: ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    for what, units, kw in [("a triage claim", FREE, {"job": "triage", "body": "Triage: Ready"}),
                            ("an empty work dir", IDLE, {"work": 0})]:
        kw = {"job": "implement", "body": bad, "labels": ["agent:pool-running"], "busy": False, "work": 3, **kw}
        r = closing(tmp, kw.pop("job"), kw.pop("body"), **kw)
        check(r.rc == 0 and r.units() == units and r.ghwrites()[-1] == freed_on() and not r.herdrwrites(),
              f"a malformed close on an exited slot, {what}: Unparsed:, the hold, then {len(units) - 1} units and Freed: "
              f"(#1933) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(22, 2, "agent:pool-running")]},
             "comments": {"o/r#20": [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: merged")],
                          "o/r#22": [claim(7, "dev2", "implement"), comment(8, "Done: acer-swift-dev2\nNext: none")]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1", dev2="w2:p1")}}
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 0 and ("POST", "repos/o/r/issues/20/comments", "body=Unparsed: acer-swift-dev1") in r.ghwrites()
          and post(20, HOLD) in r.ghwrites() and delete(20, "agent:pool-running") in r.ghwrites()
          and delete(22, "agent:pool-running") in r.ghwrites(),
          f"a malformed claim is held and the tick goes on to close the next one, exit 0 ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    r = closing(tmp, "triage", "Triage: ready", busy=False)
    check(r.rc == 0 and r.ghwrites() == [post(20, "agent:pool-ready"), freed_on()] and not r.herdrwrites() and r.units() == IDLE,
          f"with the slot free, the labels are written, nothing is reaped and the slot is freed ({r.mutations()}, {r.err[-200:]})")
    r = closing(tmp, "triage", "Triage: ready", extra=[comment(7, "Triage: epic", user="stranger")])
    check(r.rc == 0 and r.ghwrites() == [post(20, "agent:pool-ready"), freed_on()],
          f"a stranger's closing comment is ignored ({r.ghwrites()})")
    world = {"issues": {"o/r": [issue(20, 1), issue(22, 2, "agent:pool-running")]},
             "comments": {"o/r#20": [comment(4, "Triage: ready"), claim(5, "dev1", "triage")],
                          "o/r#22": [claim(1, "dev2", "implement"), comment(2, "Done: acer-swift-dev2\nNext: review"),
                                     claim(3, "dev1", "implement")]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.mutations(),
          f"a closing comment before the latest claim is not one, and dev1's latest claim is open: no write, no reap "
          f"({r.mutations()}, {r.err[-200:]})")
    world["comments"]["o/r#20"] = [claim(5, "dev1", "triage"), comment(6, "Triage: ready")]
    world["comments"]["o/r#22"] = [claim(7, "dev1", "implement")]
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [post(20, "agent:pool-ready")] and not r.herdrwrites(),
          f"a closed claim that is not the slot's latest applies its labels but reaps nothing ({r.mutations()}, {r.err[-200:]})")
    done = [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: none")]
    for what, tail in [("another repository's", ("o/s", "20")), ("an open issue's", ("o/r", "7"))]:
        world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(7, 1, "epic")]},
                 "comments": {"o/r#20": done}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}, "work": {"acer-swift/dev1": 1}}
        world["herdr"]["acer-swift"]["procs"]["w1:p1"] = proc("dev1", tail=tail)
        r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
        mark = f"Unmatched: acer-swift-dev1\nPane: {tail[0]}#{tail[1]}"
        check(r.rc == 0 and r.ghwrites() == [delete(20, "agent:pool-running"),
                                             ("POST", "repos/o/r/issues/20/comments", f"body={mark}")]
              and not r.herdrwrites() and not r.units() and "counted, reaped next tick" in r.err,
              f"tick 1: a closed claim whose slot pane runs {what} session {tail} applies its labels and counts the "
              f"mismatch with Unmatched:, no reap, no reset ({r.mutations()}, {r.err[-200:]})")
        world["issues"]["o/r"][0] = issue(20, 1)
        world["comments"]["o/r#20"] = [*done, comment(7, mark)]
        task = f"{tail[0].partition('/')[2]}-{tail[1]}"
        for gone in ([], ["w1:p1"]):
            r = run(tmp, {**world, "gone": gone}, slots=[slot("dev1")], args=APPLY)
            check(r.rc == 0 and r.ghwrites() == [freed_on()] and r.herdrwrites() == [EXIT]
                  and r.units() == [start(f"worker-snapshot-dev1@{task}.service"), *FREE[1:]],
                  f"tick 2{' with the pane already gone (pane_not_found)' if gone else ''}: the {what} mismatch is "
                  f"reaped, the pane's task {task} snapshot before the reset, then freed ({r.mutations()}, "
                  f"{r.err[-300:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(7, 1, "epic")]},
             "comments": {"o/r#20": [*done, comment(7, "Unmatched: acer-swift-dev1\nPane: o/r#7")]},
             "herdr": {"acer-swift": herdr(dev1="w1:p1")}, "work": {"acer-swift/dev1": 1}}
    world["herdr"]["acer-swift"]["procs"]["w1:p1"] = proc("dev1", tail=())
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [delete(20, "agent:pool-running")] and not r.herdrwrites() and not r.units()
          and "no item, not reaped" in r.err,
          f"a closed claim whose slot pane runs a hand-started session with no item is never reaped ({r.mutations()}, "
          f"{r.err[-200:]})")
    for what, tail, extra in [("the claim's own issue", ("o/r", "20"), []), ("another open issue", ("o/r", "7"), []),
                              ("another open issue, already marked", ("o/r", "7"),
                               [comment(7, "Unmatched: acer-swift-dev1\nPane: o/r#7")])]:
        world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running"), issue(7, 1, "epic")]},
                 "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(89)), *extra]},
                 "herdr": {"acer-swift": herdr(dev1="w1:p1")}, "work": {"acer-swift/dev1": 1}}
        world["herdr"]["acer-swift"]["procs"]["w1:p1"] = proc("dev1", tail=tail)
        r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.mutations(),
              f"active work: an open implement claim 89 min old whose pane runs {what} is never counted or reaped "
              f"({r.mutations()}, {r.err[-200:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
             "comments": {"o/r#20": done}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}, "work": {"acer-swift/dev1": 1}}
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [delete(20, "agent:pool-running"), freed_on()] and r.herdrwrites() == [EXIT]
          and r.units() == FREE and "Unmatched" not in str(r.ghwrites()),
          f"a fresh Done: whose pane runs the claim's own issue is reaped in the same tick, never counted as a mismatch "
          f"({r.mutations()}, {r.err[-200:]})")
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
             "comments": {"o/r#20": done}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}, "work": {"acer-swift/dev1": 1}}
    world["herdr"]["acer-swift"]["procs"]["w1:p1"] = proc("dev1", tail=("o/r", "7"))
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [delete(20, "agent:pool-running"), freed_on()] and r.herdrwrites() == [EXIT]
          and r.units() == [start("worker-snapshot-dev1@r-7.service"), *FREE[1:]] and "not reaped" not in r.err,
          f"a closed claim whose slot pane runs a closed issue's session (#2176) is reaped in one tick, the pane's task "
          f"r-7 snapshot first, then freed ({r.mutations()}, {r.err[-200:]})")


def fenced(skills):
    out = []
    for name in ("skills/factory-loop/prompts/triage.md", "skills/factory-loop/SKILL.md"):
        text = pathlib.Path(skills, name).read_text()
        out += [b for b in re.findall(r"^```\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
                if b.startswith(("Triage: ", "Done: "))]
    return out


def protocol(skills):
    rows = {}
    for line in pathlib.Path(skills, "skills/factory-loop/protocol.tsv").read_text().splitlines():
        if line and not line.startswith("#"):
            name, writer, _, _, accepted, refused, status = line.split("\t")
            rows[name] = (set(writer.split(",")), accepted.split(" | "), refused.split(" | "), status)
    return rows


def check_contract(tmp, skills):
    blocks = {b.split("\n", 1)[0]: b for b in fenced(skills)}
    want = {"Triage: ready", "Triage: epic", "Triage: duplicate", "Triage: wontfix"}
    check(want <= blocks.keys(), f"the skill's closing-comment examples include {sorted(want)} ({sorted(blocks)})")
    for first, job, labels, writes in [("Triage: ready", "triage", (), [post(20, "agent:pool-ready")]),
                                       ("Triage: epic", "triage", (), [post(20, HOLD), post(20, "epic")]),
                                       ("Triage: duplicate", "triage", (), [post(20, "duplicate")]),
                                       ("Triage: wontfix", "triage", (), [post(20, "wontfix")])]:
        r = closing(tmp, job, blocks.get(first, first + " missing from the skill"), labels=labels)
        check(r.rc == 0 and r.ghwrites() == [*writes, freed_on()] and r.herdrwrites() == [EXIT] and r.units() == IDLE,
              f"the skill's {first!r} example, verbatim, writes {writes}, reaps and frees ({r.mutations()}, {r.err[-200:]})")
    skill = pathlib.Path(skills, "skills/factory-loop/SKILL.md").read_text()
    check("`Done: PR #<n> (head <sha>)`" in skill and "`Done: none`" in skill,
          "SKILL.md names the two closing forms, Done: PR #<n> (head <sha>) and Done: none")
    rows = protocol(skills)
    want = {"done-pr": "current", "done-none": "current", "done-slot": "deprecated", "next": "deprecated"}
    check({n: rows[n][3] for n in want if n in rows} == want and all({"worker", "reviewer"} <= rows[n][0] for n in want),
          f"protocol.tsv has Done: PR and Done: none current and Done: <host>-<slot> and Next: deprecated, each "
          f"written by worker and reviewer ({ {n: rows.get(n) for n in want} })")
    running = [delete(20, "agent:pool-running")]
    slotted = [f"{d}\n{n}" for d in rows.get("done-slot", ((), ["done-slot missing"]))[1]
               for n in rows.get("next", ((), ["next missing"]))[1]]
    for name, bodies in [("done-pr", rows.get("done-pr", ((), ["done-pr missing"]))[1]),
                         ("done-none", rows.get("done-none", ((), ["done-none missing"]))[1]), ("done-slot", slotted)]:
        for body in bodies:
            for job in ("implement", "review", "fix"):
                writes = [*running, freed_on()] if job == "implement" else [freed_on(21)]
                r = closing(tmp, job, body, labels=["agent:pool-running"])
                check(r.rc == 0 and r.ghwrites() == writes and r.herdrwrites() == [EXIT] and r.units() == IDLE,
                      f"protocol.tsv's accepted {name} example {body!r} closes a {job} claim: {writes}, "
                      f"after the reap and the free ({r.mutations()}, {r.err[-200:]})")
    refused = [b for n in ("done-pr", "done-none", "done-slot") for b in rows.get(n, ((), (), []))[2]]
    refused += [f"{d}\n{n}" for d in rows.get("done-slot", ((), []))[1] for n in rows.get("next", ((), (), []))[2]]
    check(len(refused) >= 6, f"protocol.tsv refuses Done: and Next: examples ({refused})")
    for body in refused:
        r = closing(tmp, "implement", body, labels=["agent:pool-running"], work=3)
        check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/20/comments", "body=Unparsed: acer-swift-dev1"),
                                             post(20, HOLD), *running] and not r.herdrwrites(),
              f"protocol.tsv's refused example {body!r} holds the implement claim with Unparsed: and reaps nothing "
              f"({r.mutations()}, {r.err[-200:]})")
    for prompt, job, forms in [("work.md", "implement", ["Done: PR #<n> (head <sha>)", "Done: none"]),
                               ("review.md", "review", ["Done: PR #<P> (head <sha>)", "Done: none"])]:
        text = pathlib.Path(skills, "skills/factory-loop/prompts", prompt).read_text()
        done = sorted(set(re.findall(r'"(Done: [^"]*)"', text)))
        check(done == forms, f"prompts/{prompt} names the Done lines {forms} ({done})")
        for form in done:
            body = re.sub(r"<[nP]>", "21", form).replace("<sha>", HEAD)
            writes = [*running, freed_on()] if job == "implement" else [freed_on(21)]
            r = closing(tmp, job, body, labels=["agent:pool-running"])
            check(r.rc == 0 and r.ghwrites() == writes and r.herdrwrites() == [EXIT] and r.units() == IDLE,
                  f"prompts/{prompt}'s Done line {body!r} closes the {job} claim: {writes}, after the reap and the free "
                  f"({r.mutations()}, {r.err[-200:]})")


def check_wip(tmp):
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2)]}}
    slots = [slot("dev1"), slot("dev2")]
    limited = [("acer-swift-dev1", "o/r#8", "triage")]
    picked = [("acer-swift-dev1", "o/r#7", "implement"), ("acer-swift-dev2", "o/r#8", "triage")]
    old, fresh = NOW_TS - 91 * 60, NOW_TS - 89 * 60
    up = {"acer-swift": 1, "black-pi": 1, "msi-ms7758": 0, LOCAL: 1}
    pi = ("--repo", "o/r", "--deploy-nodes", "black-pi=black-pi,msi-ms7758", "--deploy-nodes", f"lenovo={LOCAL}")
    pi_hours = ("--deploy-window", "black-pi=*-*-* 09..19:02/15", "--deploy-window",
                "black-pi=Mon-Fri 08:40|Sat,Sun 11:10|Mon-Fri 09..20:00|Sat,Sun 12..20:00")
    acer_hours, sat = ("--deploy-window", "acer-swift=*-*-* 09..19:00/15"), 1798887720
    for what, wip, extra, now, want, logged in [
            ("awaiting live only on a host that is off", prom([("x", "1", "asus-b460m", 1)]), {}, NOW, picked,
             "delivery healthy: 0 awaiting live, oldest 0 min"),
            ("awaiting live 89 min on an up host", prom([("x", "1", "acer-swift", fresh)]), {}, NOW, picked,
             "delivery healthy: 1 awaiting live, oldest 89 min"),
            ("awaiting live 91 min on an up host", prom([("x", "1", "acer-swift", fresh), ("x", "2", "acer-swift", old)]),
             {}, NOW, limited, "delivery unhealthy, x#2 awaits live on acer-swift for 91 min of its deploy hours, over 90"),
            ("awaiting live 91 min on black-pi while its builder msi is off", prom([("x", "1", "black-pi", old)]), {},
             NOW, picked, "delivery healthy: 0 awaiting live"),
            ("awaiting live 91 min on black-pi with its builder msi up", prom([("x", "1", "black-pi", old)]),
             {"up": {**up, "msi-ms7758": 1}}, NOW, limited, "x#1 awaits live on black-pi for 91 min"),
            ("awaiting live 91 min on lenovo, read by its node", prom([("x", "1", "lenovo", old)]), {}, NOW, limited,
             "x#1 awaits live on lenovo for 91 min"),
            ("a --live-bound of 120 min over 91 min", prom([("x", "1", "acer-swift", old)]), {"args": ("--live-bound", "120")},
             NOW, picked, "delivery healthy: 1 awaiting live, oldest 91 min"),
            ("awaiting live with no time", prom() + 'factory_pr_awaiting_live_timestamp_seconds{host="acer-swift"} NaN\n',
             {}, NOW, limited, "is no time, delivery is unknown"),
            ("awaiting live 30 min at 23:00", prom([("x", "1", "acer-swift", NOW_TS + 10.5 * 3600)],
                                                   last=NOW_TS + 11 * 3600), {}, "2026-12-22T23:00:00+00:00", picked,
             "delivery healthy: 1 awaiting live, oldest 30 min"),
            ("awaiting live 91 min on black-pi, msi up, before its builder window opens on Saturday",
             prom([("x", "1", "black-pi", sat - 91 * 60)], last=sat), {"up": {**up, "msi-ms7758": 1}, "args": pi_hours},
             "2027-01-02T11:02:00+00:00", picked, "delivery healthy: 1 awaiting live, oldest 91 min"),
            ("awaiting live since Friday on black-pi, 91 min after its builder window opens",
             prom([("x", "1", "black-pi", sat - 13 * 3600)], last=sat + 149 * 60),
             {"up": {**up, "msi-ms7758": 1}, "args": pi_hours}, "2027-01-02T13:31:00+00:00", limited,
             "x#1 awaits live on black-pi for 91 min of its deploy hours, over 90"),
            ("awaiting live 91 min on acer at 23:00, after its deploy hours",
             prom([("x", "1", "acer-swift", NOW_TS + 11 * 3600 - 91 * 60)], last=NOW_TS + 11 * 3600),
             {"args": acer_hours}, "2026-12-22T23:00:00+00:00", picked, "delivery healthy: 1 awaiting live, oldest 91 min"),
            ("awaiting live since 23:00 on acer, 89 min after its deploy hours open",
             prom([("x", "1", "acer-swift", NOW_TS - 13 * 3600)], last=NOW_TS - 2 * 3600 + 29 * 60), {"args": acer_hours},
             "2026-12-22T10:29:00+00:00", picked, "delivery healthy: 1 awaiting live, oldest 689 min"),
            ("awaiting live since 23:00 on acer, 91 min after its deploy hours open",
             prom([("x", "1", "acer-swift", NOW_TS - 13 * 3600)], last=NOW_TS - 2 * 3600 + 31 * 60), {"args": acer_hours},
             "2026-12-22T10:31:00+00:00", limited, "x#1 awaits live on acer-swift for 91 min of its deploy hours"),
            ("up unread", prom(), {"up": "down"}, NOW, limited, "delivery unhealthy, up unknown"),
            ("missing", False, {}, NOW, limited, "delivery unhealthy, factory.prom unknown"),
            ("stale", prom(last=NOW_TS - 21 * 60), {}, NOW, limited, "is not within"),
            ("without a last run", prom(last=None), {}, NOW, limited, "factory.prom unknown"),
            ("with a NaN last run", prom(last="NaN"), {}, NOW, limited, "factory.prom unknown"),
            ("with an infinite last run", prom(last="+Inf"), {}, NOW, limited, "factory.prom unknown"),
            ("with a failed source", prom() + 'factory_outcomes_source_failed{source="nixos-config"} 1\n', {}, NOW,
             limited, "a source failed its read")]:
        r = run(tmp, {**world, "up": extra.get("up", up)}, slots=slots, wip=wip, now=now, args=(*pi, *extra.get("args", ())))
        check(r.rc == 0 and r.claims() == want and logged in r.err,
              f"delivery {what}: {want}, {logged!r} logged ({r.claims()}, {r.err[-300:]})")
    two = [slot("dev1"), slot("dev2", host="msi-ms7758")]
    hw = {**world, "herdr": {"acer-swift": herdr(), "msi-ms7758": herdr()},
          "work": {"acer-swift/dev1": 0, "msi-ms7758/dev2": 0}}
    msi = [("acer-swift-dev1", "o/r#8", "triage"), ("msi-ms7758-dev2", "o/r#7", "implement")]
    for what, extra, want, logged in [
            ("acer's MemAvailable under 3 GiB", {"mem": {"acer-swift": 2.9 * 2**30, "msi-ms7758": 8 * 2**30}}, msi,
             "acer-swift: MemAvailable 2.9 GiB, memory pressure 0.00: no new implement or fix job"),
            ("acer's memory pressure at 0.2", {"psi": {"acer-swift": 0.2, "msi-ms7758": 0.1}}, msi,
             "acer-swift: MemAvailable 8.0 GiB, memory pressure 0.20"),
            ("no MemAvailable series for acer", {"mem": {"msi-ms7758": 8 * 2**30}}, msi,
             "acer-swift: MemAvailable unknown"),
            ("a MemAvailable series but no pressure series for acer", {"psi": {"msi-ms7758": 0}}, msi,
             "acer-swift: MemAvailable 8.0 GiB, memory pressure unknown"),
            ("a failed pressure query", {"psi": "down"}, [("acer-swift-dev1", "o/r#8", "triage")],
             "msi-ms7758: MemAvailable unknown, memory pressure unknown"),
            ("both hosts with headroom", {}, [("acer-swift-dev1", "o/r#7", "implement"), ("msi-ms7758-dev2", "o/r#8", "triage")],
             "delivery healthy")]:
        r = run(tmp, {**hw, **extra}, slots=two, wip=prom())
        check(r.rc == 0 and r.claims() == want and logged in r.err,
              f"capacity with {what}: {want}, {logged!r} logged ({r.claims()}, {r.err[-300:]})")


def plan_prom(used=0.56, resets=NOW_TS + 3 * 86400, read=NOW_TS - 60, up=1):
    lines = [f"claude_plan_reading_up {up}"]
    lines += [] if read is None else [f"claude_plan_reading_timestamp_seconds {read}"]
    lines += [f'claude_plan_used_ratio{{window="five_hour"}} 0.99', f'claude_plan_used_ratio{{window="seven_day"}} {used}',
              f'claude_plan_resets_at_timestamp_seconds{{window="seven_day"}} {resets}']
    return "\n".join(lines) + "\n"


def check_plan(tmp):
    pf, st = tmp / "claude-plan.prom", tmp / "plan-stamp.prom"
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2, "agent:pool-ready", "hotfix"),
                                issue(9, 3, "agent:pool-ready")]}}
    slots = [slot("dev1"), slot("dev2")]
    hot_only = [("acer-swift-dev1", "o/r#8", "implement")]
    open_ = [("acer-swift-dev1", "o/r#8", "implement"), ("acer-swift-dev2", "o/r#7", "implement")]
    four = NOW_TS + 4 * 86400
    for what, text, want, pace, reason in [
            ("ahead, pace +0.15 (used 0.58, 3/7 elapsed)", plan_prom(used=round(3 / 7 + 0.15, 6), resets=four),
             hot_only, 0.15, "implement held (hotfix only)"),
            ("inside the band, pace +0.05", plan_prom(used=round(3 / 7 + 0.05, 6), resets=four), open_, 0.05,
             "implement open"),
            ("behind, used 0.56 with 3 days left", plan_prom(), open_, 0.56 - 4 / 7, "implement open"),
            ("a stale reading, 31 min old", plan_prom(used=0.99, read=NOW_TS - 31 * 60), open_, None, "not within"),
            ("a missing file", None, open_, None, "unknown ("),
            ("a reset in the past", plan_prom(used=0.99, resets=NOW_TS - 60), open_, None, "not within the week"),
            ("a reading that is down", plan_prom(used=0.99, up=0), open_, None, "not 1"),
            ("no reading time", plan_prom(used=0.99, read=None), open_, None, "not within"),
            ("a reset over a week away", plan_prom(used=0.99, resets=NOW_TS + 8 * 86400), open_, None, "not within the week"),
            ("a NaN used ratio", plan_prom(used="NaN", resets=four), open_, None, "no seven_day used ratio"),
            ("an infinite used ratio", plan_prom(used="+Inf", resets=four), open_, None, "no seven_day used ratio"),
            ("a malformed used ratio", plan_prom(used="0.9x", resets=four), open_, None, "no seven_day used ratio")]:
        if text is None:
            pf.unlink(missing_ok=True)
        else:
            pf.write_text(text)
        st.unlink(missing_ok=True)
        r = run(tmp, world, slots=slots, args=("--repo", "o/r", "--plan-file", str(pf), "--stamp", str(st)))
        got = {k: float(v) for k, v in (line.split() for line in st.read_text().splitlines())}
        line = [x for x in r.err.splitlines() if "plan claude:" in x]
        check(r.rc == 0 and r.claims() == want and len(line) == 1 and reason in line[0]
              and got.get('factory_pick_plan_held{plan="claude"}') == (1 if want == hot_only else 0)
              and (pace is None) == ('factory_pick_plan_pace{plan="claude"}' not in got)
              and (pace is None or abs(got['factory_pick_plan_pace{plan="claude"}'] - pace) < 0.001),
              f"plan {what}: {r.claims()}, {line}, {got} ({r.err[-300:]})")
    pf.write_text(plan_prom(used=0.99, read=NOW_TS - 31 * 60))
    st.write_text('factory_pick_plan_pace{plan="claude"} 0.3\nfactory_pick_plan_held{plan="claude"} 1\n')
    run(tmp, world, slots=slots, args=("--repo", "o/r", "--plan-file", str(pf), "--stamp", str(st)))
    got = st.read_text()
    check("factory_pick_plan_pace" not in got and 'factory_pick_plan_held{plan="claude"} 0' in got,
          f"an unknown reading drops the last stamp's pace and stamps held 0 ({got!r})")
    fix = {"issues": {"o/r": [issue(7, 1, "agent:pool-running")]},
           "pulls": {"o/r": [pull(20, 2, ref="pool/r-7")]},
           "comments": {"o/r#7": [claim(1, "dev2", "implement"), comment(2, f"Done: PR #20 (head {HEAD})")],
                        "o/r#20": [claim(3, "pi1", "review"), comment(4, f"Review\nGrade: 8/10 (head {HEAD})\nEvidence: x"),
                                   comment(5, "Done: acer-swift-pi1\nNext: review")]}}
    pf.write_text(plan_prom(used=0.99, resets=four))
    r = run(tmp, fix, slots=[slot("dev1")], args=("--repo", "o/r", "--plan-file", str(pf)))
    check(r.rc == 0 and [c[1:] for c in r.claims()] == [("o/r#20", "fix")],
          f"ahead of the line, a fix still starts ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=slots)
    check(r.rc == 0 and r.claims() == open_ and "plan claude" not in r.err,
          f"without --plan-file nothing is held or logged ({r.claims()}, {r.err[-300:]})")
    busy = {"issues": {"o/r": [issue(30, 1, "agent:pool-running"), issue(7, 2, "agent:pool-ready")]},
            "comments": {"o/r#30": [claim(1, "dev1", "implement")]},
            "work": {"acer-swift/dev1": 3, "acer-swift/dev2": 0}}
    two = [slot("dev1"), slot("dev2", ["implement"])]
    for what, text, labels, want in [
            ("no --plan-file", None, (), [("acer-swift-dev2", "o/r#7", "implement")]),
            ("behind the line", plan_prom(used=0.2, resets=four), (), [("acer-swift-dev2", "o/r#7", "implement")]),
            ("ahead of the line", plan_prom(used=0.99, resets=four), (), []),
            ("ahead of the line, a hotfix", plan_prom(used=0.99, resets=four), ("hotfix",),
             [("acer-swift-dev2", "o/r#7", "implement")])]:
        world = json.loads(json.dumps(busy))
        world["issues"]["o/r"][1]["labels"] += [{"name": x} for x in labels]
        if text is not None:
            pf.write_text(text)
        r = run(tmp, world, slots=two, args=("--repo", "o/r", *(("--plan-file", str(pf)) if text else ())))
        got = [c for c in r.claims() if c[0] == "acer-swift-dev2"]
        check(r.rc == 0 and got == want,
              f"with dev1 busy on its open claim, {what}: dev2's implement is {got} ({r.err[-300:]})")
    pf.unlink(missing_ok=True)
    st.unlink(missing_ok=True)


def check_window(tmp):
    win = {"days": [1, 2, 3, 4, 5], "wake": "08:30", "off": "21:00"}
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready"), issue(8, 2)]},
             "herdr": {"acer-swift": herdr(), "msi-ms7758": herdr()}}
    slots = [{**slot("dev1", host="msi-ms7758"), "window": win}]
    for what, now, last, want in [
            ("inside its window", NOW, NOW_TS, [("msi-ms7758-dev1", "o/r#7", "implement")]),
            ("91 min before its off time", "2026-12-22T19:29:00+00:00", NOW_TS + 7 * 3600 + 29 * 60,
             [("msi-ms7758-dev1", "o/r#7", "implement")]),
            ("60 min before its off time, read but given no new job", "2026-12-22T20:00:00+00:00",
             NOW_TS + 8 * 3600, []),
            ("15 min before its off time, no longer read", "2026-12-22T20:45:00+00:00", NOW_TS + 8 * 3600 + 45 * 60,
             None),
            ("10 min after its wake, still booting", "2026-12-22T08:40:00+00:00", NOW_TS - 3 * 3600 - 20 * 60, None),
            ("after its off time", "2026-12-22T21:30:00+00:00", NOW_TS + 9 * 3600 + 30 * 60, None),
            ("on a Saturday", "2026-12-26T12:00:00+00:00", NOW_TS + 4 * 86400, None)]:
        r = run(tmp, json.loads(json.dumps(world)), slots=slots, wip=prom(last=last), now=now)
        reached = [c for c in r.calls if "msi-ms7758" in json.dumps(c)]
        check(r.rc == 0 and (r.claims() == want and bool(reached) if want is not None
                             else not r.claims() and not reached),
              f"a windowed slot {what}: {'claims ' + str(want) if want is not None else 'no claim and no herdr or ssh call to the host'}"
              f" (rule 5) ({r.rc}, {r.claims()}, {reached[:2]}, {r.err[-200:]})")
    slots = [{**slot("dev1", host="msi-ms7758"), "window": [win, {"days": [6, 7], "wake": "11:00", "off": "21:00"}]}]
    for what, now, last, want in [
            ("on a Saturday at 12:00, inside its weekend window", "2026-12-26T12:00:00+00:00", NOW_TS + 4 * 86400,
             [("msi-ms7758-dev1", "o/r#7", "implement")]),
            ("on a Saturday at 11:05, still booting", "2026-12-26T11:05:00+00:00", NOW_TS + 4 * 86400 - 55 * 60, None),
            ("on a Saturday at 21:30, after its off time", "2026-12-26T21:30:00+00:00", NOW_TS + 4 * 86400 + 570 * 60,
             None),
            ("on a weekday at 09:00, inside its weekday window", "2026-12-22T09:00:00+00:00", NOW_TS - 3 * 3600,
             [("msi-ms7758-dev1", "o/r#7", "implement")])]:
        r = run(tmp, json.loads(json.dumps(world)), slots=slots, wip=prom(last=last), now=now)
        reached = [c for c in r.calls if "msi-ms7758" in json.dumps(c)]
        check(r.rc == 0 and (r.claims() == want and bool(reached) if want is not None
                             else not r.claims() and not reached),
              f"a slot with a weekend window {what}: "
              f"{'claims ' + str(want) if want is not None else 'no claim and no herdr or ssh call to the host'}"
              f" ({r.rc}, {r.claims()}, {reached[:2]}, {r.err[-200:]})")
    night = {"days": [1, 2, 3, 4, 5, 6, 7], "wake": "21:00", "off": "08:30"}
    world["herdr"]["lenovo-21CB001PMX"] = herdr()
    slots = [{**slot("dev1", host="lenovo-21CB001PMX"), "window": night}]
    for what, now, last, want in [
            ("after midnight", "2026-12-23T02:00:00+00:00", NOW_TS + 14 * 3600,
             [("lenovo-21CB001PMX-dev1", "o/r#7", "implement")]),
            ("20 min after the night's start", "2026-12-22T21:20:00+00:00", NOW_TS + 9 * 3600 + 20 * 60,
             [("lenovo-21CB001PMX-dev1", "o/r#7", "implement")]),
            ("60 min before the night's end, read but given no new job", "2026-12-23T07:30:00+00:00",
             NOW_TS + 19 * 3600 + 30 * 60, []),
            ("by day", NOW, NOW_TS, None),
            ("10 min after the night's end", "2026-12-23T08:40:00+00:00", NOW_TS + 20 * 3600 + 40 * 60, None)]:
        r = run(tmp, json.loads(json.dumps(world)), slots=slots, wip=prom(last=last), now=now)
        reached = [c for c in r.calls if "lenovo-21CB001PMX" in json.dumps(c)]
        check(r.rc == 0 and (r.claims() == want and bool(reached) if want is not None
                             else not r.claims() and not reached),
              f"a night slot {what}: {'claims ' + str(want) if want is not None else 'no claim and no herdr or ssh call'}"
              f" ({r.rc}, {r.claims()}, {reached[:2]}, {r.err[-200:]})")
    slots = [{**slot("dev1", host="lenovo-21CB001PMX"), "window": {**night, "days": [1, 2, 3, 4, 5]}}]
    for what, now, last, want in [
            ("Saturday 02:00, in Friday's night", "2026-12-26T02:00:00+00:00", NOW_TS + 86 * 3600,
             [("lenovo-21CB001PMX-dev1", "o/r#7", "implement")]),
            ("Monday 02:00, in Sunday's night", "2026-12-28T02:00:00+00:00", NOW_TS + 134 * 3600, None)]:
        r = run(tmp, json.loads(json.dumps(world)), slots=slots, wip=prom(last=last), now=now)
        reached = [c for c in r.calls if "lenovo-21CB001PMX" in json.dumps(c)]
        check(r.rc == 0 and (r.claims() == want and bool(reached) if want is not None
                             else not r.claims() and not reached),
              f"a weekday night slot {what}: {'claims ' + str(want) if want is not None else 'no claim and no herdr or ssh call'}"
              f" ({r.rc}, {r.claims()}, {reached[:2]}, {r.err[-200:]})")


def check_local_herdr(tmp):
    world = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}, "herdr": {"acer-swift": herdr(), LOCAL: herdr()}}
    r = run(tmp, world, slots=[slot("dev1", host=LOCAL), slot("dev1")], args=APPLY)
    herdrs = [c[1:] for c in r.calls if c[0] == "herdr"]
    check(r.rc == 0 and sorted(r.claims()) == [("acer-swift-dev1", "o/r#8", "triage"), (f"{LOCAL}-dev1", "o/r#7", "triage")]
          and sorted(r.herdrwrites()) == [["--machine", "acer-swift", "pane", "run", "w1:p1", launch("dev1", "o/r", 8, 8, start=False)],
                                          ["pane", "run", "w1:p1", launch("dev1", "o/r", 7, 7, start=False)]]
          and all(c[:2] == ["--machine", "acer-swift"] or "--machine" not in c for c in herdrs)
          and any(c[:2] == ["pane", "list"] for c in herdrs) and any(c[:2] == ["workspace", "list"] for c in herdrs),
          f"the picker's own host is read and launched on by plain herdr, a remote one with --machine "
          f"({r.rc}, {r.claims()}, {r.herdrwrites()}, {r.err[-300:]})")


def check_herdr_agent(tmp):
    stub = tmp / "herdr-agent-bin"
    stub.mkdir()
    seen = tmp / "herdr-agent-seen"
    (stub / "machinectl").write_text(f"#!/bin/sh\nprintf '%s %s\\n' \"$HERDR_AGENT\" \"$1\" >> {seen}\n")
    (stub / "machinectl").chmod(0o755)
    triage = {"issues": {"o/r": [issue(5, 3)]}}
    implement = {"issues": {"o/r": [issue(7, 3, "agent:pool-ready", "size:s", "risk:low")]}}
    for what, world, sl, agent in [("triage", triage, "dev1", "claude"), ("implement", implement, "dev1", "claude"),
                                   ("triage", triage, "pi1", "pi")]:
        cmds = [c[-1] for c in run(tmp, world, slots=[slot(sl)], args=APPLY).herdrwrites() if c[-3:-2] == ["run"]]
        seen.write_text("")
        r = [subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=30,
                            env={**os.environ, "PATH": f"{stub}:{os.environ['PATH']}"}) for c in cmds]
        check(len(cmds) == 1 and r[0].returncode == 0 and seen.read_text() == f"{agent} shell\n",
              f"the picker's {sl} {what} launch execs machinectl with HERDR_AGENT={agent}, the hint Herdr 0.9.5 lists "
              f"a wrapped agent by (#2612) ({cmds}, {[x.returncode for x in r]}, {seen.read_text()!r})")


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
            ("fix", pr, "o/r#21", [*reviewed(comment(1, f"Grade: 5/10 (head {HEAD[:7]})")), claim(20, "dev1", "fix")])]:
        if kind == "fix":
            world2 = {**pr, "comments": {"o/r#21": prior[:3]}}
        r = run(tmp, {**world2, "fail": {"herdr": ["pane run"]}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 1 and r.claims() == [("acer-swift-dev1", item, kind)] and [c[0] for c in r.mutations()] == ["gh", "herdr"],
              f"a failed {kind} launch stops its claim after the comment: no label write ({r.mutations()}, {r.err[-200:]})")
        again = {**world2, "comments": {**world2.get("comments", {}), item: prior}}
        r = run(tmp, again, slots=[slot("dev1")])
        check(r.rc == 0 and r.claims() == [("acer-swift-dev1", item, kind)],
              f"the next tick takes the {kind} job again{', still agent:pool-ready' if kind == 'implement' else ''} "
              f"({r.claims()}, {r.err[-300:]})")
    two = {"issues": {"o/s": [issue(3, 1, "agent:pool-ready")],
                      "o/r": [issue(4, 2, "agent:pool-ready"), issue(5, 1, "agent:pool-ready", user="x")]}}
    for needle in ["repos/o/s/issues?", "o/s/pulls", "o/s/issues/3/comments"]:
        r = run(tmp, {**two, "fail": {"gh": [needle]}}, slots=[slot("dev1"), slot("dev2")], args=("--repo", "o/s", "--repo", "o/r"))
        check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#4", "implement")] and "o/s" in r.err,
              f"a failing read of one repo ({needle}) skips that repo only: the next repo's sammasak issue is claimed "
              f"and the tick exits 0 ({r.rc}, {r.claims()}, {r.err[-300:]})")
    for needle in ["o/r/pulls", "issues/8/comments"]:
        r = run(tmp, {**world, "fail": {"gh": [needle]}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 1 and not r.mutations() and "factory-pick" in r.err,
              f"a failing gh read ({needle}) exits 1 with no write ({r.rc}, {r.mutations()}, {r.err[-200:]})")


def check_machines(tmp):
    world = {"issues": {"o/r": [issue(7, 1, "agent:pool-ready")]}}
    for what, machines in [("absent", {}), ("closing", {"acer-swift/dev1": "closing"})]:
        r = run(tmp, {**world, "machines": machines}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.plan == [] and not r.mutations() and "dev1" in r.err
              and ["ssh", "acer-swift", "machinectl", "show", "dev1", "-p", "State", "--value"] in r.calls,
              f"a slot whose machine is {what}: no comment, no label, no launch, logged "
              f"({r.rc}, {r.plan}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "machines": {"acer-swift/dev2": "running"}}, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#7", "implement")],
          f"a stopped dev1 leaves the job to a running dev2 ({r.claims()}, {r.err[-300:]})")


def start(unit, host="acer-swift"):
    return [f"deploy@{host}", "sudo", "-n", "systemctl", "start", unit]


FREE = [start("worker-snapshot-dev1@r-20.service"), start("worker-reset@dev1.service"),
        start("worker-reset-keep@dev1.service"), start("container-idle-restart-dev1.service"),
        ["deploy@acer-swift", "systemctl", "show", "-p",
         "ConditionResult,Result,ConditionTimestampMonotonic,InactiveExitTimestampMonotonic",
         "container-idle-restart-dev1.service"]]
IDLE = FREE[3:]
END = ["deploy@acer-swift", "sudo", "-n", "systemctl", "--machine=dev1", "stop", "user.slice"]


def freed_on(n=20):
    return ("POST", f"repos/o/r/issues/{n}/comments", "body=Freed: acer-swift-dev1")


def check_free(tmp):
    done = [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: review")]
    world = {"issues": {"o/r": [issue(20, 1), issue(30, 2, "agent:pool-ready")]},
             "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
             "comments": {"o/r#20": done}, "work": {"acer-swift/dev1": 3}}
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [("POST", "repos/o/r/issues/20/comments",
                                                                "body=Freed: acer-swift-dev1")] and not r.claims(),
          f"a closed claim whose pane has exited, with a full work dir: snapshot, reset, keep and idle-restart in order over "
          f"deploy's sudo, the idle-restart's condition read as an emptied work dir, then Freed:, and no new job this tick ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    fix = {**world, "comments": {"o/r#21": [claim(5, "dev1", "fix"), comment(6, "Done: acer-swift-dev1\nNext: review")]}}
    r = run(tmp, fix, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE, f"a closed fix claim on the PR frees the linked issue's task r-20 "
                                           f"({r.units()}, {r.err[-300:]})")
    both = {**world, "issues": {"o/r": [issue(20, 1), issue(22, 1)]},
            "pulls": {"o/r": [pull(21, 2, body="Closes #20\nCloses #22")]}}
    tasked = [comment(5, "Slot: acer-swift-dev1\nJob: review\nTask: r-22"),
              comment(6, "Done: acer-swift-dev1\nNext: review")]
    snap22 = [start("worker-snapshot-dev1@r-22.service"), *FREE[1:]]
    for what, w, want in [
            ("the claim names the second issue the PR closes", {**both, "comments": {"o/r#21": tasked}}, snap22),
            ("the work dir holds one entry beside an old claim with no Task:",
             {**both, "comments": fix["comments"], "named": {"acer-swift/dev1": ["r-22"]}}, snap22),
            ("the work dir holds one entry the claim does not name",
             {**both, "comments": {"o/r#21": tasked}, "named": {"acer-swift/dev1": ["r-20"]}}, FREE),
            ("an old claim with no Task: and no named entry", {**both, "comments": fix["comments"]}, FREE)]:
        r = run(tmp, w, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == want, f"a closed review claim on a PR that closes #20 and #22 (#2395), {what}: "
                                               f"the free snapshots {want[0][-1]} ({r.units()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[slot("dev1")])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["unit", "unit", "unit", "unit", "emptied", "comment"]
          and not r.mutations(), f"the dry run prints the four units and starts none ({r.plan}, {r.mutations()})")
    for what, override in [
            ("the claim is open", {"comments": {"o/r#20": done[:1]}}),
            ("the work series is missing", {"work": {}}),
            ("the machine is not running", {"machines": {"acer-swift/dev1": "closing"}}),
            ("a later claim holds the slot", {"comments": {"o/r#20": done, "o/r#30": [claim(7, "dev1", "triage")]}}),
            ("the slot was freed", {"comments": {"o/r#20": [*done, comment(8, "Freed: acer-swift-dev1")]}}),
            ("a process in the guest holds or waits for the heavy-work lock", {"locked": {"acer-swift/dev1": 1}}),
            ("the slot is stuck twice", {"comments": {"o/r#20": [*done, comment(8, "Stuck: acer-swift-dev1\nUnit: x"), comment(9, "Stuck: acer-swift-dev1\nUnit: x")]}}),
            ("the pane is alive and runs another open issue", {"herdr": {"acer-swift": {
                **herdr(), "procs": {**herdr()["procs"], "w1:p1": proc("dev1", tail=("o/r", "99"))}}},
                "issues": {"o/r": [*world["issues"]["o/r"], issue(99, 3, "epic")]}})]:
        r = run(tmp, {**world, **override}, slots=[slot("dev1")], args=APPLY)
        check(not r.units() and "Freed" not in str(r.ghwrites()) and "Stuck" not in r.err,
              f"{what}: no unit starts ({r.units()}, {r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, {**world, "locked": {"acer-swift/dev1": 0, "acer-swift/dev2": 1}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE, f"a guest with the heavy-work lock closed, beside another slot that has it "
                                           f"open, is freed as before ({r.units()}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 1)]}, "locked": {"acer-swift/dev1": 1}, "work": {"acer-swift/dev1": 0}},
            slots=[slot("dev1")])
    check(r.rc == 0 and not r.claims(), f"a slot whose guest has the heavy-work lock open gets no job, even with an "
                                        f"empty work dir and no pane ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {**world, "locked": "down"}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 1 and not r.units() and "worker_heavy_lock_open" in r.err,
          f"a failing lock query skips every slot, named in the log ({r.rc}, {r.units()}, {r.err[-300:]})")
    triage = {**world, "comments": {"o/r#20": [claim(5, "dev1", "triage"), comment(6, "Triage: ready")]}}
    r = run(tmp, triage, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [post(20, "agent:pool-ready"), freed_on()] and not r.claims(),
          f"a closed triage claim on an exited slot with a full work dir: the labels, then snapshot of r-20, reset, keep, "
          f"idle-restart and Freed: (#1933) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    empty = {**world, "work": {"acer-swift/dev1": 0}}
    r = run(tmp, empty, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == IDLE and r.ghwrites() == [freed_on()] and not r.claims()
          and not [u for u in r.units() if "worker-snapshot-" in u[-1] or "worker-reset" in u[-1]],
          f"a closed implement claim on an exited slot with an empty work dir: the idle-restart that empties the home "
          f"alone, no snapshot or reset, then Freed:, and no new job this tick (#1933) ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    alive = {**triage, "work": {"acer-swift/dev1": 0}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, alive, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and [c[0] for c in r.mutations()] == ["gh", "herdr", "ssh", "ssh", "gh"] and r.herdrwrites() == [EXIT]
          and r.units() == IDLE and r.ghwrites() == [post(20, "agent:pool-ready"), freed_on()],
          f"a closed triage claim with an empty work dir and a live pane: the label, the reap, the idle-restart, then "
          f"Freed: (#1933) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    for what, w in [("triage, full work dir", triage), ("implement, empty work dir", empty),
                    ("triage, empty work dir, live pane", alive)]:
        for mark, marks in [("Freed", [comment(8, "Freed: acer-swift-dev1")]),
                            ("Stuck twice", [comment(8, "Stuck: acer-swift-dev1\nUnit: x"),
                                             comment(9, "Stuck: acer-swift-dev1\nUnit: x")])]:
            r = run(tmp, {**w, "comments": {"o/r#20": [*w["comments"]["o/r#20"], *marks]}}, slots=[slot("dev1")],
                    args=APPLY)
            check(r.rc == 0 and not r.units() and not [x for x in r.ghwrites() if x[1] == "repos/o/r/issues/20/comments"],
                  f"{what}, already marked {mark}: no unit, no comment on #20 ({r.rc}, {r.mutations()}, "
                  f"{r.err[-300:]})")
    r = run(tmp, empty, slots=[slot("dev1")])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["unit", "emptied", "comment"] and not r.mutations(),
          f"the dry run of an empty work dir prints the idle-restart alone and starts nothing ({r.plan}, {r.mutations()})")
    for n, fail in [(1, {"fail": {"ssh": ["start container-idle-restart-"]}}),
                    (2, {"emptied": "ConditionResult=no\nResult=success"})]:
        r = run(tmp, {**empty, **fail}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == IDLE[:n] and not r.claims() and r.ghwrites() == [
                  ("POST", "repos/o/r/issues/20/comments", "body=Stuck: acer-swift-dev1\nUnit: container-idle-restart-dev1.service")],
              f"a refused idle-restart in the short chain ({fail}) posts Stuck: once, no Freed:, and the slot takes no job "
              f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    stuck = ("POST", "repos/o/r/issues/20/comments", "body=Stuck: acer-swift-dev1\nUnit: container-idle-restart-dev1.service")
    once = {**empty, "comments": {"o/r#20": [*done, comment(8, stuck[2][5:])]}}
    r = run(tmp, once, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == IDLE and r.ghwrites() == [freed_on()] and not r.claims(),
          f"the tick after a refused short chain, still reading 0: the idle-restart again, Freed:, and #30 waits for the "
          f"next tick, so no job starts in the unwiped home (#2008) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**once, "emptied": "ConditionResult=yes\nResult=failed"}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == IDLE and r.ghwrites() == [stuck] and not r.claims(),
          f"a failed idle-restart refuses the retry too: a second Stuck:, no Freed:, no job (#2008) "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    skipped = "ConditionResult=no\nResult=exec-condition\nConditionTimestampMonotonic=10\nInactiveExitTimestampMonotonic=11"
    stale = "ConditionResult=no\nResult=exec-condition\nConditionTimestampMonotonic=12\nInactiveExitTimestampMonotonic=11"
    lingering = ("POST", "repos/o/r/issues/20/comments", "body=Lingering: acer-swift-dev1")
    for what, w in [("an empty work dir", empty), ("an empty work dir, stuck once", once),
                    ("an empty work dir and the heavy-work lock open", {**once, "locked": {"acer-swift/dev1": 1}})]:
        r = run(tmp, {**w, "emptied": skipped}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == IDLE and r.ghwrites() == [lingering] and not r.claims()
              and "freed on a later tick" in r.err,
              f"{what}, the idle-restart skipped by its ExecCondition (a session or unit left in the guest, ~/work "
              f"empty): Lingering: once, no Stuck:, no Freed:, no job, retried next tick (#2176, #2595) ({r.rc}, "
              f"{r.mutations()}, {r.err[-300:]})")
    lingered = {**empty, "comments": {"o/r#20": [*done, comment(8, lingering[2][5:])]}}
    ok = "ConditionResult=yes\nResult=success"
    for what, w in [("a Done:", lingered), ("a Timeout:", {**empty, "comments": {"o/r#20": [
            claim(5, "dev1", "implement", at=ago(120)), comment(6, "Timeout: acer-swift-dev1", at=ago(30)),
            comment(8, lingering[2][5:], at=ago(25))]}})]:
        r = run(tmp, {**w, "emptied": skipped, "ended": ok}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == [*IDLE, END, *IDLE] and freed_on() in r.ghwrites()
              and lingering not in r.ghwrites() and stuck not in r.ghwrites() and not r.claims(),
              f"the pass after Lingering: on {what} with ~/work empty and the guest session still left: its sessions "
              f"ended, the idle-restart again, then Freed: (#2595) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**lingered, "emptied": skipped, "ended": skipped}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == [*IDLE, END, *IDLE] and r.ghwrites() == [stuck] and not r.claims(),
          f"sessions ended but the idle-restart still skipped: Stuck:, no Freed: (#2595) ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    r = run(tmp, {**lingered, "emptied": skipped, "fail": {"ssh": ["stop user.slice"]}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 0 and r.units() == [*IDLE, END] and r.ghwrites() == [
              ("POST", "repos/o/r/issues/20/comments", "body=Stuck: acer-swift-dev1\nUnit: user.slice@dev1")],
          f"a refused stop of the guest's user.slice: Stuck: naming it, no restart, no Freed: (#2595) ({r.rc}, "
          f"{r.mutations()}, {r.err[-300:]})")
    for what, w, e in [("a full work dir", {**lingered, "work": {"acer-swift/dev1": 3}},
                        "ConditionResult=no\nResult=success"),
                       ("a stale skip", lingered, stale)]:
        r = run(tmp, {**w, "emptied": e, "ended": ok}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and END not in r.units() and freed_on() not in r.ghwrites(),
              f"{what} after Lingering: no session is ended, no Freed: (#2595) ({r.rc}, {r.mutations()}, "
              f"{r.err[-300:]})")
    late = {**empty, "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(200)),
                                             comment(6, "Done: acer-swift-dev1\nNext: review", at=ago(91))]}}
    for what, w, e in [("a stale exec-condition pair, the last start older than the last condition check (a later skip "
                        "by the ~/work condition)", empty, stale),
                       ("a fresh skip 91 min after the claim's last comment, past the bound", late, skipped)]:
        r = run(tmp, {**w, "emptied": e}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == IDLE and r.ghwrites() == [stuck] and not r.claims(),
              f"{what}: Stuck:, not a wait (#2176) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    for what, w in [("closed", once), ("timed out", {**empty, "comments": {"o/r#20": [
            claim(5, "dev1", "implement", at=ago(120)), comment(6, "Timeout: acer-swift-dev1", at=ago(30)),
            comment(8, stuck[2][5:], at=ago(25))]}})]:
        r = run(tmp, {**w, "locked": {"acer-swift/dev1": 1}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == IDLE and freed_on() in r.ghwrites() and stuck not in r.ghwrites()
              and not r.claims(),
              f"a {what} claim stuck once, 0 panes, an empty work dir and the heavy-work lock open (acer dev1, 27 Dec): "
              f"the idle-restart alone, no snapshot or reset, then Freed: (#2176) ({r.rc}, {r.mutations()}, "
              f"{r.err[-300:]})")
    r = run(tmp, {**once, "work": {"acer-swift/dev1": 3}, "locked": {"acer-swift/dev1": 1}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 0 and not r.units() and not r.ghwrites(),
          f"a full work dir with the heavy-work lock open and no pane is never reset (#2073) ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    twice = {**empty, "comments": {"o/r#20": [*done, comment(8, stuck[2][5:]), comment(9, stuck[2][5:])]}}
    for tick in ("next", "one after"):
        r = run(tmp, twice, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.units() and not r.ghwrites() and not r.claims(),
              f"{tick} tick after two refusals, reading 0: no unit, no comment, and the slot stays held until a Freed: "
              f"(#2008) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**once, "work": {"acer-swift/dev1": 3}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [freed_on()] and not r.claims(),
          f"a stale 0 whose short chain was refused, read as 3 on the next tick: the full chain with its snapshot, then "
          f"Freed:, no hand reset (#2008) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "work": {"acer-swift/dev1": 1}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [freed_on()] and not r.claims(),
          f"a closed claim reading 1, one task dir as a finished job leaves it: the full chain, snapshot first, not the "
          f"short one (#2008) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    for unit, n, fail in [("worker-snapshot-dev1@", 1, {"fail": {"ssh": ["worker-snapshot-dev1@"]}}),
                          ("worker-reset@", 2, {"fail": {"ssh": ["worker-reset@"]}}),
                          ("worker-reset-keep@", 3, {"fail": {"ssh": ["worker-reset-keep@"]}}),
                          ("container-idle-restart-", 4, {"fail": {"ssh": ["start container-idle-restart-"]}}),
                          ("reset that kept the work dir (exit 3, #1875): ConditionResult", 5,
                           {"emptied": "ConditionResult=no\nResult=success"}),
                          ("idle-restart skipped by a leftover process (#1933): Result", 5,
                           {"emptied": "ConditionResult=yes\nResult=exec-condition"})]:
        r = run(tmp, {**world, "work": {"acer-swift/dev1": 3, "acer-swift/dev2": 0}, **fail},
                slots=[slot("dev1"), slot("dev2")], args=APPLY)
        check(r.rc == 0 and r.units() == FREE[:n] and r.claims() == [("acer-swift-dev2", "o/r#21", "review")]
              and FREE[n - 1][-1] in r.err and [w for w in r.ghwrites() if "/20/" in w[1]] == [
                  ("POST", "repos/o/r/issues/20/comments", f"body=Stuck: acer-swift-dev1\nUnit: {FREE[n - 1][-1]}")],
              f"a refused {unit} stops the chain, posts Stuck: once, no Freed:, the slot stays held, the tick still "
              f"serves dev2 and exits 0 (#1879) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "fail": {"ssh": ["worker-reset@"], "gh": ["issues/20/comments -f"]}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 1 and r.units() == FREE[:2], f"a refused unit whose Stuck: comment fails exits 1 ({r.rc}, {r.err[-300:]})")
    for what, slots, repo, extra in [
            ("a hostile slot", [slot("dev1;x")], "o/r", {"comments": {"o/r#20": [
                claim(5, "dev1;x", "implement"), comment(6, "Done: acer-swift-dev1;x\nNext: review")]},
                "work": {"acer-swift/dev1;x": 3}}),
            ("a hostile host", [slot("dev1", host="a;b")], "o/r", {"herdr": {"a;b": herdr()}, "comments": {"o/r#20": [
                comment(5, "Slot: a;b-dev1\nJob: implement"), comment(6, "Done: a;b-dev1\nNext: review")]},
                "work": {"a;b/dev1": 3}}),
            ("a hostile task id", [slot("dev1")], "o/-r", {})]:
        w = {**world, **extra}
        if repo != "o/r":
            w = {**w, "issues": {repo: w["issues"]["o/r"]}, "pulls": {}, "comments": {f"{repo}#20": done}}
        r = run(tmp, w, slots=slots, args=("--repo", repo, "--apply"))
        check(not r.units() and "Freed" not in str(r.ghwrites()) and "not freed" in r.err,
              f"{what} starts no unit and is logged ({r.units()}, {r.ghwrites()}, {r.err[-300:]})")
    busy = {**world, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    merged = {**world, "issues": {"o/r": [issue(20, 1, state="closed"), issue(30, 2, "agent:pool-ready")]},
              "pulls": {"o/r": [{**pull(21, 2, body="Closes #20"), "state": "closed"}]},
              "comments": {"o/r#20": [*done, comment(8, "Freed: acer-swift-dev1")]}}
    ticks = [run(tmp, busy, slots=[slot("dev1")], args=APPLY), run(tmp, merged, slots=[slot("dev1")], args=APPLY)]
    freed = [w for r in ticks for w in r.ghwrites() if "Freed" in w[-1]]
    check(ticks[0].rc == 0 and ticks[0].herdrwrites() == [EXIT] and [u for r in ticks for u in r.units()] == FREE
          and freed == [("POST", "repos/o/r/issues/20/comments", "body=Freed: acer-swift-dev1")],
          f"a closed claim is reaped and, once its pane has exited, freed in the same tick, so its issue closing by the "
          f"PR's merge before the next tick orphans no slot (#1890) ({[(r.rc, r.mutations()) for r in ticks]}, "
          f"{ticks[0].err[-300:]})")
    keys = ["--machine", "acer-swift", "pane", "send-keys", "w1:p1"]
    r = run(tmp, {**busy, "dialog": ["w1:p1"]}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT, [*keys, "enter"]] and r.units() == FREE
          and r.ghwrites()[-1:] == [("POST", "repos/o/r/issues/20/comments", "body=Freed: acer-swift-dev1")]
          and "answered 1" in r.err,
          f"a closed claim whose pane shows the 'Background work is running' dialog after /exit gets option 1 (enter) "
          f"once, then the free chain and Freed: in the same tick (#2523) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**busy, "dialog": ["w1:p1"], "stays": True}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT, [*keys, "enter"]] and not r.units() and "after /exit" in r.err,
          f"a dialog pane that still runs its session after the answer is answered once, not every second, starts no "
          f"unit and is freed later (#2523) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**busy, "stays": True}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and not r.units() and "after /exit" in r.err,
          f"a pane still in its session after /exit starts no unit, is logged and freed on a later pass, and the tick "
          f"exits 0 (#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    review = [claim(5, "dev1", "review"), comment(6, "Grade: 9/10 (head " + HEAD + ")\nEvidence: x\n\n-- acer-swift-dev1"),
              comment(7, "Done: acer-swift-dev1\nNext: none")]
    left = {"issues": {"o/r": [issue(30, 2, "agent:pool-ready")]},
            "pulls": {"o/r": [{**pull(21, 2, ref="pool/r-20", body="Closes #20"), "state": "closed"}]},
            "comments": {"o/r#21": review}, "work": {"acer-swift/dev1": 1}}
    r = run(tmp, left, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [freed_on(21)] and not r.claims()
          and "its last claim on o/r#21: task r-20 freed" in r.err,
          f"a leftover work dir, no pane, no open claim, the slot's last claim a review on a merged PR (msi dev1, "
          f"27 Dec): snapshot of the linked task r-20, reset, keep, idle-restart, then Freed: on the PR, no job this "
          f"tick (#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    two = {**left, "pulls": {"o/r": [{**pull(21, 2, ref="assistant/x", body="Closes #20\nCloses #22"), "state": "closed"}]},
           "comments": {"o/r#21": [comment(5, "Slot: acer-swift-dev1\nJob: review\nTask: r-22"), *review[1:]]}}
    snap22 = [start("worker-snapshot-dev1@r-22.service"), *FREE[1:]]
    for what, w, want in [("the claim's Task: r-22", two, snap22),
                          ("one work entry r-20 the claim does not name", {**two, "named": {"acer-swift/dev1": ["r-20"]}},
                           FREE)]:
        r = run(tmp, w, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.units() == want and r.ghwrites() == [freed_on(21)],
              f"a leftover work dir whose last claim is a review on a merged PR closing #20 and #22, {what}: the free "
              f"snapshots {want[0][-1]}, never the first closing issue (#2395) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    closed = {"issues": {"o/r": [issue(20, 1, state="closed"), issue(30, 2, "agent:pool-ready")]},
              "comments": {"o/r#20": done}, "work": {"acer-swift/dev1": 2}}
    r = run(tmp, closed, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [freed_on()] and not r.claims(),
          f"a leftover work dir whose slot's last claim is on a closed issue: the full chain for its task r-20, then "
          f"Freed: (#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, closed, slots=[slot("dev1")])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["unit", "unit", "unit", "unit", "emptied", "comment"]
          and not r.mutations(), f"the dry run of a leftover work dir prints the chain and starts nothing ({r.plan}, "
                                 f"{r.mutations()})")
    mark = comment(8, "Unmatched: acer-swift-dev1\nPane: o/r#7")
    gone = {"issues": {"o/r": [issue(20, 1), issue(7, 1)]},
            "comments": {"o/r#20": [*done, comment(7, "Freed: acer-swift-dev1"), mark]}, "work": {"acer-swift/dev1": 1}}
    r = run(tmp, gone, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == [start("worker-snapshot-dev1@r-7.service"), *FREE[1:]]
          and r.ghwrites() == [freed_on()] and not r.claims(),
          f"a work dir left by a session on another open item after the slot's open claim was freed, its pane reaped "
          f"and gone (acer dev1, #2285 and #2297, 27 Dec): the chain for the Unmatched: pane's task r-7, then Freed: "
          f"(#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    alone = {**gone, "comments": {"o/r#20": [*done, comment(7, "Freed: acer-swift-dev1")]},
             "named": {"acer-swift/dev1": ["nixos-config-2302"]}}
    r = run(tmp, alone, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == [start("worker-snapshot-dev1@nixos-config-2302.service"), *FREE[1:]]
          and r.ghwrites() == [freed_on()] and not r.claims(),
          f"a work dir left after the slot's claim was freed, with no pane and no Unmatched:, holding one entry that "
          f"worker_work_entry_info names (acer dev1 and dev2, 28 Dec): the chain for that entry's task, then Freed: "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    for what, named in [("two entries", {"acer-swift/dev1": ["r-7", "r-8"]}), ("a name with no task number",
                                                                              {"acer-swift/dev1": ["scratch"]}),
                        ("no named entry", {})]:
        r = run(tmp, {**alone, "named": named, "work": {"acer-swift/dev1": len(named.get("acer-swift/dev1", [1]))}},
                slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.units() and not r.ghwrites() and "not freed" in r.err,
              f"a work dir after a freed claim with no Unmatched: and {what}: no unit, no comment ({r.rc}, "
              f"{r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**alone, "named": "down"}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.units() and "no work entry is named" in r.err,
          f"a failing worker_work_entry_info query names nothing and fails no tick ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    for what, comments in [
            ("no Unmatched: pane after its Freed:", [*done, comment(7, "Freed: acer-swift-dev1")]),
            ("an Unmatched: pane only before its Freed:", [*done, comment(7, "Unmatched: acer-swift-dev1\nPane: o/r#7"),
                                                           comment(8, "Freed: acer-swift-dev1")]),
            ("two Stuck: after its Freed:", [*done, comment(7, "Freed: acer-swift-dev1"), mark,
                                             comment(9, "Stuck: acer-swift-dev1\nUnit: x"),
                                             comment(10, "Stuck: acer-swift-dev1\nUnit: x")])]:
        r = run(tmp, {**gone, "comments": {"o/r#20": comments}}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.units() and not r.ghwrites() and "not freed" in r.err,
              f"a work dir after a freed open claim with {what}: no unit, no comment (#2298) ({r.rc}, {r.mutations()}, "
              f"{r.err[-300:]})")
    for what, override in [("the heavy-work lock open", {"locked": {"acer-swift/dev1": 1}}),
                           ("a pane running", {"herdr": {"acer-swift": herdr(dev1="w1:p1")}})]:
        r = run(tmp, {**gone, **override}, slots=[slot("dev1")], args=APPLY)
        check(not [u for u in r.units() if "worker-snapshot-" in u[-1] or "worker-reset" in u[-1]],
              f"a work dir after a freed open claim with {what}: no snapshot or reset (#2298) ({r.rc}, {r.mutations()}, "
              f"{r.err[-300:]})")
    older = {"issues": {"o/r": [issue(10, 1, state="closed"), issue(20, 1, state="closed"), issue(30, 2, "agent:pool-ready")]},
             "comments": {"o/r#10": [claim(1, "dev1", "implement"), comment(2, "Done: acer-swift-dev1\nNext: none"),
                                     comment(3, "Freed: acer-swift-dev1")], "o/r#20": done},
             "work": {"acer-swift/dev1": 1}}
    r = run(tmp, older, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.units() == FREE and r.ghwrites() == [freed_on()] and "/10/" not in str(r.ghwrites()),
          f"a leftover work dir whose slot has an older freed claim on a closed item updated later than its latest: the "
          f"newest claim (#20) names the task r-20, freed (#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    two = {**closed, "issues": {**closed["issues"], "o/s": [issue(40, 2)]},
           "comments": {**closed["comments"], "o/s#40": [claim(9, "dev1", "implement")]},
           "fail": {"gh": ["repos/o/s/issues?state=open"]}}
    r = run(tmp, two, slots=[slot("dev1")], args=("--repo", "o/r", "--repo", "o/s", "--apply"))
    check(not [u for u in r.units() if "worker-snapshot-" in u[-1] or "worker-reset" in u[-1]]
          and "Freed" not in str(r.ghwrites()) and "Stuck" not in str(r.ghwrites()),
          f"a leftover work dir in a tick where one repository's read failed (its open claim unseen): no snapshot, "
          f"reset, Freed: or Stuck: (#2298) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    for what, override in [
            ("its last claim already freed", {"comments": {"o/r#20": [*done, comment(8, "Freed: acer-swift-dev1")]}}),
            ("its last claim stuck twice", {"comments": {"o/r#20": [*done, comment(8, "Stuck: acer-swift-dev1\nUnit: x"),
                                                                   comment(9, "Stuck: acer-swift-dev1\nUnit: x")]}}),
            ("no closed claim of the slot", {"comments": {}}),
            ("the heavy-work lock open", {"locked": {"acer-swift/dev1": 1}}),
            ("a pane running", {"herdr": {"acer-swift": herdr(dev1="w1:p1")}}),
            ("an open claim on the slot", {"issues": {"o/r": [issue(20, 1, state="closed"), issue(30, 2)]},
                                           "comments": {"o/r#20": done, "o/r#30": [claim(9, "dev1", "triage")]}}),
            ("an empty work dir", {"work": {"acer-swift/dev1": 0}})]:
        r = run(tmp, {**closed, **override}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not [u for u in r.units() if "worker-snapshot-" in u[-1] or "worker-reset" in u[-1]]
              and "Freed: acer-swift-dev1" not in str([w for w in r.ghwrites() if "/20/" in w[1]]),
              f"a leftover work dir with {what}: no snapshot or reset, no Freed: on #20 ({r.rc}, {r.mutations()}, "
              f"{r.err[-300:]})")
    review = [claim(5, "dev1", "review"), comment(6, "Done: none\n\n-- acer-swift-dev1")]
    live = {"issues": {"o/r": [issue(30, 2, "agent:pool-ready")]},
            "pulls": {"o/r": [{**pull(21, 2, ref="assistant/x", body="Stacked\n\nCloses #20"), "state": "closed"}]},
            "comments": {"o/r#21": review}, "work": {"acer-swift/dev1": 1}, "named": {"acer-swift/dev1": ["r-20"]},
            "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, live, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and r.units() == FREE and r.ghwrites() == [freed_on(21)]
          and not r.claims() and "reaped, task r-20 freed" in r.err,
          f"a review claim whose PR merged before its Done:, its pane still in the session of o/r#20 and one work "
          f"entry r-20 (acer dev2, #2313, 28 Dec): /exit, then snapshot, reset, keep, idle-restart and Freed: on the "
          f"PR ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**live, "dialog": ["w1:p1"]}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT, ["--machine", "acer-swift", "pane", "send-keys", "w1:p1", "enter"]]
          and r.units() == FREE and r.ghwrites() == [freed_on(21)],
          f"the same with the 'Background work is running' dialog: its Done: none closes the claim, so option 1, then "
          f"the free chain (#2523) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**live, "dialog": ["w1:p1"], "comments": {"o/r#21": review[:1]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites()[:2] == [EXIT, ["--machine", "acer-swift", "pane", "send-keys", "w1:p1", "down",
                                                       "enter"]] and r.units() == FREE,
          f"the same with no closing line on the merged PR's claim: option 2 (move to background and exit), then the "
          f"free chain (#2523) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    stale = {**live, "issues": {"o/r": [issue(7, 1, "agent:pool-running")]},
             "comments": {"o/r#21": review, "o/r#7": [claim(2, "dev1", "implement"),
                                                      comment(3, "Timeout: acer-swift-dev1"),
                                                      comment(4, "Freed: acer-swift-dev1")]}}
    r = run(tmp, stale, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and r.units() == FREE and r.ghwrites()[-1:] == [freed_on(21)]
          and "/7/comments" not in str(r.ghwrites()) and "reaped, task r-20 freed" in r.err,
          f"the same with an older timed-out and freed claim of the slot on an open issue (#2139): the closed PR's newer "
          f"claim is the slot's last, so it is reaped and freed on the PR, nothing on #7 ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    expired = {**stale, "comments": {**stale["comments"], "o/r#7": [claim(2, "dev1", "implement", at=ago(200)),
                                                                     comment(3, "Timeout: acer-swift-dev1", at=ago(100)),
                                                                     comment(4, "Freed: acer-swift-dev1", at=ago(95))]}}
    r = run(tmp, expired, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites().count(EXIT) <= 1,
          f"the same with the open issue's stale claim past its timeout: one /exit of the pane in the tick, not one from "
          f"the timeout and one from the closed claim ({r.rc}, {r.herdrwrites()}, {r.err[-300:]})")
    for what, override in [
            ("a work entry of another task", {"named": {"acer-swift/dev1": ["r-7"]}}),
            ("a pane and entry of a task the closed PR does not name", {"named": {"acer-swift/dev1": ["r-25"]},
                                                                         "herdr": {"acer-swift": {**herdr(), "procs": {
                **herdr()["procs"], "w1:p1": proc("dev1", tail=("o/r", "25"))}}}}),
            ("no named work entry", {"named": {}}),
            ("a pane of another repository", {"herdr": {"acer-swift": {**herdr(), "procs": {
                **herdr()["procs"], "w1:p1": proc("dev1", tail=("o/s", "20"))}}}}),
            ("two panes in its session", {"herdr": {"acer-swift": {**herdr(dev1="w1:p1"), "procs": {
                **herdr()["procs"], "w1:p1": proc("dev1"), "w3:p1": proc("dev1")}}}}),
            ("a Freed: after its claim", {"comments": {"o/r#21": [*review, comment(7, "Freed: acer-swift-dev1")]}})]:
        r = run(tmp, {**live, **override}, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and not r.herdrwrites() and not r.units() and not r.ghwrites()
              and "acer-swift-dev1: 1 entries in its work dir" in r.err,
              f"a closed claim's pane still in its session with {what}: no /exit, unit or comment, and one line names "
              f"the slot ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    on25 = {"acer-swift": {**herdr(), "procs": {**herdr()["procs"], "w1:p1": proc("dev1", tail=("o/r", "25"))}}}
    refs = {"issues": {"o/r": [issue(20, 1, state="closed", body="Refs #25"), issue(30, 2, "agent:pool-ready")]},
            "comments": {"o/r#20": [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: none")]},
            "work": {"acer-swift/dev1": 1}, "named": {"acer-swift/dev1": ["r-25"]}, "herdr": on25}
    r = run(tmp, refs, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.herdrwrites() and not r.units() and not r.ghwrites()
          and "acer-swift-dev1: 1 entries in its work dir" in r.err and "on the closed o/r#20, not reaped" in r.err,
          f"a closed issue #20 whose body says Refs #25, its slot's pane on o/r#25 and one entry r-25: a Refs of an issue "
          f"is related work, not its task, so no /exit, unit or comment, and the slot is named (#2387) ({r.rc}, "
          f"{r.mutations()}, {r.err[-300:]})")
    closes = {**live, "pulls": {"o/r": [{**pull(21, 2, ref="assistant/x", body="Closes #25"), "state": "closed"}]},
              "named": {"acer-swift/dev1": ["r-25"]}, "herdr": on25}
    r = run(tmp, closes, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and r.units()[:1] == [start("worker-snapshot-dev1@r-25.service")]
          and r.units()[1:] == FREE[1:] and r.ghwrites() == [freed_on(21)] and "reaped, task r-25 freed" in r.err,
          f"the same as a closed PR whose body says Closes #25: reaped and r-25 freed (#2387) ({r.rc}, {r.mutations()}, "
          f"{r.err[-300:]})")
    r = run(tmp, {**live, "comments": {}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.mutations() and "acer-swift-dev1: 1 entries in its work dir, 1 panes in its session, "
                                               "no open claim" in r.err,
          f"a stuck slot whose pane runs with no claim anywhere is named on its own line, not skipped silently "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")


def ago(minutes):
    return datetime.fromtimestamp(NOW_TS - minutes * 60, timezone.utc).isoformat().replace("+00:00", "Z")


def check_timeout(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
             "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(91))]},
             "work": {"acer-swift/dev1": 3}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    timeout = ("POST", "repos/o/r/issues/20/comments", "body=Timeout: acer-swift-dev1")
    freed = ("POST", "repos/o/r/issues/20/comments", "body=Freed: acer-swift-dev1")
    swap = [post(20, "agent:pool-ready"), delete(20, "agent:pool-running")]
    r = run(tmp, world, slots=[slot("dev1")], args=APPLY)
    order = [c[0] for c in r.mutations()]
    check(r.rc == 0 and r.ghwrites() == [timeout, freed, *swap] and r.herdrwrites() == [EXIT] and r.units() == FREE
          and order == ["gh", "herdr", *["ssh"] * 5, "gh", "gh", "gh"] and not r.claims(),
          f"an implement claim 91 min old with a live pane and no Done: Timeout:, reap, snapshot first, free, then "
          f"running back to ready, and no new claim this tick ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "dialog": ["w1:p1"]}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT, ["--machine", "acer-swift", "pane", "send-keys", "w1:p1", "down",
                                                   "enter"]] and r.units() == FREE and freed in r.ghwrites(),
          f"the same claim with the 'Background work is running' dialog after /exit and no Done: gets option 2 (move to "
          f"background and exit), then the free chain (#2523) ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(89))]}}, slots=[slot("dev1")],
            args=APPLY)
    check(r.rc == 0 and r.plan == [] and not r.mutations(), f"the same claim at 89 min plans nothing ({r.plan}, {r.err[-200:]})")
    pr = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
          "comments": {"o/r#21": [*reviewed(comment(1, f"Grade: 6/10 (head {HEAD[:7]})")),
                                  claim(20, "dev1", "fix", at=ago(91))]},
          "work": {"acer-swift/dev1": 3}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    r = run(tmp, pr, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/21/comments", "body=Timeout: acer-swift-dev1"),
                                         ("POST", "repos/o/r/issues/21/comments", "body=Freed: acer-swift-dev1")]
          and r.herdrwrites() == [EXIT] and r.units() == FREE,
          f"a fix claim 91 min old: Timeout: and the reap and free of task r-20, no label ({r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**pr, "comments": {"o/r#21": [claim(20, "dev1", "review", at=ago(200))]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.mutations(), f"a review claim with a live pane has no time limit ({r.mutations()}, "
                                           f"{r.err[-200:]})")
    for job, n in [("review", 21), ("triage", 20)]:
        left = {**pr, "herdr": {"acer-swift": herdr()}, "comments": {f"o/r#{n}": [claim(20, "dev1", job, at=ago(91))]}}
        r = run(tmp, left, slots=[slot("dev1")], args=APPLY)
        check(r.rc == 0 and r.ghwrites() == [("POST", f"repos/o/r/issues/{n}/comments", "body=Timeout: acer-swift-dev1"),
                                             ("POST", f"repos/o/r/issues/{n}/comments", "body=Freed: acer-swift-dev1")]
              and not r.herdrwrites() and r.units() == FREE and "no job until" not in r.err,
              f"a {job} claim 91 min old whose pane is gone, its work dir full (#2176): Timeout:, then the snapshot "
              f"of task r-20 and the free, no reap ({r.mutations()}, {r.err[-300:]})")
        r = run(tmp, {**left, "comments": {f"o/r#{n}": [claim(20, "dev1", job, at=ago(89))]}}, slots=[slot("dev1")],
                args=APPLY)
        check(r.rc == 0 and not r.mutations(), f"the same {job} claim at 89 min waits ({r.mutations()}, {r.err[-200:]})")
    dead = [claim(1, "dev1", "implement", at=ago(400)), comment(2, "Timeout: acer-swift-dev1", at=ago(309)),
            claim(3, "dev1", "implement", at=ago(300)), comment(4, "Timeout: acer-swift-dev1", at=ago(209)),
            claim(5, "dev1", "implement", at=ago(91))]
    r = run(tmp, {**world, "comments": {"o/r#20": dead}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites()[:2] == [post(20, HOLD), ("POST", "repos/o/r/issues/20/comments",
                                                              "body=Held: 3 claims ended with no result\n"
                                                              "Slots: acer-swift-dev1, acer-swift-dev1, acer-swift-dev1"
                                                              + "\n- acer-swift-dev1 implement: no closing comment" * 3)]
          and timeout in r.ghwrites() and r.herdrwrites() == [EXIT] and not r.claims(),
          f"a third timed-out claim plans the hold with its Timeout:, reap and free ({r.ghwrites()}, {r.err[-300:]})")
    again = {**world, "issues": {"o/r": [issue(20, 1, "agent:pool-ready")]}, "herdr": {"acer-swift": herdr()},
             "work": {"acer-swift/dev1": 0},
             "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(95)), comment(6, "Timeout: acer-swift-dev1"),
                                     comment(7, "Freed: acer-swift-dev1")]}}
    r = run(tmp, again, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", "o/r#20", "implement")] and "Timeout" not in str(r.ghwrites()),
          f"the tick after a timeout writes no second Timeout: and claims the ready issue again ({r.ghwrites()}, {r.err[-300:]})")
    orphan = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]},
              "comments": {"o/r#20": [claim(5, "dev1", "implement")]}, "work": {"acer-swift/dev1": 0}}
    r = run(tmp, orphan, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == swap and "left alone" not in r.err,
          f"a running issue with no open linked PR and no busy slot goes back to ready ({r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, {**orphan, "comments": {"o/r#20": [claim(5, "pi9", "implement")]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.mutations(),
          f"a running issue claimed by a slot outside the slots file is not swapped ({r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**orphan, "work": {"acer-swift/dev1": 3}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and not r.mutations(),
          f"a running issue whose claim slot still holds work and is under the limit stays running, so its slot is "
          f"freed by the timeout ({r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {**world, "fail": {"herdr": ["pane list"]}}, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 1 and not r.mutations(), f"an expired claim on a host whose panes cannot be read is left for a later "
                                           f"tick ({r.mutations()}, {r.err[-300:]})")
    two = {**world, "herdr": {"acer-swift": herdr()}, "work": {"acer-swift/dev1": 3, "acer-swift/dev2": 0}}
    r = run(tmp, two, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 0 and timeout in r.ghwrites() and r.units() == FREE and not r.claims(),
          f"an expired claim with no pane and an idle second slot: freed, and claimed no sooner than the next tick "
          f"({r.ghwrites()}, {r.err[-300:]})")
    closing = {**two, "machines": {"acer-swift/dev1": "closing", "acer-swift/dev2": "running"}}
    r = run(tmp, closing, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 0 and r.ghwrites() == [timeout] and not r.units(),
          f"an expired claim whose slot cannot be freed (machine closing, work left) stays running until it is "
          f"({r.ghwrites()}, {r.err[-300:]})")
    closing["comments"] = {"o/r#20": [*world["comments"]["o/r#20"], comment(6, "Timeout: acer-swift-dev1")]}
    r = run(tmp, closing, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    check(r.rc == 0 and not r.mutations(), f"the next tick, the machine still closing: no write and no claim on dev2 "
                                           f"({r.mutations()}, {r.err[-300:]})")
    held = {**world, "issues": {"o/r": [issue(20, 1, "agent:pool-running", HOLD)]}}
    r = run(tmp, held, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and timeout in r.ghwrites() and post(20, "agent:pool-ready") not in r.ghwrites()
          and delete(20, "agent:pool-running") in r.ghwrites(),
          f"an expired claim on a held issue is reaped and freed but not labelled ready ({r.ghwrites()}, {r.err[-300:]})")


def check_fix_done(tmp):
    done = f"Done: PR #21 (head {HEAD})\n-- acer-swift dev1"
    exit2 = ["--machine", "acer-swift", "pane", "run", "w3:p1", "/exit"]
    freed = ("POST", "repos/o/r/issues/21/comments", "body=Freed: acer-swift-dev1")
    fix = [*reviewed(comment(1, f"Grade: 6/10 (head {OLD_HEAD[:7]})")), claim(20, "dev1", "fix", at=ago(50))]
    first = [claim(2, "dev1", "implement"), comment(3, f"Done: PR #21 (head {OLD_HEAD})")]
    world = {"issues": {"o/r": [issue(20, 1), issue(22, 1)]},
             "pulls": {"o/r": [pull(21, 2, body="Closes #20"), pull(23, 2, ref="pool/r-22", sha=OLD_HEAD)]},
             "comments": {"o/r#21": fix, "o/r#20": [*first, comment(30, done)],
                          "o/r#23": [*reviewed(comment(4, f"Grade: 6/10 (head {OLD_HEAD[:7]})")), claim(45, "dev2", "fix", at=ago(50))]},
             "work": {"acer-swift/dev1": 3, "acer-swift/dev2": 3, "acer-swift/pi1": 0},
             "herdr": {"acer-swift": herdr(dev1="w1:p1", dev2="w3:p1")}}
    world["herdr"]["acer-swift"]["procs"]["w3:p1"] = proc("dev2", tail=("o/r", "22"))
    slots = [slot("dev1"), slot("dev2"), slot("pi1")]
    r = run(tmp, world, slots=slots, args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and r.units() == FREE and r.ghwrites() == [freed],
          f"a fix claim on PR #21 and, after it, a Done: on linked issue #20 naming PR #21 and its head: dev1 alone is "
          f"reaped and freed with Freed: on the PR, and dev2's fix claim on PR #23 stays open (#1994) "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    none = {**world, "comments": {**world["comments"], "o/r#20": [*first, comment(30, "Done: none\nlanded in #19")]}}
    r = run(tmp, none, slots=slots, args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT] and r.units() == FREE and r.ghwrites() == [freed],
          f"a fix claim on PR #21 and, after it, Done: none on linked issue #20 (#2009): dev1 alone is reaped and freed "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    after = {**world, "herdr": {"acer-swift": {**herdr(), "procs": {**herdr()["procs"], "w3:p1": proc("dev2", tail=("o/r", "22"))}}},
             "comments": {**world["comments"], "o/r#21": [*fix, comment(31, "Freed: acer-swift-dev1")]}}
    for tick in ("next", "one after"):
        r = run(tmp, after, slots=slots, args=APPLY)
        check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/21/comments", "body=Slot: acer-swift-pi1\nJob: review\nTask: r-20")]
              and r.herdrwrites() == [["--machine", "acer-swift", "pane", "run", "w2:p1",
                                       launch("pi1", "o/r", 20, 21, agent="pi", review=True)]] and not r.units(),
              f"the {tick} tick neither reaps nor frees dev1 again and hands the new head to a slot that did not write "
              f"it as a review ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    review = {**after, "herdr": {"acer-swift": herdr(dev2="w3:p1", pi1="w2:p1")},
              "comments": {**after["comments"], "o/r#21": [*after["comments"]["o/r#21"], claim(32, "pi1", "review")]}}
    r = run(tmp, review, slots=slots, args=APPLY)
    check(r.rc == 0 and not r.mutations(), f"with the review claimed, the closed fix claim plans nothing more "
                                           f"({r.mutations()}, {r.err[-300:]})")
    for what, over in [
            ("posted before the claim", {"o/r#20": [*first, comment(15, done)]}),
            ("none posted before the claim", {"o/r#20": [*first, comment(15, "Done: none")]}),
            ("none by a stranger", {"o/r#20": [*first, comment(30, "Done: none", user="stranger")]}),
            ("naming another PR of the same head", {"o/r#20": [*first, comment(30, f"Done: PR #23 (head {HEAD})")]}),
            ("naming a head the PR has left", {"o/r#20": [*first, comment(30, f"Done: PR #21 (head {OLD_HEAD})")]}),
            ("in the slot form", {"o/r#20": [*first, comment(30, "Done: acer-swift-dev1\nNext: review")]}),
            ("by a stranger", {"o/r#20": [*first, comment(30, done, user="stranger")]}),
            ("on an issue the PR does not link", {"o/r#20": first, "o/r#22": [comment(30, done)]}),
            ("answering a review claim, not a fix claim",
             {"o/r#21": [claim(20, "dev1", "review")], "o/r#20": [comment(30, done)]})]:
        r = run(tmp, {**world, "comments": {**world["comments"], **over}}, slots=slots, args=APPLY)
        check(r.rc == 0 and not r.mutations(), f"a Done: {what} closes no claim: no reap, no unit, no comment "
                                               f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    both = {**world, "comments": {**world["comments"], "o/r#22": [comment(46, f"Done: PR #23 (head {OLD_HEAD})")]}}
    r = run(tmp, both, slots=slots, args=APPLY)
    check(r.rc == 0 and r.herdrwrites() == [EXIT, exit2]
          and [w for w in r.ghwrites() if "Freed" in w[-1]] == [freed, ("POST", "repos/o/r/issues/23/comments",
                                                                         "body=Freed: acer-swift-dev2")],
          f"two fix claims, each with its own Done: on its own issue: each slot is reaped and freed once on its own PR "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    old = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
           "comments": {"o/r#20": [comment(25, f"Done: PR #21 (head {OLD_HEAD})")],
                        "o/r#21": [*reviewed(comment(1, f"Grade: 6/10 (head {OLD_HEAD[:7]})")), claim(20, "dev1", "fix"),
                                   claim(40, "pi1", "review"), comment(41, "Done: acer-swift-pi1\nNext: none"),
                                   claim(50, "pi1", "review"), comment(51, "Done: acer-swift-pi1\nNext: none")]}}
    r = run(tmp, old, slots=[slot("pi2")], args=APPLY)
    check(r.rc == 0 and r.claims() == [("acer-swift-pi2", "o/r#21", "review")] and "Held" not in str(r.ghwrites()),
          f"an earlier fix claim closed on the issue for the head of its time is not fruitless once the head has moved "
          f"on: two gradeless reviews after it do not hold the PR ({r.claims()}, {r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, {**old, "comments": {**old["comments"], "o/r#20": [comment(60, f"Done: PR #21 (head {HEAD})")]}},
            slots=[slot("pi2")], args=APPLY)
    check(r.rc == 0 and not r.claims() and post(21, HOLD) in r.ghwrites(),
          f"the same Done: posted after a later claim on the PR does not close the earlier fix claim: three fruitless "
          f"claims hold the PR ({r.claims()}, {r.ghwrites()}, {r.err[-300:]})")


CLOCK = r"""
import os, runpy, subprocess, sys, time
read, write = float(sys.argv[1]), float(sys.argv[2])
def clock():
    with open(os.environ["FP_LOG"]) as f:
        lines = f.readlines()
    return read * bool(lines) + write * sum('"-X"' in line for line in lines)
time.monotonic = clock
sys.argv = sys.argv[3:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def check_deadline(tmp):
    clocked = lambda read, write: [sys.executable, "-c", CLOCK, str(read), str(write), EXE, "--slots",
                                   str(tmp / "slots.json"), "--wip-file", str(tmp / "factory.prom"), "--night", NIGHT,
                                   "--now", NOW, "--prometheus", PROM, *APPLY]
    argv = clocked(0, 1000)
    two = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}
    r = run(tmp, two, slots=[slot("dev1"), slot("dev2")], argv=clocked(200, 0))
    check(r.rc == 0 and len(r.ghwrites()) == 2 and len(r.herdrwrites()) == 2 and "deadline" not in r.err,
          f"reads that take past the deadline still leave the whole deadline to apply the groups ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, two, slots=[slot("dev1"), slot("dev2")], argv=clocked(200, 1000))
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/7/comments", "body=Slot: acer-swift-dev1\nJob: triage")]
          and len(r.herdrwrites()) == 1 and "deadline" in r.err,
          f"after slow reads, a group that runs past the deadline still leaves the remaining groups to the next tick "
          f"({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}, slots=[slot("dev1"), slot("dev2")], argv=argv)
    check(r.rc == 0 and r.ghwrites() == [("POST", "repos/o/r/issues/7/comments", "body=Slot: acer-swift-dev1\nJob: triage")]
          and len(r.herdrwrites()) == 1 and "deadline" in r.err,
          f"a group that runs past the deadline (a long free chain) leaves the remaining groups to the next tick, logged, "
          f"and the pass keeps its rc 0 ({r.rc}, {r.mutations()}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}, "fail": {"herdr": ["pane run"]}},
            slots=[slot("dev1"), slot("dev2")], argv=argv)
    check(r.rc == 1 and len(r.ghwrites()) == 1 and "deadline" in r.err,
          f"past the deadline after a failed write, the pass keeps the rc 1 it already had ({r.rc}, {r.err[-300:]})")
    st = tmp / "factory-pick.prom"
    st.unlink(missing_ok=True)
    read = lambda: {k: float(v) for k, v in (line.split() for line in st.read_text().splitlines())}
    late = {"issues": {"o/r": [issue(7, 1), issue(8, 2)]}}
    r = run(tmp, late, slots=[slot("dev1"), slot("dev2")], argv=[*argv, "--stamp", str(st)])
    one = read()
    check(r.rc == 0 and one["factory_pick_ticks_past_deadline_total"] == 1
          and one["factory_pick_ticks_past_deadline_in_a_row"] == 1 and one["factory_pick_tick_duration_seconds"] > 150
          and abs(one["factory_pick_last_success_timestamp_seconds"] - time.time()) < 120 and not list(tmp.glob("*.tmp")),
          f"a tick past the deadline that exits 0 stamps its seconds, one tick past the deadline, in all and in a row, and its success ({r.rc}, {one}, {r.err[-300:]})")
    st.write_text("".join(f"{k} {5 if 'success' in k else v}\n" for k, v in one.items()))
    r = run(tmp, {**late, "fail": {"herdr": ["pane run"]}}, slots=[slot("dev1"), slot("dev2")], argv=[*argv, "--stamp", str(st)])
    two = read()
    check(r.rc == 1 and two["factory_pick_ticks_past_deadline_total"] == 2
          and two["factory_pick_ticks_past_deadline_in_a_row"] == 2 and two["factory_pick_last_success_timestamp_seconds"] == 5,
          f"a second tick past the deadline, exiting 1, counts two, in all and in a row, carried from the last stamp, and leaves the time of the last success as it was ({r.rc}, {two}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": []}}, args=(*APPLY, "--stamp", str(st)))
    three = read()
    check(r.rc == 0 and three["factory_pick_ticks_past_deadline_total"] == 2
          and three["factory_pick_ticks_past_deadline_in_a_row"] == 0 and three["factory_pick_tick_duration_seconds"] < 150
          and three["factory_pick_last_success_timestamp_seconds"] > 5,
          f"a tick inside the deadline keeps the count, resets the count in a row to 0, stamps its own seconds and its success ({r.rc}, {three}, {r.err[-300:]})")
    st.write_text("garbage\n")
    r = run(tmp, {"issues": {"o/r": []}}, args=(*APPLY, "--stamp", str(st)))
    four = read()
    check(r.rc == 0 and four["factory_pick_ticks_past_deadline_total"] == 0 and four["factory_pick_ticks_past_deadline_in_a_row"] == 0,
          f"an unreadable stamp restarts both counts at 0, a counter reset to Prometheus ({r.rc}, {st.read_text()!r}, {r.err[-300:]})")
    st.unlink()


def check_waits(tmp, path):
    want = json.loads(pathlib.Path(path).read_text())
    done = [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: review")]
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "comments": {"o/r#20": done},
             "work": {"acer-swift/dev1": 3}, "herdr": {"acer-swift": herdr(dev1="w1:p1")}}
    plan = run(tmp, world, slots=[slot("dev1")]).plan
    waits = {}
    for p in plan:
        if p.get("do") == "unit":
            name = p["unit"].removesuffix(".service")
            key = next((k for k in want["units"] if name == k or k.endswith("@") and name.startswith(k)), None)
            waits[key] = p.get("wait", 0)
    short = {k: (waits.get(k), t) for k, t in want["units"].items() if t is None or waits.get(k, 0) < sum(t)}
    check(len(waits) == 4 and None not in waits and not short,
          f"the picker waits on each unit of the Free step at least its start and stop timeouts on acer, so a slow unit "
          f"that systemd still lets finish is never posted Stuck: ({waits}, short: {short})")
    deadline = int(re.search(r"^DEADLINE = ([0-9]+)$", pathlib.Path(EXE).read_text(), re.M).group(1))
    tick = deadline + sum(p.get("wait", 20) for p in plan) + 20
    check(want["tick"] >= tick, f"the unit's {want['tick']} s start timeout holds the {deadline} s deadline, a Free "
                                f"step started just before it with each step's wait, and a Stuck: comment ({tick} s)")


PROVE_CMD = ("bash -c 'd=$(mktemp -d) && trap \"rm -rf $d\" EXIT && git clone -q --depth 1 git@github.com:sammasak/nixos-config.git \"$d/src\" && "
             "python3 -I \"$d/src/scripts/prove-pr.py\" \"$0\" \"$1\"; rc=$?; [ $rc != 7 ] || "
             "gh api --silent -X POST \"repos/sammasak/$0/issues/$1/comments\" -f \"body=$(printf %b \"$2\")\"; exit $rc' "
             f"nixos-config 21 'Prove-retry: acer-swift (head {HEAD})\\nMain: {MAIN}'")


def check_prove(tmp):
    repo, prove = "sammasak/nixos-config", ("--repo", "sammasak/nixos-config", "--prove", "acer-swift", "--merge")

    def world(comments, grade=9, pulls=None, repo=repo, spaces=None, procs=None):
        h = herdr()
        h["spaces"].update(spaces or {})
        h["procs"].update(procs or {})
        return {"issues": {repo: [issue(20, 1, "agent:pool-running")]},
                "pulls": {repo: pulls or [pull(21, 2, ref=f"pool/{repo.split('/')[1]}-20")]},
                "comments": {f"{repo}#21": [*reviewed(comment(1, f"Grade: {grade}/10 (head {HEAD[:7]})")), *comments]},
                "herdr": {"acer-swift": h}}

    def proves(r):
        return [(p["do"], p["host"] if p["do"] == "launch" else p["body"], p.get("pane"), p.get("command"))
                for p in r.plan if p.get("job") == "prove"]

    want = [("launch", "acer-swift", None, PROVE_CMD), ("comment", f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}", None, None)]
    r = run(tmp, world([]), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and proves(r) == want and r.claims() == [("acer-swift-prove", f"{repo}#21", "prove")],
          f"a head graded 9/10 starts prove-pr.py in a new prove workspace on the --prove host, then posts Prove: with "
          f"the full head ({proves(r)}, {r.err[-300:]})")
    r = run(tmp, world([]), slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [
        ["--machine", "acer-swift", "workspace", "create", "--label", "prove", "--cwd", "/home/lukas", "--no-focus"],
        ["--machine", "acer-swift", "pane", "run", "w9:p1", PROVE_CMD]]
        and r.ghwrites() == [("POST", "repos/sammasak/nixos-config/issues/21/comments", f"body=Prove: acer-swift (head {HEAD})\nMain: {MAIN}")],
        f"--apply creates the prove workspace, runs the proof in its pane, then posts Prove: on the PR "
        f"({r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, world([], grade=10), slots=[slot("dev1")], args=prove, )
    check(proves(r) == want, f"10/10 on the head starts the proof too ({proves(r)})")
    idle = world([], spaces={"w4": "prove"}, procs={"w4:p1": SHELL})
    r = run(tmp, idle, slots=[slot("dev1")], args=prove)
    check([x[2] for x in proves(r)] == ["w4:p1", None], f"an idle prove pane is reused ({proves(r)})")
    busy = world([], spaces={"w4": "prove"}, procs={"w4:p1": [{"argv": ["python3"], "name": "python3", "pid": 3}]})
    r = run(tmp, busy, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and proves(r) == [] and "prove pane w4:p1" in r.err,
          f"a busy prove pane starts no second proof and says so ({proves(r)}, {r.err[-300:]})")
    def steps(r):
        return [(p["do"], p["item"], p.get("command") or p["body"]) for p in r.plan if p.get("job") == "prove"]

    def two(prior=(), statuses=None):
        w = world(list(prior), pulls=[pull(21, 2, ref="pool/nixos-config-20"),
                                      pull(22, 3, ref="pool/nixos-config-20", sha=OLD_HEAD)])
        w["comments"][f"{repo}#22"] = [*reviewed(comment(5, f"Grade: 9/10 (head {OLD_HEAD[:7]})")),
                                       *(comment(c["id"] + 100, c["body"].replace(HEAD, OLD_HEAD)) for c in prior)]
        w["issues"][repo] = [issue(20, 1)]
        w["comments"][f"{repo}#20"] = [*IMPLEMENTED, claim(6, "dev1", "implement"),
                                       comment(7, f"Done: PR #22 (head {OLD_HEAD})\n\n-- acer-swift-dev1"),
                                       comment(8, "Freed: acer-swift-dev1")]
        return {**w, **({"statuses": statuses} if statuses else {})}

    second = PROVE_CMD.replace("nixos-config 21", "nixos-config 22").replace(HEAD, OLD_HEAD)
    pair = [("launch", f"{repo}#21", PROVE_CMD),
            ("comment", f"{repo}#21", f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}"),
            ("comment", f"{repo}#22", f"Prove: acer-swift (head {OLD_HEAD})\nMain: {MAIN}")]
    r = run(tmp, two(), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == pair[:2] and r.claims() == [("acer-swift-prove", f"{repo}#21", "prove")]
          and "--batch" not in r.err,
          f"two due PRs of one repo start one single proof of the oldest, the other waits ({steps(r)}, {r.claims()}, "
          f"{r.err[-300:]})")
    later = two()
    later["comments"][f"{repo}#21"].append(comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}"))
    r = run(tmp, later, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == [("launch", f"{repo}#22", second), pair[2]],
          f"the waiting PR gets its own single proof on a later pass ({steps(r)}, {r.err[-300:]})")
    r = run(tmp, two(), slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites()[-1] == ["--machine", "acer-swift", "pane", "run", "w9:p1", PROVE_CMD]
          and r.ghwrites() == [("POST", f"repos/{repo}/issues/21/comments", f"body=Prove: acer-swift (head {HEAD})\nMain: {MAIN}")],
          f"--apply runs one single proof and posts Prove: on its PR only ({r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, two([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")],
                     {HEAD: [status(main=OLD_MAIN)], OLD_HEAD: [status(main=OLD_MAIN)]}), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == [] and "needs proof on new main" not in r.err,
          f"two PRs that each passed on an older main are proved again neither alone nor carried ({steps(r)}, "
          f"{r.err[-300:]})")
    heads = [f"{n:02d}" * 20 for n in range(31, 36)]

    def five(order, carry=None):
        w = world([], pulls=[pull(21 + k, 2 + k, ref="pool/nixos-config-20", sha=sha) for k, sha in enumerate(heads)])
        for k, sha in enumerate(heads):
            w["comments"][f"{repo}#{21 + k}"] = [*reviewed(comment(order[k], f"Grade: 9/10 (head {sha[:7]})")),
                                                 *([comment(900, f"Prove: acer-swift (head {sha})\nMain: {OLD_MAIN}")]
                                                   if k == carry else [])]
        w["issues"][repo] = [issue(20, 1)]
        w["comments"][f"{repo}#20"] = [*IMPLEMENTED, *(c for k, sha in enumerate(heads) for c in (
            claim(10 + 3 * k, "dev1", "implement"), comment(11 + 3 * k, f"Done: PR #{21 + k} (head {sha})\n\n-- acer-swift-dev1"),
            comment(12 + 3 * k, "Freed: acer-swift-dev1")))]
        return w | ({"statuses": {heads[carry]: [status(main=OLD_MAIN)]}} if carry is not None else {})

    def alone(n, carry=""):
        sha = heads[n - 21]
        return [("launch", f"{repo}#{n}", PROVE_CMD.replace("nixos-config 21", f"nixos-config {n}").replace(HEAD, sha)
                 .replace('prove-pr.py" ', f'prove-pr.py" {carry}' if carry else 'prove-pr.py" ')),
                ("comment", f"{repo}#{n}", f"Prove: acer-swift (head {sha})\nMain: {MAIN}")]

    r = run(tmp, five((5, 1, 4, 2, 3)), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(22) and "left out" not in r.err,
          f"of five due PRs the one graded first is proved alone, the others wait unlogged ({steps(r)}, {r.err[-300:]})")
    r = run(tmp, five((1, 2, 3, 4, 5), carry=3), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(21),
          f"a head that passed on an older main is not proved again, the first graded of the others is "
          f"({steps(r)}, {r.err[-300:]})")
    held = five((2, 1, 3, 4, 5))
    held["files"] = {f"{repo}#22": [{"filename": "secrets/x.yaml"}]}
    r = run(tmp, held, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(21) and r.err.count("left out") == 1 and f"{repo}#22: left out" in r.err,
          f"a protected PR graded first is left out and logged, the next mergeable is proved ({steps(r)}, {r.err[-300:]})")
    hot = five((1, 2, 3, 4, 5), carry=3)
    hot["pulls"][repo][4]["labels"] = [{"name": "hotfix"}]
    r = run(tmp, hot, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(25),
          f"a hotfix PR is proved before an ordinary head's carry ({steps(r)}, {r.err[-300:]})")
    hot = five((1, 2, 3, 4, 5))
    for k in (3, 4):
        hot["pulls"][repo][k]["labels"] = [{"name": "hotfix"}]
    r = run(tmp, hot, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(24),
          f"the hotfix PR graded first is proved before older graded PRs ({steps(r)}, {r.err[-300:]})")
    herd = five((1, 2, 3, 4, 5), carry=3)
    herd["issues"] = {"sammasak/herman": [issue(20, 1, "agent:pool-running")]}
    herd["pulls"] = {"sammasak/herman": [{**x, "head": {**x["head"], "ref": "pool/herman-20"}} for x in herd["pulls"][repo]]}
    herd["comments"] = {k.replace(repo, "sammasak/herman"): v for k, v in herd["comments"].items()}
    r = run(tmp, herd, slots=[slot("dev1")], args=("--repo", "sammasak/herman", *prove[2:]))
    check(r.rc == 0 and "--carry" not in json.dumps(steps(r)) and [x[1] for x in steps(r)] == ["sammasak/herman#21"] * 2,
          f"a herman head that passed on an older main is not carried ahead of the first graded ({steps(r)}, {r.err[-300:]})")
    side = five((1, 2, 3, 4, 5), carry=3)
    side["files"] = {f"{repo}#22": [{"filename": "secrets/x.yaml"}]}
    r = run(tmp, side, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(21) and f"{repo}#22: left out" in r.err
          and f"{repo}#24: left out" not in r.err,
          f"a head that passed on an older main is not due and not logged as left out ({steps(r)}, {r.err[-300:]})")
    held = five((1, 2, 3, 4, 5), carry=3)
    held["files"] = {f"{repo}#24": [{"filename": "secrets/x.yaml"}]}
    r = run(tmp, held, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == alone(21) and f"{repo}#24: left out" not in r.err,
          f"a protected head that passed on an older main is not proved again ({steps(r)}, {r.err[-300:]})")
    r = run(tmp, five((1, 2, 3, 4, 5), carry=3), slots=[slot("dev1")], args=prove[:-1])
    check(r.rc == 0 and steps(r) == alone(21),
          f"without --merge nothing is carried and the first graded is proved alone ({steps(r)}, {r.err[-300:]})")
    r = run(tmp, world([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")]) | {
        "statuses": {HEAD: [status(main=OLD_MAIN)]}}, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == [],
          f"one PR that passed on an older main is not proved again ({steps(r)}, {r.err[-300:]})")
    herman = "sammasak/herman"
    mixed = two()
    mixed["issues"][herman] = [issue(30, 1, "agent:pool-running")]
    mixed["pulls"][herman] = [pull(31, 2, ref="pool/herman-30", sha=OLD_HEAD)]
    mixed["pulls"][repo][1]["created_at"] = "2026-12-04T00:00:00Z"
    mixed["comments"][f"{herman}#31"] = reviewed(comment(7, f"Grade: 9/10 (head {OLD_HEAD[:7]})"))
    mixed["comments"][f"{herman}#30"] = [claim(6, "dev1", "implement"),
                                          comment(7, f"Done: PR #31 (head {OLD_HEAD})\n\n-- acer-swift-dev1"),
                                          comment(8, "Freed: acer-swift-dev1")]
    both = (*prove, "--repo", herman)
    r = run(tmp, mixed, slots=[slot("dev1")], args=both)
    check(r.rc == 0 and steps(r) == pair[:2],
          f"one proof per pass: the first due PR is proved, the other repo's PR waits ({steps(r)}, {r.err[-300:]})")
    mixed["herdr"]["msi-ms7758"] = herdr()
    r = run(tmp, mixed, slots=[slot("dev1")], args=(*both, "--prove", "msi-ms7758"))
    on_msi = [("launch", f"{repo}#22", second.replace("acer-swift", "msi-ms7758")),
              ("comment", f"{repo}#22", f"Prove: msi-ms7758 (head {OLD_HEAD})\nMain: {MAIN}")]
    check(r.rc == 0 and steps(r) == [*pair[:2], *on_msi],
          f"a second --prove host proves the next due PR alone and the other repo's PR waits ({steps(r)}, "
          f"{r.err[-300:]})")
    w2 = two()
    w2["herdr"]["msi-ms7758"] = herdr()
    r = run(tmp, w2, slots=[slot("dev1")], args=(*prove, "--prove", "msi-ms7758"))
    check(r.rc == 0 and steps(r) == [*pair[:2], *on_msi], f"two --prove hosts give each head one proof ({steps(r)})")
    alone = {21: [("launch", f"{repo}#21", PROVE_CMD), pair[1]],
             22: [("launch", f"{repo}#22", PROVE_CMD.replace("nixos-config 21", "nixos-config 22").replace(HEAD, OLD_HEAD)),
                  pair[2]]}
    for n, change, why in [(22, {"files": ".sops.yaml"}, "a protected file"), (21, {"files": "flake.lock"}, "a protected file"),
                           (22, {"label": "agent:no-auto-merge"}, "the agent:no-auto-merge label"),
                           (22, {"label": "agent:pool-hold"}, None),
                           (22, {"undispatched": True}, "not dispatched by the picker"),
                           (22, {"issue": "agent:no-auto-merge"}, "the agent:no-auto-merge label"),
                           (22, {"unread": True}, "files unread"),
                           (22, {"both": "secrets/x.yaml"}, "a protected file")]:
        w = two()
        if "files" in change:
            w["files"] = {f"{repo}#{n}": [{"filename": change["files"]}]}
        if "issue" in change:
            w["issues"][repo][0]["labels"].append({"name": change["issue"]})
        if "unread" in change:
            w["pulls"][repo][n - 21]["changed_files"] = 2
        if "both" in change:
            w["files"] = {f"{repo}#{m}": [{"filename": change["both"]}] for m in (21, 22)}
        if "label" in change:
            w["pulls"][repo][n - 21]["labels"].append({"name": change["label"]})
        if "undispatched" in change:
            w["comments"][f"{repo}#20"] = IMPLEMENTED
        r = run(tmp, w, slots=[slot("dev1")], args=prove)
        said = f"{repo}#{n}: left out of the proof on acer-swift, the picker may not merge it: {why}"
        check(r.rc == 0 and steps(r) == alone[43 - n] and (why is None or r.err.count(f"{repo}#{n}: left out") == 1 == r.err.count("left out") and said in r.err),
              f"a PR the picker may not merge ({change}) stays out of the batch, the other is proved alone and the "
              f"left-out PR is logged ({steps(r)}, {r.err[-300:]})")
    w = two()
    w["pulls"][repo].append(pull(23, 4, ref="pool/nixos-config-20", sha=HEAD.replace("a", "c")))
    w["comments"][f"{repo}#23"] = reviewed(comment(9, f"Grade: 9/10 (head {HEAD.replace('a', 'c')[:7]})"))
    w["comments"][f"{repo}#20"] += [claim(11, "dev1", "implement"),
                                    comment(12, f"Done: PR #23 (head {HEAD.replace('a', 'c')})\n\n-- acer-swift-dev1"),
                                    comment(13, "Freed: acer-swift-dev1")]
    w["files"] = {f"{repo}#22": [{"filename": "secrets/x.yaml"}]}
    r = run(tmp, w, slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == pair[:2] and f"{repo}#22: left out" in r.err and f"{repo}#23: left out" not in r.err,
          f"three due PRs with one protected prove the first alone, the third waits ({steps(r)}, {r.err[-300:]})")
    for w, args, what in [
            (world([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]), prove, "a Prove: on this head and main"),
            (world([comment(90, f"Prove: msi-ms7758 (head {HEAD})\nMain: {MAIN}\nrc pending")]), prove,
             "a Prove: from another host"),
            ({**world([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")]), "statuses": {HEAD: [
                status("failure", main=MAIN)]}}, prove, "a verdict on the current main, with no Prove: naming it"),
            ({**world([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")]), "statuses": {HEAD: [
                status("failure", main=MAIN, live=LIVE_OK + " built=1 reused=2 failed=foo,pkg:bar,+1 batch=3")]}}, prove,
             "a failure naming its failed checks on the current main"),
            (world([]), ("--repo", repo), "no --prove host"),
            (world([], grade=8), prove, "a head graded 8/10"),
            (world([], repo="sammasak/skills"), ("--repo", "sammasak/skills", "--prove", "acer-swift"),
             "a repository prove-pr.py has no checks for"),
            (world([], repo="o/nixos-config"), ("--repo", "o/nixos-config", "--prove", "acer-swift"),
             "another owner's nixos-config"),
            (world([], pulls=[pull(21, 2, ref="pool/nixos-config-20", sha=HEAD[:7] + "(x")]), prove, "a head that is no sha")]:
        r = run(tmp, w, slots=[slot("dev1")], args=args)
        check(r.rc == 0 and proves(r) == [], f"{what} starts no proof ({r.rc}, {proves(r)}, {r.err[-200:]})")
    started, busy = (f"{w}: acer-swift (head {HEAD})\nMain: {MAIN}" for w in ("Prove", "Prove-retry"))
    for args, on in ((prove, "with --merge"), (prove[:-1], "without --merge")):
        for cs, what in [([started, busy], "a proof that found another one running on its host"),
                         ([busy, started], "a Prove-retry: that landed before its own Prove:"),
                         ([started, busy, started, busy], "a second busy try")]:
            r = run(tmp, world([comment(90 + i, c) for i, c in enumerate(cs)]), slots=[slot("dev1")], args=args)
            check(r.rc == 0 and proves(r) == want,
                  f"{what} is proved again next tick, {on} ({r.rc}, {proves(r)}, {r.err[-200:]})")
        r = run(tmp, world([comment(90 + i, c) for i, c in enumerate([started, busy, started])]), slots=[slot("dev1")],
                args=args)
        check(r.rc == 0 and proves(r) == [],
              f"the retry that got the host starts no third proof, {on} ({r.rc}, {proves(r)})")
        r = run(tmp, world([comment(90, started), comment(91, f"Prove-retry: acer-swift (head {'0' * 40})\nMain: {MAIN}"),
                            comment(92, f"Prove-retry: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")]),
                slots=[slot("dev1")], args=args)
        check(r.rc == 0 and proves(r) == [],
              f"a Prove-retry: for another head or main reopens nothing, {on} ({r.rc}, {proves(r)})")
    r = run(tmp, world([comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}"), comment(91, started),
                        comment(92, busy)]), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and proves(r) == want, f"a finished proof on an older main and a busy one on this main leave the "
                                          f"head unproved on this main ({r.rc}, {proves(r)}, {r.err[-200:]})")
    r = run(tmp, world([comment(90, f"Re: Prove: acer-swift (head {HEAD})")]), slots=[slot("dev1")], args=prove)
    check(proves(r) == want, f"a line that only ends in Prove: does not count ({proves(r)}, {r.err[-200:]})")
    r = run(tmp, {**world([]), "fail": {"herdr": ["pane list"]}}, slots=[slot("dev1")], args=prove)
    check(r.rc == 1 and proves(r) == [] and "Traceback" not in r.err,
          f"an unread --prove host starts no proof and fails the pass ({r.rc}, {proves(r)}, {r.err[-200:]})")
    w = world([])
    w["herdr"]["msi-ms7758"] = herdr()
    r = run(tmp, w, slots=[slot("dev1")], args=(*prove, "--prove", "msi-ms7758"))
    check([x[1] for x in proves(r)] == ["acer-swift", f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}"],
          f"one head gets one proof with two --prove hosts ({proves(r)})")
    r = run(tmp, w, slots=[slot("dev1")], args=("--repo", repo, "--prove", "msi-ms7758"))
    check([x[1] for x in proves(r)] == ["msi-ms7758", f"Prove: msi-ms7758 (head {HEAD})\nMain: {MAIN}"],
          f"a --prove host with no slot is read and proves ({proves(r)}, {r.err[-200:]})")
    for c, what in [(comment(90, f"Prove: acer-swift (head {OLD_HEAD})"), "a Prove: on an older head"),
                    (comment(90, f"Prove: acer-swift (head {HEAD})", user="stranger"), "a stranger's Prove:"),
                    (comment(90, f"Prove: acer-swift (head {HEAD[:7]})\nMain: {MAIN}"), "a Prove: with a short head"),
                    (comment(90, f"Prove: acer-swift (head {HEAD})"), "a Prove: naming no main"),
                    (comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}"), "a Prove: on an older main")]:
        r = run(tmp, world([c]), slots=[slot("dev1")], args=prove)
        check(proves(r) == want, f"{what} does not count: the head is proved ({proves(r)}, {r.err[-200:]})")


def check_interrupt(tmp):
    repo, prove = "sammasak/nixos-config", ("--repo", "sammasak/nixos-config", "--prove", "acer-swift", "--merge")
    send = ["--machine", "acer-swift", "pane", "send-keys", "w4:p1", "ctrl+c"]

    def world(*argv, closed=(19,), others=(), said=()):
        h = herdr()
        h["spaces"]["w4"] = "prove"
        h["procs"]["w4:p1"] = [{"argv": ["bash", "-c", "x prove-pr.py y"], "name": "bash", "pid": 3},
                               {"argv": ["python3", "-I", "/tmp/tmp.x/src/scripts/prove-pr.py", *argv],
                                "name": "python3", "pid": 4}]
        return {"issues": {repo: [issue(20, 1, "agent:pool-running")]},
                "pulls": {repo: [pull(21, 2, ref="pool/nixos-config-20"), *others]},
                "closed": {repo: [{**pull(n, 1), "state": "closed"} for n in closed]},
                "comments": {f"{repo}#21": [*reviewed(comment(1, f"Grade: 9/10 (head {HEAD[:7]})")), *said]},
                "herdr": {"acer-swift": h}}

    def steps(r):
        return [(p["do"], p["item"], p.get("prs")) for p in r.plan if p.get("job") == "prove"]

    started = comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")
    retry = ("POST", f"repos/{repo}/issues/21/comments", f"body=Prove-retry: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")

    r = run(tmp, world("nixos-config", "19"), slots=[slot("dev1")], args=prove)
    check(r.rc == 0 and steps(r) == [("interrupt", f"{repo}#19", [19])],
          f"a prove pane proving a PR no longer open plans its interrupt and starts no proof ({steps(r)}, {r.err[-300:]})")
    r = run(tmp, world("nixos-config", "19"), slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [send] and r.ghwrites() == [] and "[19] not open" in r.err,
          f"--apply reads #19 closed and sends ctrl+c to the prove pane, and nothing else ({r.herdrwrites()}, "
          f"{r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, world("--carry", MAIN[:12], "--head", HEAD, "nixos-config", "19"), slots=[slot("dev1")],
            args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [send], f"a carried proof's flags are read past ({r.herdrwrites()})")
    r = run(tmp, world("--batch", "nixos-config", "21", "19", said=[started]), slots=[slot("dev1")],
            args=(*prove, "--apply"))
    check(r.rc == 0 and steps(r)[0] == ("interrupt", f"{repo}#19", [19]) and r.herdrwrites() == [send]
          and r.ghwrites() == [retry],
          f"a batch with one member no longer open is interrupted and its open member gets Prove-retry: on the main its "
          f"Prove: named, so it is proved again ({steps(r)}, {r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    cancelled = comment(91, f"Prove-retry: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")
    r = run(tmp, world("--batch", "nixos-config", "21", "19", said=[started, cancelled]), slots=[slot("dev1")],
            args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [send] and r.ghwrites() == [],
          f"a member whose Prove: is already cancelled gets no second Prove-retry: ({r.ghwrites()})")
    r = run(tmp, {**world("--batch", "nixos-config", "21", "19", said=[started], closed=(),
                          others=[pull(19, 1, user="someone")])}, slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [] and r.ghwrites() == [],
          f"a proof not interrupted posts no Prove-retry: ({r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    r = run(tmp, {**world("nixos-config", "19"), "moved": {f"repos/{repo}/pulls/19": [0, {"state": None}]}},
            slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 1 and r.herdrwrites() == [] and "pulls/19: no state" in r.err,
          f"a PR read with no state interrupts nothing ({r.rc}, {r.herdrwrites()}, {r.err[-300:]})")
    r = run(tmp, world("--batch", "nixos-config", "21"), slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and steps(r) == [] and r.herdrwrites() == [] and "prove pane w4:p1" in r.err,
          f"a proof of open PRs is left running ({steps(r)}, {r.herdrwrites()}, {r.err[-300:]})")
    r = run(tmp, world("herman", "19"), slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and steps(r) == [] and r.herdrwrites() == [],
          f"a proof of a repository the picker does not read is left running ({steps(r)}, {r.herdrwrites()})")
    other = world("nixos-config", "19", closed=(), others=[pull(19, 1, user="someone")])
    r = run(tmp, other, slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and r.herdrwrites() == [] and "of open PRs [19], not interrupted" in r.err,
          f"a PR missing from the items but open on re-read is not interrupted ({r.herdrwrites()}, {r.err[-300:]})")
    r = run(tmp, {**world("nixos-config", "19"), "fail": {"gh": ["pulls/19"]}}, slots=[slot("dev1")],
            args=(*prove, "--apply"))
    check(r.rc == 1 and r.herdrwrites() == [], f"an unread state interrupts nothing and fails the pass "
                                               f"({r.rc}, {r.herdrwrites()}, {r.err[-300:]})")
    idle = world(closed=())
    idle["herdr"]["acer-swift"]["procs"]["w4:p1"] = SHELL
    route = f"repos/{repo}/pulls/21"
    r = run(tmp, {**idle, "moved": {route: [2, {"state": "closed"}]}}, slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 1 and r.herdrwrites() == [] and r.ghwrites() == [] and "[21] not open since the tick's read" in r.err,
          f"a PR closed between the read and the launch gets no proof and no Prove: ({r.herdrwrites()}, {r.ghwrites()}, "
          f"{r.err[-300:]})")
    r = run(tmp, idle, slots=[slot("dev1")], args=(*prove, "--apply"))
    check(r.rc == 0 and [c[3] for c in r.herdrwrites()] == ["run"] and len(r.ghwrites()) == 1,
          f"an open PR read again at the launch is proved ({r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")


PROTECTED_FILES = [
    "CLAUDE.md", "hosts/x/claude.md", "AGENTS.md", "skills/x/SKILL.md", "global-context.md", ".claude/settings.json",
    ".agents/skills/x", ".codex/config.toml", ".github/workflows/x.yml", ".githooks/pre-push", "agents/scout.md",
    "modules/programs/cli/pi/subagent/agents/worker.md", "secrets/homelab/x.yaml",
    "modules/programs/cli/claude-code/default.nix", "modules/programs/cli/codex/default.nix",
    "modules/programs/cli/pi/key.nix", "modules/homelab/finding.md", "pkgs/factory-pick/factory_pick.py",
    "pkgs/factory-pick/package.nix", "scripts/test-factory-pick.py", "scripts/prove-pr.py", "scripts/test-prove-pr.py",
    "pkgs/nixpkgs-weekly-lane/nixpkgs_weekly_lane.py", "modules/homelab/factory-pick.nix",
    "pkgs/factory-machine/factory_machine.py", "pkgs/factory-machine/table.json", "scripts/test-factory-machine.py",
    "flake-modules/factory-machine-check.nix", "scripts/glue-ratchet/pkgs/factory-machine/factory_machine.py.allow",
    "flake-modules/factory-pick-check.nix", "scripts/glue-ratchet/pkgs/factory-pick/factory_pick.py.allow",
    "scripts/glue-ratchet/scripts/prove-pr.py.allow", "scripts/glue-ratchet/scripts/test-factory-pick.py.allow",
    "skills/x/run.py", "pkgs/y/SKILL.md", ".agents/config.toml", "flake.nix", "flake.lock", "scripts/gate_probe.py",
    "pkgs/factory-outcomes/factory_outcomes.py", "modules/homelab/factory-outcomes.nix", "hosts/x/secrets/y.yaml",
    "pkgs/z/.claude/settings.json", "pkgs/exec-pool-push-filter/push_filter.py", "modules/workers/default.nix",
    "modules/core/sops.nix", "pkgs/worker-start/worker_start.py", "scripts/test-exec-pool-push-filter.py",
    "scripts/test-worker-start.py", "scripts/test-workers-eval.py", "scripts/test-worker-permissions.py",
    "flake-modules/exec-pool-push-filter-check.nix", "flake-modules/worker-start-check.nix",
    "scripts/glue-ratchet/pkgs/exec-pool-push-filter/push_filter.py.allow",
    "scripts/glue-ratchet/pkgs/worker-start/worker_start.py.allow", "modules/core/users.nix",
    "modules/core/deploy-target.nix", "modules/core/remote-builds.nix", "modules/core/network.nix", "modules/core/fleet.nix",
    "lib/users.nix", "devenv.nix", "devenv.lock", "devenv.yaml", "hosts/acer-swift/ssh_known_hosts",
    "scripts/glue-ratchet/modules/core/x.py.allow", "scripts/lint_ratchet.py", "scripts/glue-ratchet/scripts/y.py.allow",
    ".sops.yaml", "secrets/.sops.yaml"]


def check_merge(tmp):
    args = ("--repo", MERGE_REPO, "--prove", "acer-swift", "--merge", "--apply")
    merge = ["pr", "merge", "21", "-R", MERGE_REPO, "--squash", "--match-head-commit", HEAD]
    limit = prom([("x", "1", "acer-swift", 1), ("x", "2", "acer-swift")])
    body = (f"body=Picker merge (#2101): head {HEAD}, graded 9/10 with Evidence: by an independent review on this "
            f"head, prove/pr-plus-main success (main={MAIN[:12]} tree=0123456789ab 612s hosts=8/8{LIVE_OK}) made on main {MAIN[:12]}, "
            f"merged into main {MAIN}; evidence nix build .#checks.x86_64-linux.x: ok")

    def go(world, wip=None, a=args, now=NOW):
        return run(tmp, world, slots=[REVIEWER], wip=wip, args=a, now=now)

    def reads(r, route):
        at = r.calls.index(["gh", *merge]) if ["gh", *merge] in r.calls else len(r.calls)
        return sum(c[0] == "gh" and "-X" not in c and route in [x.partition("?")[0] for x in c] for c in r.calls[:at])

    for what, w in [("a 4/10 on an older head in a PR review", {**ready(), "reviews": {f"{MERGE_REPO}#21": [
            comment(5, f"Grade: 4/10 (head {OLD_HEAD})")]}}),
                    ("a stranger's 4/10 on its head in a PR review comment", {**ready(), "review_comments": {
                        f"{MERGE_REPO}#21": [comment(5, f"Grade: 4/10 (head {HEAD})", user="stranger")]}}),
                    ("an Evidence: line with a command and an arrow result", ready(
                        grade=f"Review\nGrade: 9/10 (head {HEAD})\nEvidence: python3 -u t.py (acer) -> rc 0, 5 PASS")),
                    ("an Evidence: line with a backticked command and rc=0 (#2617)", ready(
                        grade=f"Review\nGrade: 9/10 (head {HEAD})\nEvidence: on 126c6975 merged with origin/main 37779f06 "
                        "(local merge 545b4365), `nix build --no-link -L .#checks.x86_64-linux.{grafana-dashboards,"
                        "monitoring-rules-tests,grafana-workers,grafana-dashboard-removal}` rc=0 in 587 s on acer-dev1; "
                        "`python3 -I scripts/lint_ratchet.py glue` rc=0 (1 changed file checked against 37779f06).")),
                    ("an Evidence: line with text before its backticked command and each rc=0 after it (#2647)", ready(
                        grade=f"Review\nGrade: 9/10 (head {HEAD})\nEvidence: on fc08a668, `nix build --no-link .#checks…` "
                        "each rc=0 on msi-dev1 (…)")),
                    ("a batch proof's status", ready(statuses=[status(live=LIVE_OK + " batch=3")])),
                    ("a proof naming built and reused checks", ready(
                        statuses=[status(live=LIVE_OK + " built=2 reused=5 batch=3")]))]:
        r = go(w)
        check(r.rc == 0 and r.merges() == [merge], f"{what}: merged ({r.rc}, {r.merges()}, {r.err[-200:]})")
    r = go(ready())
    check(r.rc == 0 and r.merges() == [merge] and r.ghwrites() == [("POST", f"repos/{MERGE_REPO}/issues/21/comments", body)]
          and [p["do"] for p in r.plan] == ["merge", "comment"]
          and [reads(r, f"repos/{MERGE_REPO}/{x}") for x in ("pulls/21", "issues/20", "commits/main")] == [2, 1, 2],
          f"a linked PR graded 9/10 with Evidence: on its exact head by an independent review, proved on the current main "
          f"and mergeable is merged with --match-head-commit after the PR, its issue and main are read again, then the "
          f"merge comment names the grade, the proof and main ({r.rc}, {r.merges()}, {r.ghwrites()}, {r.err[-300:]})")
    opened = [*ready()["comments"][f"{MERGE_REPO}#21"], claim(95, "pi1", "review")]
    r = go(ready(comments=[*opened[:-1], claim(95, "dev2", "fix")]))
    check(r.rc == 0 and r.merges() == [merge] and "an open review claim" not in r.err,
          f"a 9/10 PR with an open fix claim and no review claim is merged ({r.rc}, {r.merges()}, {r.err[-300:]})")
    for what, end in [("its Done:", "Done: acer-swift-pi1\nNext: review\n\n-- acer-swift-pi1"),
                      ("the picker's Timeout:", "Timeout: acer-swift-pi1")]:
        r = go(ready(comments=[*opened, comment(96, end)]))
        check(r.rc == 0 and r.merges() == [merge] and "an open review claim" not in r.err,
              f"a 9/10 PR whose later review claim was closed by {what} is merged ({r.rc}, {r.merges()}, {r.err[-300:]})")
    r = go(ready(), prom() + 'factory_outcomes_source_failed{source="nixos-config"} 0\n')
    check(r.rc == 0 and r.merges() == [merge], f"a WIP file whose sources all read merges ({r.merges()}, {r.err[-300:]})")
    w = ready()
    w["issues"][MERGE_REPO].append(issue(5, 1))
    w["pulls"][MERGE_REPO] = [pull(21, 2, ref="pool/nixos-config-5")]
    w["comments"][f"{MERGE_REPO}#21"], w["statuses"] = [], {}
    r = run(tmp, w, slots=[slot("dev1")], args=("--repo", MERGE_REPO))
    check(r.rc == 0 and ("acer-swift-dev1", f"{MERGE_REPO}#21", "review") not in r.claims(),
          f"a slot whose Done: names a PR on a branch naming another issue is not dispatched to review it ({r.claims()})")
    r = go(ready(), a=("--repo", MERGE_REPO, "--prove", "acer-swift", "--apply"))
    check(r.rc == 0 and r.plan == [] and not r.merges() and not r.mutations(),
          f"without --merge a PR ready to merge is not merged ({r.plan}, {r.merges()}, {r.err[-300:]})")
    r = go(ready(statuses=[status(main=OLD_MAIN)], comments=reviewed(comment(1, EVIDENCED))),
           a=("--repo", MERGE_REPO, "--prove", "acer-swift"))
    check(r.rc == 0 and [p.get("command") for p in r.plan if p["do"] == "launch"] == [PROVE_CMD],
          f"without --merge a head with a proof on an older main is proved, with no carry ({r.plan}, {r.err[-300:]})")
    r = go(ready(), a=args[:-1])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["merge", "comment"] and not r.merges() and not r.mutations(),
          f"a dry run prints the merge and merges nothing ({r.plan}, {r.merges()})")
    r = go(ready(files=("docs/x.md", "README.md", "CHANGELOG.md", {"filename": "docs/b.md", "previous_filename": "docs/a.md"})),
           limit)
    check(r.rc == 0 and r.merges() == [merge], f"at the WIP limit a prose-only PR is still merged ({r.merges()}, {r.err[-300:]})")
    late, at11 = "2026-12-22T23:00:00+00:00", NOW_TS + 11 * 3600
    for what, files, wip, want, logged in [
            ("a host-changing PR while a batch awaits live on an up host", ("modules/homelab/y.nix",),
             prom([("x", "1", "acer-swift", at11 - 60)], last=at11), [], "night, x#1 awaits live on acer-swift"),
            ("a prose-only PR while a batch awaits live on an up host", ("docs/y.md",),
             prom([("x", "1", "acer-swift", at11 - 60)], last=at11), [merge], "delivery healthy: 1 awaiting live"),
            ("a host-changing PR while a batch awaits live only on a host that is off", ("modules/homelab/y.nix",),
             prom([("x", "1", "black-pi", at11 - 60)], last=at11), [merge], "delivery healthy: 0 awaiting live")]:
        r = go({**ready(files=files), "up": {"acer-swift": 1, "black-pi": 0}}, wip, now=late)
        check(r.rc == 0 and r.merges() == want and logged in r.err,
              f"at night {what} is {'merged' if want else 'not merged'}, {logged!r} logged ({r.merges()}, "
              f"{r.err[-300:]})")
    r = go(ready(files=("docs/x.md",), statuses=[status(live="")]))
    check(r.rc == 0 and r.merges() == [merge], f"a prose-only PR whose proof reads no live check is merged "
                                               f"({r.merges()}, {r.err[-300:]})")
    named = "Live-check: open-webui\n"
    r = go(ready(pr={"body": f"x\n{named}"}, statuses=[status(live=" live=ok:" + hashlib.sha256(
        b"open-webui").hexdigest()[:8])]))
    check(r.rc == 0 and r.merges() == [merge] and "no live check" not in r.err,
          f"a host-changing PR graded 9/10 naming a check its proof found declared on each changed host is merged "
          f"({r.merges()}, {r.err[-300:]})")
    r = go(ready(pr={"body": f"x\n{named}"}, statuses=[status(live=" live=ok:" + hashlib.sha256(
        b"open-webui").hexdigest()[:8] + " fallback=1")]))
    check(r.rc == 0 and r.merges() == [merge] and "no live check" not in r.err,
          f"a proof whose other changed host falls back to host-healthy (fallback=1) is merged "
          f"({r.merges()}, {r.err[-300:]})")
    r = go(ready(pr={"body": "x\nLive-check: open-webui. Nothing moves at run time.\n"}, statuses=[status(
        live=" live=ok:" + hashlib.sha256(b"open-webui").hexdigest()[:8])]))
    check(r.rc == 0 and r.merges() == [merge] and "no live check" not in r.err,
          f"a Live-check name followed by a period and prose is digested as that name and merged "
          f"({r.merges()}, {r.err[-300:]})")
    edited = ready(pr={"body": named})
    r = go(edited, a=args[:-1])
    twice = ready(pr={"body": named}, comments=[*edited["comments"][f"{MERGE_REPO}#21"],
                                                comment(91, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")])
    again = go(twice, a=args[:-1])
    check([p["do"] for p in r.plan if p.get("job") == "prove"] == ["launch", "comment"] and not r.merges()
          and [p["command"] for p in r.plan if p["do"] == "launch"] == [PROVE_CMD]
          and not [p for p in again.plan if p.get("job") == "prove"],
          f"a body whose Live-check names moved since its passing proof on the current main is proved once more on it "
          f"in full, with no carry, not a second time ({r.plan}, {again.plan}, {r.err[-300:]})")
    window = ready()
    window["comments"][f"{MERGE_REPO}#20"] = [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})")]
    window["comments"][f"{MERGE_REPO}#21"] = [claim(10, "pi2", "review"),
                                              comment(11, f"{EVIDENCED}\n\n-- acer-swift-dev1"),
                                              comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]
    unsigned = [claim(10, "pi2", "review"), comment(11, EVIDENCED), comment(12, "Done: acer-swift-pi2\nNext: review"),
                comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]
    other = ready()
    other["issues"][MERGE_REPO].append(issue(5, 1))
    other["pulls"][MERGE_REPO] = [pull(21, 2, ref="pool/nixos-config-5")]
    other["comments"][f"{MERGE_REPO}#20"] = [claim(1, "dev1", "implement"), comment(2, "Done: acer-swift-dev1\nNext: review\n\n-- acer-swift-dev1")]
    other["comments"][f"{MERGE_REPO}#21"] = [claim(10, "dev1", "review"), comment(11, f"{EVIDENCED}\n\n-- acer-swift-dev1"),
                                             comment(12, "Done: acer-swift-dev1\nNext: review\n\n-- acer-swift-dev1"),
                                             comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]
    foreign, forged, late = ready(), ready(), ready()
    foreign["comments"][f"{MERGE_REPO}#20"] = [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})\n\n-- acer-swift-dev2")]
    forged["comments"][f"{MERGE_REPO}#20"] = [comment(1, "Slot: acer-swift-dev2\nJob: implement\n\n-- acer-swift-dev2"),
                                              comment(2, f"Done: PR #21 (head {HEAD})\n\n-- acer-swift-dev2")]
    late["comments"][f"{MERGE_REPO}#20"] = [claim(500, "pi2", "implement"), comment(501, f"Done: PR #21 (head {HEAD})\n\n-- acer-swift-pi2")]
    later = [*reviewed(comment(1, EVIDENCED)), comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]
    self_graded = ready()
    self_graded["comments"][f"{MERGE_REPO}#20"] = [claim(1, "pi2", "implement"), comment(2, f"Done: PR #21 (head {HEAD})")]
    split = [claim(10, "pi2", "review"), comment(11, f"Grade: 9/10 (head {HEAD})"), comment(12, EVIDENCED.split("\n")[2]),
             comment(13, "Done: acer-swift-pi2\nNext: review")]
    for what, w, wip, why in [
            ("a 9/10 on an older head", ready(grade=EVIDENCED.replace(HEAD, OLD_HEAD)), None, None),
            ("a 9/10 naming only a 7-hex prefix of the head", ready(grade=EVIDENCED.replace(HEAD, HEAD[:7])), None,
             "a short head"),
            ("a 9/10 with no Evidence: line", ready(grade=f"Grade: 9/10 (head {HEAD})"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: line is in another comment", ready(comments=split), None, "no Evidence: line"),
            ("a 9/10 with an empty Evidence: line", ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: "), None,
             "no Evidence: line"),
            ("a 9/10 with Evidence: none", ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: none"), None,
             "no Evidence: line"),
            ("a 9/10 with Evidence: n/a", ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: n/a"), None,
             "no Evidence: line"),
            ("a 9/10 whose Evidence: names no result", ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: diff read"),
             None, "no Evidence: line"),
            ("a 9/10 whose Evidence: takes its result from the next line",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: diff read:\n- a finding"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: line is followed by an arrow line",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: none\n-> ok"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: names a backticked command and no result",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: ran `nix build .#checks.x86_64-linux.x`"), None,
             "no Evidence: line"),
            ("a 9/10 whose Evidence: names a backticked command and rc= with no code",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: `x` rc="), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: names rc=0 and no backticked command",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: done rc=0"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: names rc=0 only inside a longer word after its backticked command",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: `x` src=0"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: names rc=0 on the line after its backticked command",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: `x`\nrc=0"), None, "no Evidence: line"),
            ("a 9/10 whose Evidence: names a URL and no result",
             ready(grade=f"Grade: 9/10 (head {HEAD})\nEvidence: https://example.org/run"), None, "no Evidence: line"),
            *[(f"a 4/10 on its head in PR {kind}", {**ready(), kind: {f"{MERGE_REPO}#21": [
                comment(5, f"Adversarial pass\nGrade: 4/10 (head {HEAD})\nEvidence: x -> fail")]}}, None,
               "a grade under 9 on its head in a PR review") for kind in ("reviews", "review_comments")],
            ("a 9/10 naming Evidence: mid-line", ready(grade=f"Grade: 9/10 (head {HEAD})\nno Evidence: given"), None,
             "no Evidence: line"),
            ("an 8/10 with Evidence:", ready(grade=EVIDENCED.replace("9/10", "8/10")), None, None),
            ("a 9/10 followed by an 8/10 on the head",
             ready(comments=[*reviewed(comment(1, EVIDENCED)), *reviewed(comment(2, EVIDENCED.replace("9/10", "8/10")))]),
             None, None),
            ("a proof naming no hosts", ready(statuses=[status(hosts="")]), None, "not every host's toplevel"),
            ("a proof with 7 of 8 hosts evaluated", ready(statuses=[status(hosts=" hosts=7/8")]), None,
             "not every host's toplevel"),
            ("a proof with a host term not at its end", ready(statuses=[{**status(), "description": status()[
                "description"] + " x"}]), None, "no success proof"),
            ("no proof", ready(statuses=[]), None, "no success proof"),
            *[(f"a proof with {what}", ready(statuses=[status(live=live)]), None, "no success proof")
              for what, live in (("batch=0", LIVE_OK + " batch=0"), ("batch= before live=", " batch=3" + LIVE_OK))],
            ("a host-changing PR graded 9/10 whose proof found no declared live check",
             ready(statuses=[status(live=" live=no:e3b0c442")]), None, "no live check"),
            ("a host-changing PR graded 9/10 whose proof reads no live check", ready(statuses=[status(live="")]), None,
             "no live check"),
            ("a host-changing PR whose body's Live-check lines changed since its proof",
             ready(pr={"body": "Live-check: open-webui\n"}), None, "no live check"),
            *[(f"a Live-check line {what} is no name its proof found", ready(pr={"body": body}, statuses=[status(
                live=" live=ok:" + hashlib.sha256(b"open-webui").hexdigest()[:8])]), None, "no live check")
              for what, body in (("with junk glued to its period", "Live-check: open-webui.x\n"),
                                 ("with prose and no period", "Live-check: open-webui junk\n"))],
            ("a failed proof", ready(statuses=[status("failure")]), None, "no success proof"),
            ("an UNKNOWN proof", ready(statuses=[status(unknown=True)]), None, "no success proof"),
            ("a failure newer than a success", ready(statuses=[status("failure"), status()]), None, "no success proof"),
            ("a stranger's proof", ready(statuses=[status(user="stranger")]), None, "no success proof"),
            ("a success of another context", ready(statuses=[{**status(), "context": "check/x"}]), None,
             "no success proof"),
            ("a 9/10 with another slot's review claim open on its head",
             ready(comments=[*ready()["comments"][f"{MERGE_REPO}#21"], claim(95, "pi1", "review")]), None,
             "an open review claim"),
            ("a 9/10 whose own review slot has posted no Done: yet",
             ready(comments=[*reviewed(comment(1, EVIDENCED))[:2], comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]),
             None, "an open review claim"),
            ("a 9/10 with a review claim open after another slot's Timeout:",
             ready(comments=[*ready()["comments"][f"{MERGE_REPO}#21"], claim(95, "pi1", "review"),
                             claim(96, "dev2", "review"), comment(97, "Timeout: acer-swift-dev2")]), None,
             "an open review claim"),
            ("a repo with an open issue labelled agent:pool-pause", {**ready(), "issues": {MERGE_REPO: [
                issue(20, 1), issue(30, 3, "agent:pool-pause")]}}, None, "its repo paused by agent:pool-pause"),
            *[(f"a review claim {what}", {**ready(comments=[*reviewed(comment(1, EVIDENCED), sid), comment(
                90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]), "records": records}, None,
               "review claim not dispatched by the picker") for what, sid, records in [
                ("for a slot outside --slots, though recorded", "dev9", {f"{MERGE_REPO}#21": [[10, "acer-swift-dev9", HEAD]]}),
                ("for a slot outside --slots, unrecorded", "dev9", RECORDED),
                ("naming a configured slot the picker never dispatched to this PR", "pi2", {
                    f"{MERGE_REPO}#21": [[11, "acer-swift-pi2", HEAD]], f"{MERGE_REPO}#22": [[10, "acer-swift-pi2", HEAD]]}),
                ("whose record names another slot", "pi2", {f"{MERGE_REPO}#21": [[10, "acer-swift-dev1", HEAD]]}),
                ("with no review records file", "pi2", None),
                ("with a corrupt review records file", "pi2", "{not json"),
                ("with review records of the wrong shape", "pi2", {f"{MERGE_REPO}#21": [["10", "acer-swift-pi2"]]})]],
            *[(what, {**ready(comments=[claim(10, "pi2", "review"), *[comment(i, f"{g}\n\n-- acer-swift-pi2") for i, g in grades],
                                     comment(19, "Done: acer-swift-pi2\nNext: review"),
                                     comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]),
                      "records": {f"{MERGE_REPO}#21": [record]}}, None, why) for what, grades, record, why in [
                ("a head pushed after its review claim, graded on the new head", [(11, EVIDENCED)],
                 [10, "acer-swift-pi2", OLD_HEAD], "review claim recorded on no head or another head"),
                ("a forged 9 on a head pushed after the claim beside the honest 4 on the claimed head",
                 [(11, f"Grade: 9/10 (head {HEAD})\nEvidence: true -> ok"), (12, f"Grade: 4/10 (head {OLD_HEAD})")],
                 [10, "acer-swift-pi2", OLD_HEAD], "review claim recorded on no head or another head"),
                ("a forged 9 before the honest 9 in one claim", [(11, f"Grade: 9/10 (head {HEAD})\nEvidence: true -> ok"),
                                                                (12, EVIDENCED)],
                 [10, "acer-swift-pi2", HEAD], "more than one Grade: inside its review claim"),
                ("a forged 9 after the honest 4 in one claim", [(11, f"Grade: 4/10 (head {HEAD})"), (12, EVIDENCED)],
                 [10, "acer-swift-pi2", HEAD], "more than one Grade: inside its review claim"),
                ("a review record written before records held a head", [(11, EVIDENCED)], [10, "acer-swift-pi2"],
                 "review claim recorded on no head or another head")]],
            ("a hold label on the PR", ready(pr_labels=("agent:pool-hold",)), None, None),
            ("a hold label on the linked issue", ready(issue_labels=("agent:pool-hold",)), None, None),
            ("a needs-owner label on the linked issue", ready(issue_labels=("needs-owner",)), None, None),
            ("the kill switch label on the PR", ready(pr_labels=("agent:no-auto-merge",)), None,
             "the agent:no-auto-merge label"),
            ("the kill switch label on the linked issue", ready(issue_labels=("agent:no-auto-merge",)), None,
             "the agent:no-auto-merge label"),
            ("an unlinked PR", {**ready(), "pulls": {MERGE_REPO: [pull(21, 2, ref="feature/x")]}}, None, None),
            ("a self-graded PR", self_graded, None, None),
            ("an implementer's PR on a branch naming another issue, graded by that implementer", other, None,
             "no implement claim on its linked issue"),
            ("a linked issue whose Done: PR is signed by another slot than its implement claim's", foreign, None,
             "no implement claim on its linked issue"),
            ("a linked issue whose only claim is a slot's signed comment shaped like one", forged, None,
             "no implement claim on its linked issue"),
            ("a 9/10 by a slot that implemented the linked issue after its review", late, None,
             "graded by a slot that implemented or fixed it"),
            ("a later coordinator 4/10 on the head outside any claim window",
             ready(comments=[*later, comment(95, f"Adversarial review\nGrade: 4/10 (head {HEAD})\nEvidence: x: merged")]),
             None, "a later or quoted grade under 9"),
            ("a later 4/10 naming a prefix of the head", ready(comments=[*later, comment(95, f"Grade: 4/10 (head {HEAD[:7]})")]),
             None, "a later or quoted grade under 9"),
            ("a reviewer's 3/10 after another slot's Done: closed its window",
             ready(comments=[claim(10, "pi2", "review"), comment(11, f"{EVIDENCED}\n\n-- acer-swift-pi2"),
                             comment(12, "Done: acer-swift-dev1\nNext: none\n\n-- acer-swift-dev1"),
                             comment(13, f"{EVIDENCED.replace('9/10', '3/10')}\n\n-- acer-swift-pi2"),
                             comment(14, "Done: acer-swift-pi2\nNext: review\n\n-- acer-swift-pi2"),
                             comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]),
             None, "a later or quoted grade under 9"),
            ("a 4/10 quoting an earlier 9/10 below it",
             ready(grade=f"Grade: 4/10 (head {HEAD})\nEvidence: x: fail\nQuoted:\nGrade: 9/10 (head {HEAD})"), None,
             "a later or quoted grade under 9"),
            ("a host-changing PR with a failed source in the WIP file",
             ready(), prom() + 'factory_outcomes_source_failed{source="nixos-config"} 1\n', "delivery unhealthy"),
            ("the implementer's signed 9/10 inside another slot's review window", window, None,
             "not signed by its review slot"),
            ("an unsigned 9/10 in a review window", ready(comments=unsigned), None, "not signed by its review slot"),
            ("a 9/10 whose signature is not its last line",
             ready(comments=[unsigned[0], comment(11, f"{EVIDENCED}\n\n-- acer-swift-pi2\nmore"), *unsigned[2:]]), None,
             "not signed by its review slot"),
            ("a non-markdown file under docs/ at the WIP limit", ready(files=("docs/x.md", "docs/artex/scope.json")), limit,
             "delivery unhealthy"),
            ("a PR GitHub calls unmergeable", ready(pr={"mergeable": False}), None, "GitHub reports a conflict"),
            ("a PR GitHub calls dirty", ready(pr={"mergeable_state": "dirty"}), None, "GitHub reports a conflict"),
            ("a PR whose mergeability GitHub has not computed", ready(pr={"mergeable": None}), None, "not computed"),
            ("a draft PR", ready(pr={"draft": True}), None, "not mergeable"),
            ("a PR whose single read shows another head",
             ready(moved={f"repos/{MERGE_REPO}/pulls/21": [1, {"head": {"ref": "x", "sha": OLD_HEAD}}]}), None,
             "not mergeable"),
            ("a files list shorter than changed_files", ready(pr={"changed_files": 2}), None, "files unread"),
            ("a host-changing PR at the WIP limit", ready(), limit, "delivery unhealthy"),
            ("a host-changing PR with the WIP count unknown", ready(), False, "delivery unhealthy"),
            ("a docs and a module change at the WIP limit", ready(files=("docs/x.md", "modules/x.nix")), limit,
             "delivery unhealthy"),
            ("a README outside the repo root and docs at the WIP limit", ready(files=("pkgs/y/README.md",)), limit,
             "delivery unhealthy"),
            ("a rename out of CLAUDE.md", ready(files=({"filename": "docs/y.md", "previous_filename": "CLAUDE.md"},)),
             None, "a protected file"),
            *[(f"a change to {f}", ready(files=("docs/x.md", f)), None, "a protected file") for f in PROTECTED_FILES]]:
        r = go(w, wip)
        check(r.rc == 0 and "Traceback" not in r.err and r.merges() == [] and not [
                  p for p in r.plan if p.get("job") == "merge"] and (why in r.err if why else "graded" not in r.err),
              f"{what} is not merged, rc 0, refused for {why or 'its grade, link or labels'} ({r.rc}, {r.merges()}, "
              f"{r.plan}, {r.err[-200:]})")
    old = [*reviewed(comment(1, EVIDENCED)), comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")]
    retried = [*old, *(comment(91 + i, f"{w}: acer-swift (head {HEAD})\nMain: {MAIN}")
                       for i, w in enumerate(("Prove", "Prove-retry")))]
    for what, statuses, comments in [("a success on an older main", [status(main=OLD_MAIN)], old),
                                     ("a success on an older main after a retry on the current main",
                                      [status(main=OLD_MAIN)], retried),
                                     ("a success carried from another main onto an older main",
                                      [status(main=OLD_MAIN, src=MAIN)], old)]:
        r = go(ready(statuses=statuses, comments=comments, pr={"mergeable_state": "behind"}))
        check(r.rc == 0 and r.merges() == [merge] and not r.herdrwrites()
              and not any(p.get("job") == "prove" for p in r.plan)
              and "needs proof on new main" not in r.err and len(r.ghwrites()) == 1
              and r.ghwrites()[0][2].startswith("body=Picker merge"),
              f"{what} that GitHub calls mergeable is merged with no new proof and no Prove: or Prove-retry: "
              f"({r.merges()}, {r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    left = ready(statuses=[status(main=OLD_MAIN)], comments=old, files=("docs/x.md", "flake.lock"))
    r = go(left)
    check(r.rc == 0 and not r.merges() and not r.herdrwrites() and not r.ghwrites() and "a protected file" in r.err
          and "needs proof on new main" not in r.err,
          f"a protected PR with a success on an older main is left to the coordinator, not proved again and not "
          f"refused for a new main ({r.herdrwrites()}, {r.ghwrites()}, {r.err[-300:]})")
    late = [*old, *reviewed(comment(95, f"Grade: 8/10 (head {HEAD})\nEvidence: x -> y"))]
    for what, w in [("a later grade under 9", ready(statuses=[status(main=OLD_MAIN)], comments=late)),
                    ("no success status", ready(statuses=[], comments=old))]:
        r = go(w)
        check(r.rc == 0 and not r.merges(), f"{what} on a head behind main is not merged ({r.merges()}, {r.err[-300:]})")
    for what, statuses, comments in [
            ("a passing proof on the older main", [status(main=OLD_MAIN)],
             reviewed(comment(1, f"Grade: 9/10 (head {HEAD})"))),
            ("a failed proof on the older main", [status("failure", main=OLD_MAIN)], old),
            ("an UNKNOWN proof on the current main", [status("failure", unknown=True)], old),
            ("a failed= proof on the current main", [status("failure", failed="fleet-contract-source")], old),
            ("an error status with failed= on the older main", [status("error", main=OLD_MAIN,
                                                                         failed="fleet-contract-source")], old),
            ("a failed= proof on the older main after two proofs on the current main", [status(
                "failure", main=OLD_MAIN, failed="fleet-contract-source")], [*retried, *(comment(
                    93 + i, f"{w}: acer-swift (head {HEAD})\nMain: {MAIN}") for i, w in enumerate(
                        ("Prove", "Prove-retry")))]),
            ("an UNKNOWN proof on the older main after two proofs on the current main", [status(
                "failure", main=OLD_MAIN, unknown=True)], [*retried, *(comment(93 + i, f"{w}: acer-swift (head {HEAD})"
                                                                     f"\nMain: {MAIN}") for i, w in enumerate(
                                                             ("Prove", "Prove-retry")))]),
            ("a success on the current main with no Prove: naming it, refused for its Evidence:", [status()],
             reviewed(comment(1, f"Grade: 9/10 (head {HEAD})")))]:
        r = run(tmp, ready(statuses=statuses, comments=comments), slots=[slot("dev1")], args=args[:-1])
        check(r.plan == [], f"{what}: no second prove job on the same main, and no review, fix or proof on a failed "
                            f"one ({r.plan}, {r.err[-200:]})")
    for kind, proof in [("an UNKNOWN", {"unknown": True}), ("a failed=", {"failed": "fleet-contract-source"})]:
        for what, comments in [("", old), (" once more after its proof found another running", retried)]:
            r = run(tmp, ready(statuses=[status("failure", main=OLD_MAIN, **proof)], comments=comments),
                    slots=[slot("dev1")], args=args[:-1])
            check(r.rc == 0 and not r.merges()
                  and [p["do"] for p in r.plan if p.get("job") == "prove"] == ["launch", "comment"],
                  f"{kind} proof on the older main is proved on the current main{what} ({r.plan}, {r.err[-200:]})")
    r = go(ready(statuses=[status(src=OLD_MAIN)], pr={"mergeable_state": "behind"}))
    check(r.rc == 0 and r.merges() == [merge] and f"main={MAIN[:12]} from={OLD_MAIN[:12]} tree=" in r.ghwrites()[0][2]
          and f"made on main {OLD_MAIN[:12]}, carried to main {MAIN[:12]}, merged into main {MAIN}" in r.ghwrites()[0][2],
          f"a proof carried onto the current main merges a head still behind main, with no re-grade, and the merge "
          f"comment names the carry ({r.merges()}, {r.ghwrites()}, {r.err[-300:]})")
    for what, pr, why, statuses in [
            ("GitHub reports a conflict", {"mergeable": False}, "GitHub reports a conflict", None),
            ("GitHub calls it dirty", {"mergeable_state": "dirty"}, "GitHub reports a conflict", None),
            ("GitHub reports a conflict on a success on an older main", {"mergeable": False},
             "GitHub reports a conflict", [status(main=OLD_MAIN)])]:
        r = run(tmp, ready(pr=pr, statuses=statuses), slots=[slot("dev1")], args=args[:-1])
        check(not r.merges() and r.claims() == [("acer-swift-dev1", f"{MERGE_REPO}#21", "fix")] and why in r.err,
              f"{what}: refused as a conflict and handed to a fix ({r.claims()}, {r.err[-300:]})")
    for what, statuses in [("with a proof", None), ("with no proof", []),
                           ("with a success on an older main", [status(main=OLD_MAIN)])]:
        r = run(tmp, ready(pr={"mergeable": None}, statuses=statuses), slots=[slot("dev1")], args=args)
        check(r.plan == [] and not r.ghwrites() and not r.herdrwrites() and "not computed" in r.err,
              f"GitHub's mergeable still null {what}: unknown, no merge and no job this tick ({r.plan}, {r.err[-200:]})")
    issues, labels = f"repos/{MERGE_REPO}/issues/20", [{"name": "bug"}]
    for what, moved in [
            ("the head moved", {f"repos/{MERGE_REPO}/pulls/21": [2, {"head": {"ref": "x", "sha": OLD_HEAD}}]}),
            ("main moved", {f"repos/{MERGE_REPO}/commits/main": [2, {"sha": OLD_MAIN}]}),
            ("a hold label was put on the PR", {f"repos/{MERGE_REPO}/pulls/21": [2, {"labels": [{"name": "agent:pool-hold"}]}]}),
            ("a label was put on the linked issue", {issues: [1, {"labels": [*labels, {"name": "needs-owner"}]}]}),
            ("a label was taken off the linked issue", {issues: [1, {"labels": []}]}),
            ("the PR was closed", {f"repos/{MERGE_REPO}/pulls/21": [2, {"state": "closed"}]}),
            ("the PR turned back into a draft", {f"repos/{MERGE_REPO}/pulls/21": [2, {"draft": True}]}),
            ("the linked issue was closed", {issues: [1, {"state": "closed"}]}),
            ("GitHub no longer calls it mergeable", {f"repos/{MERGE_REPO}/pulls/21": [2, {"mergeable": False}]}),
            ("a newer failed proof was posted on the head",
             {f"repos/{MERGE_REPO}/commits/{HEAD}/statuses": [2, [status("failure"), status()]]}),
            ("a review claim was posted",
             {f"repos/{MERGE_REPO}/issues/21/comments": [2, [*ready()["comments"][f"{MERGE_REPO}#21"],
                                                             claim(95, "pi1", "review")]]}),
            ("a 4/10 on the head was posted",
             {f"repos/{MERGE_REPO}/issues/21/comments": [2, [*ready()["comments"][f"{MERGE_REPO}#21"],
                                                             comment(95, f"Grade: 4/10 (head {HEAD[:7]})")]]}),
            ("a Live-check: line was put in the body",
             {f"repos/{MERGE_REPO}/pulls/21": [2, {"body": "Live-check: open-webui\n"}]})]:
        r = go(ready(issue_labels=("bug",), moved=moved))
        check(r.rc == 1 and r.merges() == [] and [p["do"] for p in r.plan] == ["merge"] and not r.ghwrites()
              and "moved since the tick's read" in r.err,
              f"{what} between the tick's read and the merge: refused, no merge comment, rc 1 ({r.rc}, {r.merges()}, "
              f"{r.ghwrites()}, {r.err[-300:]})")
    r = go({**ready(), "records": {f"{MERGE_REPO}#21": [[10, "acer-swift-pi2", OLD_HEAD]]}})
    check(r.rc == 0 and r.merges() == [] and not [p for p in r.plan if p.get("job") == "prove"]
          and "a new review is due" in r.err,
          f"a head pushed after its review claim is due a new review, not a proof or a merge ({r.rc}, {r.plan}, "
          f"{r.err[-300:]})")
    graded_old = reviewed(comment(1, EVIDENCED.replace(HEAD, OLD_HEAD)))
    proved = comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")
    survives = comment(91, f"Grade survives: {OLD_HEAD} -> {HEAD}\nfirst parent: ok\nsecond parent: ok\n"
                           f"remerge-diff: empty\nnarrow check: ok")
    review_claim = [("acer-swift-pi1", f"{MERGE_REPO}#21", "review")]

    def merged_main(comments, compare="ahead", statuses=None, **kw):
        return {**ready(comments=comments, statuses=statuses, **kw),
                "records": {f"{MERGE_REPO}#21": [[10, "acer-swift-pi2", OLD_HEAD]]},
                "parents": {HEAD: [OLD_HEAD, OLD_MAIN]}, "compare": {OLD_MAIN: compare}}

    r = go(merged_main([*graded_old, proved, survives]))
    check(r.rc == 0 and r.merges() == [merge] and len(r.ghwrites()) == 1
          and r.ghwrites()[0][2].endswith(f"; evidence nix build .#checks.x86_64-linux.x: ok, grade survives from {OLD_HEAD} "
                                          "(unsigned Grade survives: after its proof): first parent: ok / second parent: "
                                          "ok / remerge-diff: empty / narrow check: ok"),
          f"a clean merge of main into a head graded 9/10, its second parent on main, proved and named by a Grade "
          f"survives: line, merges on the old grade and says so ({r.rc}, {r.merges()}, {r.ghwrites()}, {r.err[-300:]})")
    for what, w in [
            ("no Grade survives: line after its proof (a hand-resolved merge)", merged_main([*graded_old, proved])),
            ("a second parent not on main", merged_main([*graded_old, proved, survives], compare="diverged")),
            ("a Grade survives: line naming another graded head",
             merged_main([*graded_old, proved, comment(91, f"Grade survives: {MAIN} -> {HEAD}")])),
            ("a first parent that is not the graded head",
             {**merged_main([*graded_old, proved, survives]), "parents": {HEAD: [MAIN, OLD_MAIN]}}),
            ("a Grade survives: line signed by a slot",
             merged_main([*graded_old, proved, {**survives, "body": survives["body"] + "\n\n-- acer-swift-dev2"}])),
            ("a Grade survives: line posted before its proof", merged_main([*graded_old, {**survives, "id": 89}, proved])),
            ("a Grade survives: line naming another head",
             merged_main([*graded_old, proved, {**survives, "body": survives["body"].replace(f"-> {HEAD}", f"-> {MAIN}")}])),
            ("a newer Grade survives: line naming another graded head",
             merged_main([*graded_old, proved, survives, comment(92, f"Grade survives: {MAIN} -> {HEAD}")]))]:
        r = run(tmp, w, slots=[REVIEWER, slot("pi1", ["review"])], args=args[:-1])
        check(r.rc == 0 and r.merges() == [] and r.claims() == review_claim,
              f"{what}: not merged, a review is due ({r.rc}, {r.plan}, {r.err[-300:]})")
    for what, w, why in [
            ("a later grade under 9 on the merge head", merged_main([*graded_old, proved, survives,
                                                                     comment(95, f"Grade: 4/10 (head {HEAD})")]),
             "a later or quoted grade under 9 on its head"),
            ("a later grade under 9 on the graded head", merged_main([*graded_old, proved, survives,
                                                                      comment(95, f"Grade: 4/10 (head {OLD_HEAD})")]),
             "a later or quoted grade under 9 on its head"),
            ("a grade under 9 on the graded head in a PR review",
             {**merged_main([*graded_old, proved, survives]),
              "reviews": {f"{MERGE_REPO}#21": [comment(5, f"Grade: 4/10 (head {OLD_HEAD})")]}},
             "a grade under 9 on its head in a PR review")]:
        r = go(w)
        check(r.rc == 0 and r.merges() == [] and why in r.err, f"{what}: not merged ({r.rc}, {r.plan}, {r.err[-300:]})")
    r = run(tmp, merged_main(graded_old, statuses=[]), slots=[REVIEWER, slot("pi1", ["review"])], args=args[:-1])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["launch", "comment"] and r.plan[0]["command"] == PROVE_CMD
          and r.plan[1]["body"] == f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}",
          f"an ungraded clean merge of main into a graded head is proved before any review ({r.plan}, {r.err[-300:]})")
    r = run(tmp, merged_main(reviewed(comment(1, EVIDENCED.replace(HEAD, OLD_HEAD).replace("9/10", "8/10"))),
                             statuses=[]), slots=[REVIEWER, slot("pi1", ["review"])], args=args[:-1])
    check(r.rc == 0 and r.claims() == review_claim and not any(p["do"] == "launch" and p.get("command") == PROVE_CMD
                                                               for p in r.plan),
          f"a merge of main into a head graded 8/10 is reviewed, not proved ({r.plan}, {r.err[-300:]})")
    r = run(tmp, merged_main([*graded_old, comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")],
                             statuses=[]), slots=[REVIEWER, slot("pi1", ["review"])], args=args[:-1])
    check(r.rc == 0 and [p["do"] for p in r.plan] == ["launch", "comment"],
          f"an ungraded merge head proved only on an older main is proved again ({r.plan}, {r.err[-300:]})")
    older = comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {OLD_MAIN}")
    r = run(tmp, merged_main([*graded_old, older], statuses=[status(main=OLD_MAIN)]),
            slots=[REVIEWER, slot("pi1", ["review"])], args=args[:-1])
    check(r.rc == 0 and r.claims() == review_claim and not any(p.get("job") == "prove" for p in r.plan),
          f"an ungraded merge head with a passing proof on an older main and no Grade survives: is reviewed, not "
          f"proved again ({r.plan}, {r.err[-300:]})")
    for what, st in [("a failed", status("failure", main=OLD_MAIN)),
                     ("an UNKNOWN", status(main=OLD_MAIN, unknown=True))]:
        r = run(tmp, merged_main([*graded_old, older], statuses=[st]), slots=[REVIEWER, slot("pi1", ["review"])],
                args=args[:-1])
        check(r.rc == 0 and [p.get("command") for p in r.plan if p["do"] == "launch"] == [PROVE_CMD],
              f"an ungraded merge head with {what} proof on an older main is proved in full, never carried "
              f"({r.plan}, {r.err[-300:]})")
    r = run(tmp, merged_main([*graded_old, proved], statuses=[]), slots=[REVIEWER, slot("pi1", ["review"])],
            args=args[:-1])
    check(r.rc == 0 and r.plan == [], f"its proof still running: no review and no second proof ({r.plan}, {r.err[-300:]})")
    r = go(merged_main([*graded_old, proved, survives], moved={
        f"repos/{MERGE_REPO}/issues/21/comments": [2, [*graded_old, proved]]}))
    check(r.rc == 1 and r.merges() == [] and not r.ghwrites() and "moved since the tick's read" in r.err,
          f"a Grade survives: line gone between the tick's read and the merge: refused ({r.rc}, {r.merges()}, "
          f"{r.err[-300:]})")
    for what, extra in [("in a comment", {"moved": {f"repos/{MERGE_REPO}/issues/21/comments": [
            2, [*graded_old, proved, survives, comment(95, f"Grade: 4/10 (head {OLD_HEAD})")]]}}),
                        ("in a PR review", {"moved": {f"repos/{MERGE_REPO}/pulls/21/reviews": [
                            2, [comment(5, f"Grade: 4/10 (head {OLD_HEAD})")]]}})]:
        r = go({**merged_main([*graded_old, proved, survives]), **extra})
        check(r.rc == 1 and r.merges() == [] and "moved since the tick's read" in r.err,
              f"a grade under 9 on the graded head {what} after the tick's read: refused ({r.rc}, {r.merges()}, "
              f"{r.err[-300:]})")
    r = go(ready(moved={f"repos/{MERGE_REPO}/issues": [2, [issue(20, 1), issue(30, 3, "agent:pool-pause")]]}))
    check(r.rc == 1 and r.merges() == [] and [p["do"] for p in r.plan] == ["merge"] and not r.ghwrites()
          and "paused by agent:pool-pause on [30] since the tick's read" in r.err,
          f"a pause issue opened between the tick's read and the merge: refused, no merge comment, rc 1 ({r.rc}, "
          f"{r.merges()}, {r.err[-300:]})")
    r = go({**ready(), "fail": {"gh": ["pr merge"]}})
    check(r.rc == 1 and r.merges() == [merge] and not r.ghwrites(),
          f"a merge GitHub refuses (the head moved under --match-head-commit) posts no merge comment ({r.rc}, {r.ghwrites()}, "
          f"{r.err[-300:]})")
    stale = prom([("x", "1", "acer-swift")], last=NOW_TS - 600)
    r = go(ready(), stale)
    check(r.rc == 0 and r.merges() == [merge], f"tick 1: WIP 1 of 2, counted after main's head commit, merges ({r.merges()}, "
                                               f"{r.err[-300:]})")
    for what, files, want in [("a host-changing PR", ("modules/homelab/y.nix",), []),
                              ("a prose-only PR", ("docs/y.md",), [merge])]:
        r = go({**ready(files=files), "main_date": "2026-12-22T11:59:00Z"}, stale)
        check(r.rc == 0 and r.merges() == want and (want or "not newer than main's head commit" in r.err),
              f"tick 2 on the same WIP file, main's head commit (tick 1's merge) newer than its count: {what} is "
              f"{'merged' if want else 'not merged'} ({r.merges()}, {r.err[-300:]})")
    r = go({**ready(), "main_date": "garbage"})
    check(r.rc == 0 and r.merges() == [] and "merge reads failed" in r.err,
          f"main's head commit with no readable date merges nothing ({r.merges()}, {r.err[-300:]})")
    for sha, what in [(HEAD, "a second PR ready to merge waits for the next tick"),
                      (OLD_HEAD, "a second PR due a proof waits: that main is about to move")]:
        two = ready()
        two["issues"][MERGE_REPO].append(issue(30, 1, "agent:pool-running"))
        two["pulls"][MERGE_REPO].append(pull(31, 3, ref="pool/nixos-config-30", sha=sha))
        two["comments"][f"{MERGE_REPO}#31"] = reviewed(comment(2, EVIDENCED.replace(HEAD, sha)))
        two["files"][f"{MERGE_REPO}#31"] = [{"filename": "modules/y.nix"}]
        r = go(two, a=args[:-1])
        check([p["item"] for p in r.plan] == [f"{MERGE_REPO}#21"] * 2 and r.plan[0]["do"] == "merge",
              f"one merge per repo a tick, the oldest first: {what} ({r.plan}, {r.err[-200:]})")


TABLE = pathlib.Path(__file__).resolve().parent.parent / "pkgs" / "factory-machine" / "table.json"
MOVED = re.compile(r"^factory-transition (.*)$", re.M)


def moves(r):
    return [dict(kv.split("=", 1) for kv in m.split()) for m in MOVED.findall(r.err)]


def edges(r, machine=None):
    return [(m["machine"], m["from"], m["to"], m["event"]) for m in moves(r) if machine in (None, m["machine"])]


def counted(path):
    text = path.read_text() if path.exists() else ""
    return {m.group(1): int(m.group(2)) for m in re.finditer(r"^(factory_\w+\{.*\}) (\d+)$", text, re.M)}


def series(m, s, e, n):
    return f'factory_transition_total{{by="picker",event="{e}",from="{s}",machine="{m}",to="{n}"}}'


def check_transitions(tmp):
    rows = json.loads(TABLE.read_text())["rows"]
    picker = {(r[0], r[1], r[2], r[4]) for r in rows if r[5] == "picker"}
    path = tmp / "factory-transitions.prom"
    path.unlink(missing_ok=True)
    seen = []

    def tick(world, slots=None, args=(*APPLY, "--transitions", str(path))):
        r = run(tmp, world, slots=slots or [slot("dev1")], args=args)
        seen.extend(moves(r))
        return r

    implement = {"issues": {"o/r": [issue(7, 3, "agent:pool-ready")]}}
    want = [("slot", "free", "working", "implement"), ("work-item", "ready", "running", "implement")]
    r = tick(implement)
    check(r.rc == 0 and edges(r) == want and counted(path).get(series("work-item", "ready", "implement", "running")) == 1
          and counted(path).get(series("slot", "free", "implement", "working")) == 1,
          f"an applied implement claim prints ready to running and the slot's free to working, each counted 1 "
          f"({edges(r)}, {r.err[-300:]})")
    check(moves(r)[1:2] == [{"machine": "work-item", "from": "ready", "to": "running", "event": "implement",
                             "item": "o/r#7", "slot": "acer-swift-dev1", "by": "picker", "result": "transition"}],
          f"the line names the item, the slot and the picker ({moves(r)[1:]})")
    r = tick(implement)
    check(edges(r) == want and counted(path).get(series("work-item", "ready", "implement", "running")) == 2
          and counted(path).get(series("slot", "free", "implement", "working")) == 2,
          f"a second applied claim on the same file counts 2 ({counted(path)})")
    path.unlink(missing_ok=True)
    r = tick(implement, args=("--repo", "o/r", "--transitions", str(path)))
    check(r.rc == 0 and not moves(r) and not path.exists()
          and [p.get("edge") for p in r.plan] == [None, ["slot", "free", "implement"], None,
                                                   ["work-item", "ready", "implement"]],
          f"a dry run prints no line and writes no file, but its plan carries each edge ({r.plan}, {r.err[-300:]})")
    r = tick({**implement, "fail": {"herdr": ["pane run"]}})
    check(r.rc == 1 and not moves(r) and not path.exists(), f"a failed launch prints neither line ({r.err[-300:]})")
    live = {"acer-swift": herdr(dev1="w1:p1")}
    for what, labels, body, pulls, item in [
            ("Done: PR with its linked PR", ["agent:pool-running"], f"Done: PR #21 (head {HEAD})",
             [pull(21, 2, body="Closes #20")], ("running", "review", "close")),
            ("Done: PR with no linked PR", ["agent:pool-running"], f"Done: PR #21 (head {HEAD})", [],
             ("running", "untriaged", "close")),
            ("Done: none", ["agent:pool-running"], "Done: none", [], ("running", "untriaged", "close")),
            ("Triage: ready", [], "Triage: ready", [], ("untriaged", "ready", "close")),
            ("Triage: blocked", [], "Triage: blocked", [], ("untriaged", "hold", "close")),
            ("Next: hold", ["agent:pool-running"], "Done: acer-swift-dev1\nNext: hold", [], ("running", "hold", "close")),
            ("Next: parked", ["agent:pool-running"], "Done: acer-swift-dev1\nNext: parked", [],
             ("running", "hold", "close"))]:
        job = "triage" if body.startswith("Triage") else "implement"
        r = tick({"issues": {"o/r": [issue(20, 1, *labels)]}, "pulls": {"o/r": pulls}, "herdr": live,
                  "comments": {"o/r#20": [claim(5, "dev1", job), comment(6, body)]}, "work": {"acer-swift/dev1": 0}})
        check(r.rc == 0 and edges(r) == [("work-item", *item), ("slot", "working", "exiting", "close"),
                                         ("slot", "exiting", "free", "free")],
              f"{what}: {item[0]} to {item[1]}, then the reap's working to exiting and Freed:'s exiting to free at 0 "
              f"entries ({edges(r)}, {r.err[-300:]})")
    for job in ("review", "fix"):
        r = tick({"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
                  "work": {"acer-swift/dev1": 0},
                  "comments": {"o/r#21": [claim(5, "dev1", job), comment(6, "Done: acer-swift-dev1\nNext: hold")]}})
        check(r.rc == 0 and post(21, HOLD) in r.ghwrites() and not edges(r, "work-item"),
              f"a {job} claim closing with Next: hold labels the PR and prints no work-item line "
              f"({r.ghwrites()}, {edges(r)}, {r.err[-300:]})")
    r = tick({"issues": {"o/r": [issue(20, 1)]}, "herdr": live, "work": {"acer-swift/dev1": 0},
              "comments": {"o/r#20": [claim(5, "dev1", "triage"), comment(6, "Triage: blocked")]},
              "fail": {"gh": ["labels[]=blocked"]}})
    check(r.calls.count(["gh", "api", "-X", "POST", "repos/o/r/issues/20/labels", "-f", "labels[]=agent:pool-hold"]) == 1
          and not edges(r), f"Triage: blocked whose second label fails prints no line ({edges(r)}, {r.err[-300:]})")
    r = tick({"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "herdr": live, "work": {"acer-swift/dev1": 3},
              "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(91))]}})
    check(r.rc == 0 and edges(r) == [("slot", "working", "exiting", "timeout"),
                                     ("slot", "exiting", "closing", "pane_exited"), ("slot", "closing", "free", "free"),
                                     ("work-item", "running", "ready", "timeout")],
          f"a timed-out claim on an emptied slot: working to exiting on timeout, the snapshot's exiting to closing, "
          f"closing to free above 0 entries, then "
          f"running to ready on timeout ({edges(r)}, {r.err[-300:]})")
    fix = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
           "comments": {"o/r#21": [*reviewed(comment(1, f"Grade: 6/10 (head {HEAD[:7]})")),
                                   claim(20, "dev1", "fix", at=ago(91))]},
           "work": {"acer-swift/dev1": 3}, "herdr": live}
    stop = {"issues": {"o/r": [issue(20, 1, "agent:pool-running", HOLD)]}, "herdr": live, "work": {"acer-swift/dev1": 3},
            "comments": {"o/r#20": [claim(5, "dev1", "implement", at=ago(91))]}}
    for what, world in [("a fix claim on a PR", fix), ("an implement claim on a held issue", stop)]:
        r = tick(world)
        check(r.rc == 0 and "body=Timeout: acer-swift-dev1" in str(r.ghwrites()) and not edges(r, "work-item")
              and edges(r, "slot")[:1] == [("slot", "working", "exiting", "timeout")],
              f"{what} timed out: the slot lines and no work-item line ({edges(r)}, {r.ghwrites()}, {r.err[-300:]})")
    done = [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: review")]
    refused = {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
               "comments": {"o/r#20": done}, "work": {"acer-swift/dev1": 0},
               "fail": {"ssh": ["start container-idle-restart-"]}}
    r = tick(refused)
    check(r.rc == 0 and "body=Stuck: acer-swift-dev1" in str(r.ghwrites()) and edges(r) == []
          and not counted(path).get(series("slot", "closing", "stuck", "stuck")),
          f"a refused unit at 0 entries (the slot in exiting, no exiting stuck row) prints no line "
          f"({edges(r)}, {r.err[-300:]})")
    path.unlink(missing_ok=True)
    r = tick({**refused, "work": {"acer-swift/dev1": 3}})
    check(r.rc == 0 and edges(r) == [("slot", "exiting", "closing", "pane_exited"), ("slot", "closing", "stuck", "stuck")]
          and counted(path).get(series("slot", "exiting", "pane_exited", "closing")) == 1
          and counted(path).get(series("slot", "closing", "stuck", "stuck")) == 1,
          f"a refused last unit above 0 entries: the snapshot's exiting to closing, then closing to stuck once and no "
          f"free ({edges(r)}, {r.err[-300:]})")
    r = tick({**refused, "work": {"acer-swift/dev1": 3}, "fail": {"ssh": ["start worker-snapshot-"]}})
    check(r.rc == 0 and "body=Stuck: acer-swift-dev1" in str(r.ghwrites()) and edges(r) == [],
          f"a refused snapshot leaves the slot in exiting and prints no line ({edges(r)}, {r.err[-300:]})")
    r = tick({"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "work": {"acer-swift/dev1": 0},
              "comments": {"o/r#20": [claim(5, "dev1", "implement")]}})
    check(r.rc == 0 and edges(r) == [("work-item", "running", "ready", "ready")],
          f"an orphaned running issue prints running to ready ({edges(r)}, {r.err[-300:]})")
    graded = [c for k in (1, 2, 3) for c in reviewed(comment(k, f"Grade: 5/10 (head {HEAD[:7]})"))]
    r = tick({"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(21, 2, body="Closes #20")]},
              "comments": {"o/r#21": graded}})
    check(r.rc == 0 and edges(r) == [("work-item", "fix", "hold", "park")],
          f"a PR out of rounds prints fix to hold on park ({edges(r)}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(20, 1)]}, "pulls": {"o/r": [pull(31, 1, ref="pool/x")]}}, slots=[],
            args=(*APPLY, "--transitions", str(path)))
    seen.extend(moves(r))
    check(r.rc == 0 and edges(r) == [("work-item", "unlinked", "unlinked", "unlinked")]
          and moves(r)[0]["item"] == "o/r#31" and "slot" not in moves(r)[0]
          and counted(path).get(series("work-item", "unlinked", "unlinked", "unlinked")) == 1,
          f"an Unlinked: comment prints unlinked to unlinked once, with no slot ({moves(r)}, {r.err[-300:]})")
    herman = {**json.loads(json.dumps(ready()).replace("nixos-config", "herman")),
              "records": json.loads(json.dumps(RECORDED).replace("nixos-config", "herman"))}
    for what, world, repo, merged in [
            ("a deploy-repo PR", ready(), MERGE_REPO, [("work-item", "mergeable", "merged_not_live", "merge"),
                                                       ("delivery", "[*]", "merged", "merge")]),
            ("a herman PR", herman, "sammasak/herman", [("work-item", "mergeable", "completed", "merge")])]:
        path.unlink(missing_ok=True)
        merge = ("--repo", repo, "--prove", "acer-swift", "--merge", "--apply", "--transitions", str(path))
        r = run(tmp, world, slots=[REVIEWER], args=merge)
        seen.extend(moves(r))
        n = counted(path)
        check(r.rc == 0 and len(r.merges()) == 1 and edges(r) == merged and moves(r)[0]["item"] == f"{repo}#21"
              and all(n.get(series(*m[:2], "merge", m[2])) == 1 for m in merged)
              and sum(v for k, v in n.items() if 'event="merge"' in k) == len(merged),
              f"an applied picker merge of {what} prints {merged} and counts it once ({edges(r)}, {n}, {r.err[-300:]})")
        r = run(tmp, world, slots=[REVIEWER], args=merge[:5])
        check(r.rc == 0 and not moves(r) and [p.get("edge") for p in r.plan] == [
                  ["work-item", "mergeable", "merge", *(["deploy_repo"] if repo == MERGE_REPO else [])], None]
              and [p.get("also") for p in r.plan] == [[["delivery", "[*]", "merge"]] if repo == MERGE_REPO else None, None],
              f"a dry run merge of {what} prints no line and only its merge step carries the edge ({r.plan}, {r.err[-300:]})")
    path.unlink(missing_ok=True)
    merge = ("--repo", MERGE_REPO, "--prove", "acer-swift", "--merge", "--apply", "--transitions", str(path))
    for what, world in [("GitHub refuses the merge", {**ready(), "fail": {"gh": ["pr merge"]}}),
                        ("the PR moved since the read",
                         ready(moved={f"repos/{MERGE_REPO}/pulls/21": [2, {"head": {"ref": "x", "sha": OLD_HEAD}}]}))]:
        r = run(tmp, world, slots=[REVIEWER], args=merge)
        check(r.rc == 1 and not r.merges()[1:] and not moves(r) and not path.exists(),
              f"{what}: no line and no count ({edges(r)}, {r.err[-300:]})")
    r = run(tmp, {**ready(), "fail": {"gh": ["body=Picker merge"]}}, slots=[REVIEWER], args=merge)
    check(r.rc == 1 and len(r.merges()) == 1 and edges(r) == [("work-item", "mergeable", "merged_not_live", "merge"),
                                                              ("delivery", "[*]", "merged", "merge")],
          f"a merge whose comment fails still prints its merge ({edges(r)}, {r.err[-300:]})")
    hooks = tmp / "hooks.json"
    hooks.write_text(json.dumps([{"machine": "work-item", "from": "mergeable", "to": to,
                                  "unit": "factory-hook-merged@.service"} for to in ("merged_not_live", "completed")]))

    def started(r):
        return [c[1:] for c in r.calls if c[0] == "systemctl"]

    for what, world, repo in [("a deploy-repo PR", ready(), MERGE_REPO), ("a herman PR", herman, "sammasak/herman")]:
        unit = "factory-hook-merged@" + repo.replace("-", "\\x2d").replace("/", "-") + "\\x2321.service"
        hooked = ("--repo", repo, "--prove", "acer-swift", "--merge", "--apply", "--hooks", str(hooks))
        r = run(tmp, world, slots=[REVIEWER], args=hooked)
        check(r.rc == 0 and len(r.merges()) == 1 and started(r) == [["--user", "start", "--no-block", unit]],
              f"an applied picker merge of {what} with the merge hooks starts {unit} once ({started(r)}, {r.err[-300:]})")
        r = run(tmp, world, slots=[REVIEWER], args=hooked[:5] + hooked[6:])
        check(r.rc == 0 and not started(r), f"a dry run merge of {what} starts no hook ({started(r)})")
        r = run(tmp, world, slots=[REVIEWER], args=hooked[:6])
        check(r.rc == 0 and len(r.merges()) == 1 and not started(r),
              f"a merge of {what} with no --hooks starts nothing ({started(r)})")
    r = run(tmp, {**ready(), "fail": {"systemctl": ["factory-hook-merged"]}}, slots=[REVIEWER],
            args=("--repo", MERGE_REPO, "--prove", "acer-swift", "--merge", "--apply", "--hooks", str(hooks)))
    check(r.rc == 0 and len(r.merges()) == 1 and len(started(r)) == 1
          and len([line for line in r.err.splitlines() if line.startswith("factory-hook:")]) == 1,
          f"a refused hook start prints one line and the tick still passes ({started(r)}, {r.err[-300:]})")
    r = run(tmp, {**ready(), "fail": {"gh": ["pr merge"]}}, slots=[REVIEWER],
            args=("--repo", MERGE_REPO, "--prove", "acer-swift", "--merge", "--apply", "--hooks", str(hooks)))
    check(r.rc == 1 and not started(r), f"a refused merge starts no hook ({started(r)}, {r.err[-300:]})")
    r = run(tmp, {"issues": {"o/r": [issue(7, 3, "agent:pool-ready")]}}, slots=[slot("dev1")],
            args=(*APPLY, "--hooks", str(hooks)))
    check(r.rc == 0 and len(r.claims()) == 1 and not started(r), f"an implement claim starts no merge hook ({started(r)})")
    for what, text in [("a missing file", None), ("not JSON", "{"), ("an entry without a unit", json.dumps(
            [{"machine": "work-item", "from": "mergeable", "to": "completed"}])), ("a number", json.dumps(
            [{"machine": "work-item", "from": "mergeable", "to": "completed", "unit": 7}]))]:
        bad = tmp / "bad-hooks.json"
        bad.unlink(missing_ok=True)
        if text is not None:
            bad.write_text(text)
        r = run(tmp, ready(), slots=[REVIEWER],
                args=("--repo", MERGE_REPO, "--prove", "acer-swift", "--merge", "--apply", "--hooks", str(bad)))
        check(r.rc == 1 and len(r.merges()) == 1 and not started(r) and "no hook starts this pass" in r.err,
              f"--hooks with {what} is logged, fails the tick, starts nothing and the merge goes on ({r.rc}, "
              f"{started(r)}, {r.err[-300:]})")
    prove = ("--repo", MERGE_REPO, "--prove", "acer-swift", "--apply", "--transitions", str(path))
    unproved = ready(comments=reviewed(comment(1, EVIDENCED)))
    path.unlink(missing_ok=True)
    r = run(tmp, unproved, slots=[], args=prove)
    seen.extend(moves(r))
    check(r.rc == 0 and edges(r) == [("work-item", "mergeable", "mergeable", "prove")]
          and moves(r)[0]["slot"] == "acer-swift-prove"
          and counted(path).get(series("work-item", "mergeable", "prove", "mergeable")) == 1,
          f"an applied Prove: prints mergeable to mergeable on prove once ({edges(r)}, {r.err[-300:]})")
    r = run(tmp, ready(), slots=[], args=prove)
    check(r.rc == 0 and not moves(r) and counted(path).get(series("work-item", "mergeable", "prove", "mergeable")) == 1,
          f"a head with its Prove: starts no proof and prints no second line ({edges(r)}, {r.err[-300:]})")
    for what, fail in [("a failed launch", {"herdr": ["pane run"]}), ("a failed Prove: comment", {"gh": ["body=Prove:"]})]:
        r = run(tmp, {**unproved, "fail": fail}, slots=[], args=prove)
        check(r.rc == 1 and not moves(r), f"{what} prints no prove line ({edges(r)}, {r.err[-300:]})")
    r = run(tmp, unproved, slots=[], args=prove[:4])
    check([p.get("edge") for p in r.plan] == [None, ["work-item", "mergeable", "prove"]] and not moves(r),
          f"a dry run proof prints no line and the Prove: step carries the edge ({r.plan}, {r.err[-300:]})")
    fired = {(m["machine"], m["from"], m["event"], m["to"]) for m in seen}
    check(seen and not [m for m in seen if m["result"] != "transition"] and fired <= picker,
          f"no run printed result=unmatched, and every fired machine, state and event is a picker row of the table "
          f"({sorted(fired - picker)}, {[m for m in seen if m['result'] != 'transition']})")
    path.unlink(missing_ok=True)
    r = run(tmp, implement, slots=[slot("dev1")], args=APPLY)
    check(r.rc == 0 and edges(r) == want and sorted(p.name for p in tmp.glob("*.prom")) == ["factory.prom"],
          f"without --transitions the lines print and no textfile is written ({sorted(tmp.glob('*.prom'))})")


def check_unmatched(tmp):
    path = tmp / "factory-unmatched.prom"

    def kinds():
        return {k: v for k, v in counted(path).items() if k.startswith("factory_unmatched_total")}

    def drop(kind):
        return f'factory_unmatched_total{{by="picker",kind="{kind}",machine="work-item"}}'

    def tick(world, slots=None, args=(*APPLY, "--transitions", str(path))):
        path.unlink(missing_ok=True)
        return run(tmp, world, slots=[slot("dev1")] if slots is None else slots, args=args,
                   wip=prom([("x", "1", "a"), ("x", "2", "b")]))

    live = {"acer-swift": herdr(dev1="w1:p1")}
    grammar = {"issues": {"o/r": [issue(20, 1)]}, "herdr": live, "work": {"acer-swift/dev1": 3},
               "comments": {"o/r#20": [claim(5, "dev1", "triage"), comment(6, "Triage: needs-decision " + "x" * 300)]}}
    valid = {**grammar, "comments": {"o/r#20": [claim(5, "dev1", "triage"), comment(6, "Triage: blocked")]}}
    pool = {"issues": {"o/r": [issue(20, 1, "agent:pool-bogus")]}}
    known = {"issues": {"o/r": [issue(20, 1, "agent:pool-pause")]}}
    dead = [claim(1, "dev1", "triage"), comment(2, "Triage: Ready"), claim(3, "dev2", "triage"),
            comment(4, "Triage: blocked")]
    swallowed = {"issues": {"o/r": [issue(20, 1)]}, "comments": {"o/r#20": dead}}
    fine = {**swallowed, "comments": {"o/r#20": [dead[0], comment(2, "Triage: wontfix"), *dead[2:]]}}
    for kind, bad, good, slots in [("closing_grammar", grammar, valid, None), ("unknown_pool_label", pool, known, []),
                                   ("swallowed_failed", swallowed, fine, [slot("dev1"), slot("dev2")])]:
        r = tick(bad, slots)
        got = kinds()
        check(r.rc == 0 and got.get(drop(kind)) == 1 and set(got) == {drop(k) for k in PICK.DROPS}
              and r.err.count(f"unmatched {kind}: 1 this tick, first o/r#") == 1,
              f"{kind} counts 1 on its input, beside a series for each other kind, and names its first example once "
              f"({got}, {r.err[-400:]})")
        r = tick(good, slots)
        check(r.rc == 0 and not kinds().get(drop(kind)) and f"unmatched {kind}:" not in r.err,
              f"{kind} counts 0 on the valid neighbour ({kinds()}, {r.err[-400:]})")
        r = tick(bad, slots, args=("--repo", "o/r", "--transitions", str(path)))
        check(r.rc == 0 and not path.exists() and f"unmatched {kind}: 1 this tick" in r.err,
              f"a dry run of {kind} names it on stderr and counts nothing ({r.err[-400:]})")
    r = tick({"issues": {"o/r": [issue(20, 1, "agent:pool-bogus"), issue(22, 1, "agent:pool-typo")]}}, [])
    check(r.rc == 0 and kinds().get(drop("unknown_pool_label")) == 2
          and r.err.count("unmatched unknown_pool_label: 2 this tick, first o/r#20") == 1,
          f"two items of one kind count 2 in one tick and name the first once ({kinds()}, {r.err[-400:]})")
    r = tick(grammar)
    line = next(x for x in r.err.splitlines() if "unmatched closing_grammar:" in x)
    check(len(line.split("@5: ", 1)[1]) == 202 and "x" * 300 not in line,
          f"the example is cut to 200 characters ({line!r})")
    path.write_text("factory_unmatched_total{by=\"picker\",kind=\"closing_grammar\",machine=\"work-item\"} 4\n")
    run(tmp, grammar, slots=[slot("dev1")], args=(*APPLY, "--transitions", str(path)))
    check(kinds().get(drop("closing_grammar")) == 5, f"a second tick adds to the file's count ({kinds()})")


LIGHT_SLOT = slot("dev1", ["light-review"])


def light_world(repo, files=("docs/x.md",), issues=()):
    name = repo.split("/")[1]
    return {"issues": {repo: [issue(20, 1, "agent:pool-running"), *issues]},
            "pulls": {repo: [pull(21, 2, ref=f"pool/{name}-20")]},
            "files": {f"{repo}#21": [f if isinstance(f, dict) else {"filename": f} for f in files]}}


def check_light_review(tmp):
    repo, skills = MERGE_REPO, "sammasak/skills"
    review = [("acer-swift-dev1", f"{repo}#21", "review")]
    r = run(tmp, light_world(repo, files=("docs/x.md", "README.md")), slots=[LIGHT_SLOT], args=("--repo", repo, "--apply"))
    check(r.rc == 0 and r.claims() == review
          and r.ghwrites()[:1] == [("POST", f"repos/{repo}/issues/21/comments", "body=Slot: acer-swift-dev1\nJob: review\nTask: nixos-config-20")]
          and [c[-1] for c in r.herdrwrites()] == [launch("dev1", repo, 20, 21, review=True)],
          f"a light-review slot claims the review of a prose-only nixos-config PR as Job: review "
          f"({r.claims()}, {r.ghwrites()}, {r.herdrwrites()}, {r.err[-300:]})")
    for files, what in [(("docs/x.md", "modules/homelab/x.nix"), "a .nix file beside the prose"),
                        (("docs/factory-states.md",), "docs/factory-states.md"),
                        (("docs/CLAUDE.md",), "a CLAUDE.md under docs/"),
                        (tuple(f"docs/{n}.md" for n in range(3000)), "3000 files, the most GitHub lists"),
                        (({"filename": "docs/x.md", "previous_filename": "modules/x.nix"},), "a .nix file renamed to prose"),
                        ((), "no file at all")]:
        r = run(tmp, light_world(repo, files=files), slots=[LIGHT_SLOT], args=("--repo", repo))
        check(r.rc == 0 and r.claims() == [],
              f"a light-review slot does not review a nixos-config PR with {what} ({r.claims()}, {r.err[-300:]})")
        r = run(tmp, light_world(repo, files=files), slots=[LIGHT_SLOT, slot("dev2")], args=("--repo", repo))
        check(r.rc == 0 and r.claims() == [("acer-swift-dev2", f"{repo}#21", "review")],
              f"a full slot beside it still reviews the PR with {what} ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, light_world(skills, files=("skills/x/run.sh",)), slots=[LIGHT_SLOT], args=("--repo", skills))
    check(r.rc == 0 and r.claims() == [("acer-swift-dev1", f"{skills}#21", "review")]
          and not [c for c in r.calls if "/files" in " ".join(c)],
          f"a light-review slot reviews a skills PR whatever its files, without reading them ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, light_world(repo), slots=[slot("dev1", ["implement"])], args=("--repo", repo))
    check(r.rc == 0 and r.claims() == [],
          f"a slot without light-review or review takes no review of a prose-only PR ({r.claims()}, {r.err[-300:]})")
    pattern = {name: next(n.value.args[0].value for n in ast.walk(ast.parse(pathlib.Path(path).read_text()))
                          if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == name)
               for name, path in (("NO_EVAL", EXE), ("PROSE", pathlib.Path(__file__).resolve().parent / "prove-pr.py"))}
    check(pattern["NO_EVAL"] == pattern["PROSE"],
          f"the picker's NO_EVAL is prove-pr's PROSE, the files whose proof evaluates no host ({pattern})")
    r = run(tmp, light_world("o/r"), slots=[LIGHT_SLOT])
    check(r.rc == 0 and r.claims() == [],
          f"nor a PR of another repo, prose or not ({r.claims()}, {r.err[-300:]})")
    world = {"issues": {repo: [issue(7, 1, "agent:pool-ready", "size:s", "risk:low"), issue(8, 1)]},
             "pulls": {repo: [pull(31, 2, ref="pool/nixos-config-30", body="Closes #30")]},
             "comments": {f"{repo}#31": reviewed(comment(1, f"Grade: 6/10 (head {HEAD[:7]})"))},
             "files": {f"{repo}#31": [{"filename": "docs/x.md"}]}}
    world["issues"][repo].append(issue(30, 1, "agent:pool-running"))
    r = run(tmp, world, slots=[LIGHT_SLOT], args=("--repo", repo))
    check(r.rc == 0 and r.claims() == [],
          f"a light-review slot takes no implement, triage or fix job, a prose PR's fix included ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, world, slots=[LIGHT_SLOT, slot("dev2")], args=("--repo", repo))
    check(r.rc == 0 and [j for _, _, j in r.claims()] in (["fix"], ["implement"], ["triage"]),
          f"which a full slot beside it does ({r.claims()}, {r.err[-300:]})")
    r = run(tmp, {**light_world(repo), "fail": {"gh": [f"repos/{repo}/pulls/21/files"]}}, slots=[LIGHT_SLOT],
            args=("--repo", repo))
    check(r.rc == 0 and r.claims() == [] and f"{repo}#21" in r.err
          and [c for c in r.calls if f"repos/{repo}/pulls/21/files" in " ".join(c)],
          f"a nixos-config PR whose files read fails is not reviewed by a light-review slot, and the pass goes on "
          f"({r.rc}, {r.claims()}, {r.err[-300:]})")
    r = run(tmp, light_world(repo), slots=[slot("dev2")], args=("--repo", repo))
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", f"{repo}#21", "review")]
          and not [c for c in r.calls if "/files" in " ".join(c)],
          f"with no light-review slot an ungraded PR's files are never read ({r.claims()}, "
          f"{[c for c in r.calls if '/files' in ' '.join(c)]})")


def check_records(tmp):
    world = {"issues": {"o/r": [issue(20, 1, "agent:pool-running")]}, "pulls": {"o/r": [pull(21, 2)]},
             "comments": {"o/r#20": [claim(1, "dev1", "implement"), comment(2, f"Done: PR #21 (head {HEAD})")]},
             "records": {"o/r#21": [[3, "acer-swift-dev1"]], "o/r#99": [[5, "acer-swift-dev2"]],
                         "o/gone#7": [[6, "acer-swift-dev2"]]}}
    r = run(tmp, world, slots=[slot("dev1"), slot("dev2")], args=APPLY)
    got = json.loads((tmp / "reviews.json").read_text())
    check(r.rc == 0 and r.claims() == [("acer-swift-dev2", "o/r#21", "review")]
          and got == {"o/r#21": [[3, "acer-swift-dev1"], [4242, "acer-swift-dev2", HEAD]], "o/gone#7": [[6, "acer-swift-dev2"]]},
          f"a review claim the picker posts is recorded with its comment id, slot and head, a closed PR's record of a read repo "
          f"is pruned and an unread repo's kept ({r.rc}, {r.claims()}, {got}, {r.err[-300:]})")
    r = run(tmp, {**world, "records": None}, slots=[slot("dev2")], args=APPLY)
    got = json.loads((tmp / "reviews.json").read_text())
    check(r.rc == 0 and got == {"o/r#21": [[4242, "acer-swift-dev2", HEAD]]},
          f"a missing records file is started by the first recorded review claim ({r.rc}, {got}, {r.err[-300:]})")
    r = run(tmp, {**world, "records": "{not json"}, slots=[slot("dev2")], args=APPLY)
    got = json.loads((tmp / "reviews.json").read_text())
    check(r.rc == 0 and "unreadable" in r.err and got == {"o/r#21": [[4242, "acer-swift-dev2", HEAD]]},
          f"a corrupt records file is logged, counts nothing and is replaced by the next recorded claim ({r.rc}, {got}, "
          f"{r.err[-300:]})")
    r = run(tmp, {**world, "records": {"o/r#21": [[k, "acer-swift-dev1"] for k in range(30)]}}, slots=[slot("dev2")],
            args=APPLY)
    got = json.loads((tmp / "reviews.json").read_text())
    check(r.rc == 0 and len(got["o/r#21"]) == 20 and got["o/r#21"][-1] == [4242, "acer-swift-dev2", HEAD],
          f"each PR keeps its last 20 records ({r.rc}, {len(got.get('o/r#21', []))}, {r.err[-300:]})")
    r = run(tmp, {**world, "records": {}}, slots=[slot("dev2")], args=("--repo", "o/r"))
    check(r.rc == 0 and json.loads((tmp / "reviews.json").read_text()) == {},
          f"a dry run records nothing ({r.rc}, {r.err[-300:]})")


def keyed(r, at="2026-12-22T10:00:00Z", n=0):
    return {**r, "updated_at": at, "comments": n}


def reads(r):
    m = re.search(r" gh calls this pass, (\d+) comment reads$", r.err.splitlines()[-1] if r.err else "")
    return int(m.group(1)) if m else None


def check_comments_cache(tmp):
    d, cache = tmp, tmp / "comments.json"
    cache.unlink(missing_ok=True)
    base = {"issues": {"o/r": [keyed(issue(20, 1, "agent:pool-ready")), keyed(issue(22, 1), n=1)]},
            "pulls": {"o/r": [keyed(pull(21, 2, body="Closes #22"))]},
            "comments": {"o/r#22": [comment(3, "Triaged")]}, "herdr": {"acer-swift": herdr(pi1="w1:p2")}}
    none = run(d, base, slots=[slot("dev1"), slot("pi1")])
    first = run(d, base, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    second = run(d, base, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(first.rc == second.rc == 0 and reads(first) == 3 and reads(second) == 0 and first.plan == second.plan
          and first.plan and none.plan == first.plan and len(none.comment_reads()) == 3,
          f"a second pass over an unchanged world reads no comments and plans the same ({reads(first)}, "
          f"{reads(second)}, {first.plan}, {second.plan}, {second.err[-300:]})")
    check(sorted(json.loads(cache.read_text())) == ["o/r#20", "o/r#21", "o/r#22"] and not list(d.glob("*.tmp")),
          f"the cache holds each listed item and no .tmp is left ({cache.read_text()[:300]})")
    moved = {**base, "pulls": {"o/r": [keyed(pull(21, 2, body="Closes #22"), at="2026-12-22T11:00:00Z", n=1)]},
             "comments": {**base["comments"], "o/r#21": [claim(1, "pi1", "review")]}}
    r = run(d, moved, slots=[slot("dev1"), slot("pi1")])
    check(r.rc == 0 and len(r.comment_reads()) == 1 and r.comment_reads()[0][-1].startswith("repos/o/r/issues/21/")
          and r.claims() == [("acer-swift-dev1", "o/r#22", "triage")]
          and first.claims() == [("acer-swift-dev1", "o/r#21", "review")],
          f"an item with a newer updated_at is read again and its new claim counts ({r.comment_reads()}, {r.claims()})")
    counted = {**base, "issues": {"o/r": [keyed(issue(20, 1, "agent:pool-ready")), keyed(issue(22, 1), n=0)]},
               "comments": {}}
    r = run(d, counted, slots=[slot("dev1"), slot("pi1")])
    check(r.rc == 0 and len(r.comment_reads()) == 1 and r.comment_reads()[0][-1].startswith("repos/o/r/issues/22/"),
          f"an item with the same updated_at and another comments count is read again ({r.comment_reads()})")
    bare = {**base, "issues": {"o/r": [issue(20, 1, "agent:pool-ready"), keyed(issue(22, 1), n=1)]}}
    for _ in range(2):
        r = run(d, bare, slots=[slot("dev1"), slot("pi1")], args=APPLY)
        check(r.rc == 0 and reads(r) == 1,
              f"an item without updated_at is read on every pass ({reads(r)}, {r.err[-300:]})")
    for what, text in [("garbage", "garbage"), ("the wrong shape", json.dumps({"o/r#20": [["x", 0], [[1, "b"]]]})),
                       ("over the size cap", json.dumps({"o/r#20": [["2026-12-22T10:00:00Z", 0], []],
                                                         "pad": [["", 0], [[1, " " * (16 << 20), NOW]]]}))]:
        cache.write_text(text)
        r = run(d, base, slots=[slot("dev1"), slot("pi1")], args=APPLY)
        check(r.rc == first.rc and r.plan == first.plan and reads(r) == 3 and "every comment is read" in r.err
              and sorted(json.loads(cache.read_text())) == ["o/r#20", "o/r#21", "o/r#22"],
              f"a cache file holding {what} reads every item, plans the same and is rewritten as valid JSON "
              f"({reads(r)}, {r.err[-300:]})")
    gone = {**base, "issues": {"o/r": [keyed(issue(22, 1), n=1)]}}
    r = run(d, gone, slots=[slot("dev1"), slot("pi1")], args=APPLY)
    check(r.rc == 0 and reads(r) == 0 and sorted(json.loads(cache.read_text())) == ["o/r#21", "o/r#22"]
          and not list(d.glob("*.tmp")), f"an item no longer listed leaves the cache ({cache.read_text()[:300]})")
    cache.unlink()
    both = ("--repo", "o/r", "--repo", "o/s", "--apply")
    pair = {"issues": {"o/r": [keyed(issue(40, 1))], "o/s": [keyed(issue(41, 1))]}}
    r = run(d, pair, slots=[slot("dev1")], args=both)
    check(r.rc == 0 and reads(r) == 2 and sorted(json.loads(cache.read_text())) == ["o/r#40", "o/s#41"],
          f"an --apply pass over two repos caches both ({reads(r)}, {cache.read_text()[:300]})")
    later = {"issues": {"o/r": [keyed(issue(40, 1), at="2026-12-22T11:00:00Z")], "o/s": [keyed(issue(41, 1))]}}
    r = run(d, {**later, "fail": {"gh": ["repos/o/s/issues?state=open"]}}, slots=[slot("dev1")], args=both)
    kept = json.loads(cache.read_text())
    check(r.rc == 0 and reads(r) == 1 and sorted(kept) == ["o/r#40", "o/s#41"]
          and kept["o/r#40"][0] == ["2026-12-22T11:00:00Z", 0],
          f"a repo whose read failed keeps its cached entries and the other repo is rewritten ({reads(r)}, {kept})")
    r = run(d, later, slots=[slot("dev1")], args=both)
    check(r.rc == 0 and reads(r) == 0, f"the kept entries of a repo serve its next pass ({reads(r)}, {r.err[-300:]})")
    cache.unlink()
    r = run(d, base, slots=[slot("dev1"), slot("pi1")], args=("--repo", "o/r", "--dry-run"))
    check(r.rc == 0 and reads(r) == 3 and not cache.exists(), f"a dry run writes no cache ({r.err[-300:]})")
    done = [claim(5, "dev1", "implement"), comment(6, "Done: acer-swift-dev1\nNext: review")]
    closed = {"issues": {"o/r": [keyed(issue(20, 1, state="closed"), n=2), keyed(issue(30, 2))]},
              "comments": {"o/r#20": done}, "work": {"acer-swift/dev1": 2}}
    one = run(d, closed, slots=[slot("dev1")], args=APPLY)
    two = run(d, closed, slots=[slot("dev1")], args=APPLY)
    check(one.rc == two.rc == 0 and reads(one) == 3 and reads(two) == 0 and one.units() == two.units() == FREE
          and "o/r#20" in json.loads(cache.read_text()),
          f"a closed item with an unchanged key is not read again by read_ended ({reads(one)}, {reads(two)}, "
          f"{two.units()}, {two.err[-300:]})")


def check_unit(tmp, path, github_hosts):
    argv = shlex.split(pathlib.Path(path).read_text())
    check("--apply" in argv and "--dry-run" not in argv, f"lenovo's ExecStart passes --apply and no --dry-run ({argv})")
    check([a for k, a in enumerate(argv) if k and argv[k - 1] == "--repo"]
          == ["sammasak/herman", "sammasak/nixos-config", "sammasak/skills"],
          f"the unit applies to herman first, then nixos-config and skills ({argv})")
    check(argv[argv.index("--night") + 1] == NIGHT, f"the unit's night is the fleet's {NIGHT} ({argv})")
    slots = json.loads(pathlib.Path(argv[argv.index("--slots") + 1]).read_text())
    check(all(s["host"] in github_hosts for s in slots),
          f"every slot's host holds its own GitHub token ({github_hosts}): a slot that reaches GitHub through acer's "
          f"github-egress, unreachable on 26 Dec, cannot fetch, push or post its Done: ({slots})")
    win = {"days": [1, 2, 3, 4, 5], "wake": "08:30", "off": "21:00"}
    night = {"days": [1, 2, 3, 4, 5, 6, 7], "wake": "21:00", "off": "08:30"}
    weekend = {"days": [6, 7], "wake": "11:00", "off": "21:00"}
    want = [{**slot(d, ["light-review"] if h == "asus-b460m" else ["implement", "review", "fix"], host=h), "window": w}
            for h, w, ds in (("acer-swift", None, ("dev1", "dev2")), ("asus-b460m", [win], ("dev1",)),
                             ("lenovo-21CB001PMX", night, ("dev1", "dev2")),
                             ("msi-ms7758", [win, weekend], ("dev1", "dev2"))) for d in ds]
    key = lambda s: (s["host"], s["slot"])
    check(sorted(slots, key=key) == want,
          f"the unit's slots are dev1 and dev2 on acer around the clock, on msi inside its power window (weekdays, and "
          f"Saturday and Sunday from 11:00) and on lenovo "
          f"in the fleet's night, implement, review and fix, and asus's dev1 alone inside its window, light-review "
          f"alone (#2624), no Pi slot ({slots})")
    check({"black-pi=black-pi,msi-ms7758", f"lenovo={LOCAL}", "acer-swift=acer-swift"}
          <= {a for k, a in enumerate(argv) if k and argv[k - 1] == "--deploy-nodes"},
          f"the unit names each host's node and black-pi's builder msi as the nodes its deploy needs up ({argv})")
    windows = [a for k, a in enumerate(argv) if k and argv[k - 1] == "--deploy-window"]
    check({"acer-swift=*-*-* 09..19:00/15", "lenovo=*-*-* 09..19:07/15", "black-pi=*-*-* 09..19:02/15"} <= set(windows)
          and len([w for w in windows if w.startswith("black-pi=")]) == 2,
          f"the unit names each host's deploy timer hours and black-pi's builder window as the windows it deploys in "
          f"({argv})")
    check(argv[argv.index("--prometheus") + 1].startswith("http://"), f"the unit passes --prometheus ({argv})")
    argv[argv.index("--prometheus") + 1] = PROM
    argv[argv.index("--wip-file") + 1] = str(tmp / "factory.prom")
    check("--transitions" in argv and argv[argv.index("--transitions") + 1].startswith("/var/lib/herdr-metrics/"),
          f"the unit counts its transitions into a textfile node-exporter serves ({argv})")
    argv[argv.index("--transitions") + 1] = str(tmp / "unit-transitions.prom")
    check("--stamp" in argv and argv[argv.index("--stamp") + 1] == "/var/lib/herdr-metrics/factory-pick.prom",
          f"the unit stamps the textfile FactoryPickStale and FactoryPickPastDeadline read ({argv})")
    argv[argv.index("--stamp") + 1] = str(tmp / "factory-pick.prom")
    check("--plan-file" in argv and argv[argv.index("--plan-file") + 1] == "/var/lib/claude-plan-metrics/claude-plan.prom",
          f"the unit reads usage-reset-pages' Claude plan textfile for the weekly pace ({argv})")
    argv[argv.index("--plan-file") + 1] = str(tmp / "unit-claude-plan.prom")
    hooks = json.loads(pathlib.Path(argv[argv.index("--hooks") + 1]).read_text()) if "--hooks" in argv else None
    check(hooks == [{"machine": "work-item", "from": "mergeable", "to": to, "unit": "factory-hook-merged@.service"}
                    for to in ("merged_not_live", "completed")],
          f"the unit starts factory-hook-merged@ on each picker merge, to merged_not_live or completed ({hooks})")
    argv += ["--now", NOW]
    hosts = sorted({s["host"] for s in slots})
    world = {"issues": {"sammasak/herman": [issue(5, 1), issue(6, 2, "agent:pool-ready"), issue(7, 3, "agent:pool-ready")],
                        "sammasak/nixos-config": [issue(4, 1, "agent:pool-ready")]},
             "herdr": {h: herdr() for h in hosts}, "work": {f"{s['host']}/{s['slot']}": 0 for s in slots}}
    r = run(tmp, world, argv=argv)
    got = {item: sid for sid, item, _ in r.claims()[:2]}
    check(r.rc == 0 and sorted(got) == ["sammasak/herman#6", "sammasak/herman#7"] and len(r.claims()) == 3
          and r.claims()[2][1] == "sammasak/nixos-config#4" and {job for _, _, job in r.claims()} == {"implement"}
          and len({sid for sid, _, _ in r.claims()}) == 3,
          f"the unit's own command implements herman's two ready issues before the older nixos-config one, on three of "
          f"its four slots (msi inside its window), and triages nothing ({r.rc}, {r.claims()}, {r.mutations()}, "
          f"{r.err[-300:]})")
    world = {"issues": {"sammasak/nixos-config": [issue(8, 1, "agent:pool-running")]},
             "pulls": {"sammasak/nixos-config": [pull(9, 2, ref="pool/nixos-config-8")]},
             "comments": {"sammasak/nixos-config#8": [claim(1, "dev1", "implement"),
                                                      comment(2, f"Done: PR #9 (head {HEAD})")]},
             "herdr": {h: herdr() for h in hosts},
             "work": {f"{s['host']}/{s['slot']}": 0 for s in slots}}
    r = run(tmp, world, argv=argv)
    launches = [p for p in r.plan if p.get("do") == "launch"]
    check(r.rc == 0 and len(r.claims()) == 1 and r.claims()[0][1:] == ("sammasak/nixos-config#9", "review")
          and r.claims()[0][0] != "acer-swift-dev1" and len(launches) == 1
          and "exec worker-start --review \\$argv[1] \\$argv[2] -- claude" in launches[0]["command"]
          and launches[0]["command"].endswith(" bash sammasak/nixos-config 8"),
          f"the unit's own command hands a Done: PR to a slot other than its author's, launched with the review prompt "
          f"on the linked issue ({r.rc}, {r.claims()}, {launches}, {r.err[-300:]})")
    world = {"issues": {"sammasak/nixos-config": [issue(8, 1, "agent:pool-running")]},
             "pulls": {"sammasak/nixos-config": [pull(9, 2, ref="pool/nixos-config-8")]},
             "comments": {"sammasak/nixos-config#8": [claim(1, "dev1", "implement"),
                                                      comment(2, f"Done: PR #9 (head {HEAD})")],
                          "sammasak/nixos-config#9": [claim(3, "pi2", "review"),
                                                      comment(4, f"Review\nGrade: 8/10 (head {HEAD})\nEvidence: x"),
                                                      comment(5, "Done: acer-swift-pi2\nNext: review")]},
             "herdr": {h: herdr() for h in hosts},
             "work": {f"{s['host']}/{s['slot']}": 0 for s in slots}}
    r = run(tmp, world, argv=argv)
    launches = [p for p in r.plan if p.get("do") == "launch"]
    check(r.rc == 0 and [c[1:] for c in r.claims()] == [("sammasak/nixos-config#9", "fix")] and len(launches) == 1
          and "--review" not in launches[0]["command"] and launches[0]["command"].endswith(" bash sammasak/nixos-config 8"),
          f"the unit's own command hands a PR graded 8/10 inside a review claim to a slot as a fix, launched on the "
          f"linked issue ({r.rc}, {r.claims()}, {launches}, {r.err[-300:]})")
    check([a for k, a in enumerate(argv) if k and argv[k - 1] == "--prove"] == ["acer-swift"],
          f"the unit proves on acer alone ({argv})")
    world["comments"]["sammasak/nixos-config#9"][1] = comment(4, f"Review\nGrade: 9/10 (head {HEAD})\nEvidence: x")
    r = run(tmp, world, argv=argv)
    launches = [p for p in r.plan if p.get("do") == "launch"]
    check(r.rc == 0 and r.claims() == [("acer-swift-prove", "sammasak/nixos-config#9", "prove")] and len(launches) == 1
          and launches[0]["host"] == "acer-swift" and launches[0]["command"].startswith("bash -c ")
          and launches[0]["command"].endswith(f"' nixos-config 9 'Prove-retry: acer-swift (head {HEAD})\\nMain: {MAIN}'"),
          f"the unit's own command starts the proof of a PR graded 9/10 on acer ({r.rc}, {r.claims()}, {launches}, "
          f"{r.err[-300:]})")
    check(argv[argv.index("--reviews") + 1] == "%S/factory-pick/reviews.json",
          f"the unit keeps its review records in its own StateDirectory on lenovo, out of every guest's reach ({argv})")
    argv[argv.index("--reviews") + 1] = str(tmp / "unit-reviews.json")
    (tmp / "unit-reviews.json").write_text(json.dumps({f"{MERGE_REPO}#21": [[10, "acer-swift-dev2", HEAD]]}))
    world = {**ready(comments=[*reviewed(comment(1, EVIDENCED), "dev2"),
                               comment(90, f"Prove: acer-swift (head {HEAD})\nMain: {MAIN}")]),
             "herdr": {h: herdr() for h in hosts}, "work": {f"{s['host']}/{s['slot']}": 0 for s in slots}}
    r = run(tmp, world, argv=argv)
    check(r.rc == 0 and "--merge" in argv and r.merges() == [
              ["pr", "merge", "21", "-R", MERGE_REPO, "--squash", "--match-head-commit", HEAD]],
          f"the unit passes --merge since rule 2 names the picker, so it merges a PR ready to merge ({r.rc}, "
          f"{r.merges()}, {r.err[-300:]})")

def main():
    global EXE, PROM
    p = argparse.ArgumentParser()
    p.add_argument("exe")
    p.add_argument("--unit", help="a file holding lenovo's factory-pick ExecStart")
    p.add_argument("--github-hosts", default="", help="comma-separated hosts whose slots hold their own GitHub token")
    p.add_argument("--skills", help="the skills repository")
    p.add_argument("--waits", help="JSON: the unit's TimeoutStartSec and the Free units' start and stop timeouts")
    a = p.parse_args()
    EXE = a.exe
    os.environ["TZ"] = "UTC"
    time.tzset()
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        (tmp / "bin").mkdir()
        Prometheus.world = str(tmp / "world.json")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Prometheus)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        PROM = f"http://127.0.0.1:{server.server_port}"
        for tool in TOOLS:
            f = tmp / "bin" / tool
            f.write_text(f"#!{sys.executable} -IS\nTOOL = {tool!r}\nLOCAL = {socket.gethostname()!r}\n" + FAKE)
            f.chmod(0o755)
        for test in (check_modes, check_claims, check_selection, check_stops, check_links, check_unlinked, check_two_ticks,
                     check_own_pr, check_review_while_author_busy, check_review_first, check_grades, check_grade_authors, check_bound, check_null_author, check_work, check_third_party, check_busy, check_close, check_wip, check_plan, check_window, check_local_herdr, check_herdr_agent, check_failures,
                     check_machines, check_free, check_deadline, check_timeout, check_fix_done, check_prove, check_interrupt, check_merge,
                     check_transitions, check_unmatched, check_records, check_light_review, check_comments_cache):
            test(tmp)
        if a.unit:
            check_unit(tmp, a.unit, a.github_hosts.split(","))
        if a.waits:
            check_waits(tmp, a.waits)
        if a.skills:
            check_contract(tmp, a.skills)
        else:
            print("SKIP check_contract: no --skills SKILLS_REPO given")
    finish()


if __name__ == "__main__":
    main()
