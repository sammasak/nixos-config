"""worker-task-pane puts each slot's one live task on the pane that runs its guest, and nothing it cannot read safely.

test-worker-task-pane.py PROGRAM: seeds slot homes (one task, two live tasks, a done task only, odd task.json files,
a missing HANDOFF, Claude and Pi transcripts), runs PROGRAM collect on them, then PROGRAM report against a fake herdr
on PATH that records its argv, and asserts the exact report-metadata calls, the logged skips and the exit codes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROGRAM = sys.argv[1]
failures = 0
GUEST_HOME = "/home/lukas"
S1 = "aaaaaaaa-1111-4111-8111-111111111111"
S5 = "dddddddd-5555-4555-8555-555555555555"
X5 = "eeeeeeee-5555-4555-8555-555555555555"
P14 = "01a1df1e-401c-77b1-97e1-61d7d62b50db"
OLD = "bbbbbbbb-2222-4222-8222-222222222222"
HEAD1 = "0123456789abcdef0123456789abcdef01234567"

FAKE = """#!{python}
import json, os, sys
d = os.environ["FAKE_HERDR"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.jsonl"), "a") as f:
    f.write(json.dumps(args) + "\\n")
canned = json.load(open(os.path.join(d, "canned.json")))
if any(args[:len(p)] == p for p in canned["fail"]):
    print("boom", file=sys.stderr)
    sys.exit(3)
if args[:2] == ["pane", "list"]:
    print(json.dumps({{"result": {{"type": "pane_list", canned.get("panes_key", "panes"): canned["panes"]}}}}))
elif args[:2] == ["pane", "process-info"]:
    pane = args[args.index("--pane") + 1]
    if pane not in canned["procs"]:
        sys.exit(1)
    print(json.dumps({{"result": {{"type": "pane_process_info",
                                   "process_info": {{"pane_id": pane, "foreground_processes": canned["procs"][pane]}}}}}}))
elif args[1:2] == ["report-metadata"]:
    print(json.dumps({{"result": {{"type": "ok"}}}}))
else:
    sys.exit(2)
"""


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def task(work: Path, tid: str, issue: object, state: str = "working", session: str | None = None,
         harness: str = "claude", branch: str | None = None) -> Path:
    d = work / tid
    d.mkdir(parents=True)
    (d / "task.json").write_text(json.dumps({
        "schema": 1, "id": tid, "repo": "sammasak/nixos-config", "issue": issue, "branch": branch or f"pool/{tid}",
        "base": "0" * 40, "pr": None, "check": "true", "harness": harness, "session": session,
        "host": "acer-swift", "slot": work.parent.parent.name, "state": state, "paused_reason": None,
    }))
    return d


def handoff(d: Path, tid: str, issue: int, head: str, before: int = 1) -> None:
    pad = "".join(f"line {i}\n" for i in range(before - 1))
    (d / "HANDOFF.md").write_text(
        f"# {tid}\n{pad}Issue: sammasak/nixos-config#{issue}  Branch: pool/{tid}  Head: {head}  Pushed: yes\n## Done\n")


def transcript(home: Path, tid: str, name: str, age: int, harness: str = "claude") -> Path:
    slug = f"{GUEST_HOME}/work/{tid}/repo".replace("/", "-")
    d = home / (f".claude/projects/{slug}" if harness == "claude" else f".pi/agent/sessions/-{slug}--")
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text("{}\n")
    os.utime(f, (time.time() - age, time.time() - age))
    return f


def guest(slot: str, user: str = "lukas") -> list[dict[str, object]]:
    argv = ["claude", "shell", f"{user}@{slot}", "/run/current-system/sw/bin/fish", "-l", "-c", "claude"]
    return [{"name": "machinectl", "argv": argv, "cmdline": " ".join(argv), "pid": 100}]


def host_claude() -> list[dict[str, object]]:
    return [{"name": "claude", "argv": ["claude"], "cmdline": "claude", "pid": 200}]


def run(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([PROGRAM, *args], capture_output=True, text=True, env=env, check=False, timeout=60)
    except subprocess.TimeoutExpired:
        check(False, f"{args[0]} finishes within 60 s (a FIFO must not block it)")
        sys.exit(1)


def meta(pane: str, title: str, tail: list[str], **tokens: str) -> list[list[str]]:
    on_pane = ["pane", "report-metadata", pane, "--source", "worker-task", "--title", title]
    on_space = ["workspace", "report-metadata", pane.split(":")[0], "--source", "worker-task"]
    for name in ("issue", "branch", "session", "handoff"):
        on_pane += ["--token", f"{name}={tokens[name]}"]
        on_space += ["--token", f"{'task' if name == 'branch' else name}={tokens[name]}"]
    return [on_pane + tail, on_space + tail]


def calls_of(fake: Path) -> list[list[str]]:
    return [json.loads(line) for line in (fake / "calls.jsonl").read_text().splitlines()]


with tempfile.TemporaryDirectory() as t:
    root = Path(t)
    state, out, fake = root / "workers", root / "run", root / "fake"
    out.mkdir()
    fake.mkdir()
    slots = [f"dev{i}" for i in range(1, 16)]
    homes = {s: state / s / "home" for s in slots}
    w = {s: h / "work" for s, h in homes.items()}
    for d in w.values():
        d.mkdir(parents=True)

    handoff(task(w["dev1"], "t1", 1688, session=S1), "t1", 1688, HEAD1)
    (w["dev1"] / "notes.txt").write_text("not a task\n")
    transcript(homes["dev1"], "t1", f"{S1}.jsonl", 60)
    transcript(homes["dev1"], "t1", f"{OLD}.jsonl", 600)
    transcript(homes["dev1"], "t1", "cccccccc-0000-4000-8000-000000000000.txt", 1)
    planted = transcript(root / "elsewhere", "t1", f"{X5}.jsonl", 0)
    link = homes["dev1"] / ".claude/projects" / f"{GUEST_HOME}/work/t1/repo".replace("/", "-") / f"{X5}.jsonl"
    link.symlink_to(planted)
    os.utime(link, (time.time(), time.time()), follow_symlinks=False)
    task(w["dev2"], "t2a", 21)
    task(w["dev2"], "t2b", 22, state="paused")
    task(w["dev3"], "t3", 3, state="done")
    elsewhere = task(root / "elsewhere" / "x" / "work", "t4", 4).joinpath("task.json")
    (w["dev4"] / "t4").mkdir()
    (w["dev4"] / "t4" / "task.json").symlink_to(elsewhere)
    task(w["dev5"], "t5", 5, session=S5)
    transcript(homes["dev5"], "t5", f"{S5}.jsonl", 600)
    transcript(homes["dev5"], "t5", f"{X5}.jsonl", 60)
    handoff(task(w["dev6"], "t6", 6), "t6", 6, HEAD1, before=6)
    task(w["dev7"], "t7", 7)
    (w["dev8"] / "t8").mkdir()
    (w["dev8"] / "t8" / "task.json").write_text("[" * 60000)
    task(w["dev9"], "t9a", 9)
    (w["dev9"] / "t9b").symlink_to(elsewhere.parent)
    (w["dev10"] / "t10").mkdir()
    os.mkfifo(w["dev10"] / "t10" / "task.json")
    (w["dev11"] / "t11").mkdir()
    os.mkfifo(w["dev11"] / "t11" / "task.json")
    writer = os.open(w["dev11"] / "t11" / "task.json", os.O_RDWR)
    os.write(writer, json.dumps({"issue": 11, "branch": "pool/t11", "state": "working", "session": None}).encode())
    task(w["dev12"], "t12", 12, branch="pool/other")
    task(w["dev13"], "t13", True)
    task(w["dev14"], "t14", 14, harness="pi")
    transcript(homes["dev14"], "t14", f"2026-11-15T12-11-04-094Z_{P14}.jsonl", 60, harness="pi")
    transcript(homes["dev14"], "t14", f"2026-11-14T10-00-00-000Z_{OLD}.jsonl", 6000, harness="pi")
    task(w["dev15"], "t15", 15, session=S5)

    env = {**os.environ, "PATH": f"{fake}:{os.environ.get('PATH', '')}", "FAKE_HERDR": str(fake)}
    c = run("collect", str(state), str(out), GUEST_HOME, *slots, env=env)
    os.close(writer)
    check(c.returncode == 0, f"collect exits 0 ({c.returncode}: {c.stderr.strip()[-300:]})")
    summary = {s: json.loads((out / f"{s}.json").read_text()) for s in slots}
    check(all((out / f"{s}.json").stat().st_mode & 0o777 == 0o644 for s in slots), "summaries are 0644")
    check(summary["dev1"] == {"slot": "dev1", "unknown": [], "tasks": [
        {"id": "t1", "issue": 1688, "branch": "pool/t1", "session": S1, "observed": S1, "head": "0123456"}]},
        f"one task, its newest regular transcript and its HANDOFF head: {summary['dev1']}")
    check([x["id"] for x in summary["dev2"]["tasks"]] == ["t2a", "t2b"], "both live tasks of dev2 are listed")
    check(summary["dev3"]["tasks"] == [] and summary["dev3"]["unknown"] == [], "a done task is not live")
    for s, tid, why in (("dev4", "t4", "a symlinked task.json, never followed"),
                        ("dev8", "t8", "a task.json nested past the recursion limit"),
                        ("dev10", "t10", "a FIFO task.json with no writer, not waited on"),
                        ("dev11", "t11", "a FIFO task.json holding a valid task"),
                        ("dev12", "t12", "a branch other than pool/<id>"),
                        ("dev13", "t13", "an issue that is true, not an integer")):
        check(summary[s] == {"slot": s, "tasks": [], "unknown": [tid]}, f"unknown: {why}: {summary[s]}")
    check(summary["dev9"]["unknown"] == ["t9b"] and len(summary["dev9"]["tasks"]) == 1,
          f"a symlinked task dir is unknown, not skipped: {summary['dev9']}")
    check(summary["dev5"]["tasks"][0]["head"] == "none", "a missing HANDOFF is none")
    check(summary["dev5"]["tasks"][0]["observed"] == X5, "the newest transcript is the observed session")
    check(summary["dev6"]["tasks"][0]["head"] == "unknown", "a Head line below the header is not the header")
    check(summary["dev14"]["tasks"][0]["observed"] == P14, "Pi's newest session file names the session")
    check(summary["dev15"]["tasks"][0]["observed"] is None, "no transcript observes no session")

    (fake / "herdr").write_text(FAKE.format(python=sys.executable))
    (fake / "herdr").chmod(0o755)
    panes = {
        "w1:p1": host_claude(), "w2:p1": [{"name": "fish", "argv": ["fish"]}], "w3:p1": guest("dev1"),
        "w4:p1": host_claude(), "w5:p1": guest("dev2"), "w6:p1": guest("dev3"), "w7:p1": guest("dev4"),
        "w8:p1": guest("dev5"), "w9:p1": guest("dev7"), "w10:p1": guest("dev7"), "w11:p1": guest("dev8"),
        "w12:p1": guest("dev9"), "w13:p1": guest("dev14"), "w14:p1": guest("dev15"),
        "w16:p1": guest("dev2", user="root"),
        "w17:p1": [{"name": "ssh", "argv": ["ssh", "shell", "lukas@dev2"]}],
    }
    canned = {
        "fail": [["pane", "report-metadata", "w11:p1"]],
        "procs": panes,
        "panes": [{"pane_id": p, "workspace_id": p.split(":")[0], "agent": "claude"} for p in panes]
        + [{"pane_id": "w15:p1", "workspace_id": "w15"}, {"workspace_id": "w18", "agent": "claude"}],
    }
    (fake / "canned.json").write_text(json.dumps(canned))
    before = int(time.time())
    r = run("report", str(out), "lukas", *slots, "dev0", env=env)
    after = int(time.time())
    check(r.returncode == 0, f"report exits 0 when only some slots fail ({r.returncode}: {r.stderr.strip()[-300:]})")
    calls = calls_of(fake)
    reports = [c for c in calls if c[1:2] == ["report-metadata"]]
    seqs = {c[c.index("--seq") + 1] for c in reports}
    check(len(seqs) == 1 and before <= int(next(iter(seqs), "0")) <= after, f"--seq is the run's unix seconds: {seqs}")
    tail = ["--seq", next(iter(seqs), "0"), "--ttl-ms", "180000"]
    two = {"issue": "conflict", "branch": "2-panes", "session": "?", "handoff": "?"}
    want = (
        meta("w3:p1", "t1 #1688", tail, issue="#1688", branch="pool/t1", session="aaaaaaaa", handoff="0123456")
        + meta("w5:p1", "conflict t2a t2b", tail, issue="conflict", branch="t2a,t2b", session="?", handoff="?")
        + meta("w7:p1", "t4 unknown", tail, issue="unknown", branch="unknown", session="?", handoff="?")
        + meta("w8:p1", "t5 #5", tail, issue="#5", branch="pool/t5", session="eeeeeeee≠task", handoff="none")
        + meta("w9:p1", "conflict dev7 on 2 panes", tail, **two)
        + meta("w10:p1", "conflict dev7 on 2 panes", tail, **two)
        + meta("w11:p1", "t8 unknown", tail, issue="unknown", branch="unknown", session="?", handoff="?")[:1]
        + meta("w12:p1", "conflict t9a t9b", tail, issue="conflict", branch="t9a,t9b", session="?", handoff="?")
        + meta("w13:p1", "t14 #14", tail, issue="#14", branch="pool/t14", session="01a1df1e", handoff="none")
        + meta("w14:p1", "t15 #15", tail, issue="#15", branch="pool/t15", session="none≠task", handoff="none")
    )
    check(reports == want, "the exact report-metadata calls:\n  " + "\n  ".join(map(" ".join, reports)))
    asked = [c[3] for c in calls if c[:2] == ["pane", "process-info"]]
    check(sorted(asked) == sorted([*panes, "w15:p1"]), f"process-info only for listed pane ids: {asked}")
    for line in ("process-info of w15:p1 unreadable", "dev3: no live task, skipped",
                 "dev6: no pane runs machinectl shell lukas@dev6, skipped", "dev8: report failed",
                 "dev0: no summary"):
        check(f"worker-task-pane: {line}" in r.stderr, f"logged: {line}")

    for name, change in (("an unreachable server", {"fail": [["pane", "list"]]}),
                         ("a renamed pane list field", {"panes_key": "items"}),
                         ("every slot's report failing", {"fail": [["pane", "report-metadata"]]})):
        (fake / "calls.jsonl").unlink()
        (fake / "canned.json").write_text(json.dumps({**canned, **change}))
        r = run("report", str(out), "lukas", *slots, env=env)
        check(r.returncode == 1, f"report exits 1 on {name} ({r.returncode})")
    check(calls_of(fake)[0] == ["pane", "list"], "the pane list comes first")

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
