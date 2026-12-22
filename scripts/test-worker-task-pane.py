"""worker-task-pane puts each slot's one live task on its Herdr pane, and nothing it cannot read safely.

test-worker-task-pane.py PROGRAM: seeds slot homes (one task, two live tasks, a done task only, a symlinked
task.json, a missing HANDOFF), runs PROGRAM collect on them, then PROGRAM report against a fake herdr on PATH
that records its argv, and asserts the exact report-metadata calls and the logged skips.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROGRAM = sys.argv[1]
failures = 0
S1 = "aaaaaaaa-1111-4111-8111-111111111111"
S5 = "dddddddd-5555-4555-8555-555555555555"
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
if args[:2] == ["workspace", "list"]:
    print(json.dumps({{"result": {{"type": "workspace_list", "workspaces": canned["workspaces"]}}}}))
elif args[:2] == ["pane", "list"]:
    ws = args[args.index("--workspace") + 1]
    print(json.dumps({{"result": {{"type": "pane_list", "panes": canned["panes"].get(ws, [])}}}}))
elif args[:2] == ["pane", "report-metadata"]:
    print(json.dumps({{"result": {{"type": "ok"}}}}))
else:
    sys.exit(2)
"""


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def task(work: Path, tid: str, issue: int, state: str = "working", session: str | None = None) -> Path:
    d = work / tid
    d.mkdir(parents=True)
    (d / "task.json").write_text(json.dumps({
        "schema": 1, "id": tid, "repo": "sammasak/nixos-config", "issue": issue, "branch": f"pool/{tid}",
        "base": "0" * 40, "pr": None, "check": "true", "harness": "claude", "session": session,
        "host": "acer-swift", "slot": work.parent.parent.name, "state": state, "paused_reason": None,
    }))
    return d


def handoff(d: Path, tid: str, issue: int, head: str) -> None:
    (d / "HANDOFF.md").write_text(
        f"# {tid}\nIssue: sammasak/nixos-config#{issue}  Branch: pool/{tid}  Head: {head}  Pushed: yes\n## Done\n")


def pane(pid: str, agent: str | None, session: str | None = None) -> dict[str, object]:
    p: dict[str, object] = {"pane_id": pid, "agent_status": "idle"}
    if agent:
        p["agent"] = agent
    if session:
        p["agent_session"] = {"agent": agent, "kind": "id", "value": session}
    return p


def run(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([PROGRAM, *args], capture_output=True, text=True, env=env, check=False)


def meta(pid: str, title: str, seq: str, **tokens: str) -> list[str]:
    argv = ["pane", "report-metadata", pid, "--source", "worker-task", "--title", title]
    for name in ("issue", "branch", "session", "handoff"):
        argv += ["--token", f"{name}={tokens[name]}"]
    return argv + ["--seq", seq, "--ttl-ms", "180000"]


with tempfile.TemporaryDirectory() as t:
    root = Path(t)
    state, out, fake = root / "workers", root / "run", root / "fake"
    out.mkdir()
    fake.mkdir()
    homes = {s: state / s / "home" for s in [f"dev{i}" for i in range(1, 10)]}
    for h in homes.values():
        (h / "work").mkdir(parents=True)
    w = {s: h / "work" for s, h in homes.items()}
    handoff(task(w["dev1"], "t1", 1688, session=S1), "t1", 1688, HEAD1)
    (w["dev1"] / "notes.txt").write_text("not a task\n")
    task(w["dev2"], "t2a", 21)
    task(w["dev2"], "t2b", 22, state="paused")
    task(w["dev3"], "t3", 3, state="done")
    elsewhere = task(root / "elsewhere" / "x" / "work", "t4", 4).joinpath("task.json")
    (w["dev4"] / "t4").mkdir()
    (w["dev4"] / "t4" / "task.json").symlink_to(elsewhere)
    task(w["dev5"], "t5", 5, session=S5)
    for s, n in (("dev6", 6), ("dev7", 7), ("dev8", 8)):
        task(w[s], f"t{n}", n)
    task(w["dev9"], "t9", 9)

    slots = ["dev8", "dev9", "dev1", "dev2", "dev3", "dev4", "dev5", "dev6", "dev7"]
    env = {**os.environ, "PATH": f"{fake}:{os.environ.get('PATH', '')}", "FAKE_HERDR": str(fake)}
    c = run("collect", str(state), str(out), *slots, env=env)
    check(c.returncode == 0, f"collect exits 0 ({c.returncode}: {c.stderr.strip()})")
    summary = {s: json.loads((out / f"{s}.json").read_text()) for s in slots}
    check(all(stat.S_IMODE((out / f"{s}.json").stat().st_mode) == 0o644 for s in slots), "summaries are 0644")
    check(summary["dev1"] == {"slot": "dev1", "unknown": [], "tasks": [
        {"id": "t1", "issue": 1688, "branch": "pool/t1", "session": S1, "head": "0123456"}]},
        f"one task with its HANDOFF head: {summary['dev1']}")
    check([x["id"] for x in summary["dev2"]["tasks"]] == ["t2a", "t2b"], "both live tasks of dev2 are listed")
    check(summary["dev3"]["tasks"] == [] and summary["dev3"]["unknown"] == [], "a done task is not live")
    check(summary["dev4"] == {"slot": "dev4", "tasks": [], "unknown": ["t4"]},
          f"a symlinked task.json is unknown, never followed: {summary['dev4']}")
    check(summary["dev5"]["tasks"][0]["head"] == "none", "a missing HANDOFF is none")

    (fake / "herdr").write_text(FAKE.format(python=sys.executable))
    (fake / "herdr").chmod(0o755)
    (fake / "canned.json").write_text(json.dumps({
        "fail": [["pane", "list", "--workspace", "w8"], ["pane", "report-metadata", "w9:p1"]],
        "workspaces": [{"workspace_id": f"w{i}", "label": label} for i, label in (
            (1, "dev1"), (2, "dev1"), (3, "dev2"), (4, "dev3"), (5, "dev4"), (6, "dev5"), (7, "dev7"), (8, "dev8"),
            (9, "dev9"), (10, "other"))],
        "panes": {
            "w1": [pane("w1:p1", "claude", S1)],
            "w2": [pane("w2:p1", "claude", "bbbbbbbb-2222-4222-8222-222222222222")],
            "w3": [pane("w3:p1", "claude")],
            "w4": [pane("w4:p1", "claude")],
            "w5": [pane("w5:p1", "claude")],
            "w6": [pane("w6:p1", None), pane("w6:p2", "claude", "cccccccc-3333-4333-8333-333333333333")],
            "w7": [pane("w7:p1", None)],
            "w9": [pane("w9:p1", "pi")],
        },
    }))
    before = int(time.time())
    r = run("report", str(out), *slots, "dev0", env=env)
    after = int(time.time())
    check(r.returncode == 0, f"report exits 0 despite herdr errors ({r.returncode})")
    calls = [json.loads(line) for line in (fake / "calls.jsonl").read_text().splitlines()]
    reports = [c for c in calls if c[:2] == ["pane", "report-metadata"]]
    seqs = {c[c.index("--seq") + 1] for c in reports}
    check(len(seqs) == 1 and before <= int(next(iter(seqs), "0")) <= after, f"--seq is the run's unix seconds: {seqs}")
    seq = next(iter(seqs), "0")
    want = [
        meta("w9:p1", "t9 #9", seq, issue="#9", branch="pool/t9", session="none", handoff="none"),
        meta("w1:p1", "t1 #1688", seq, issue="#1688", branch="pool/t1", session="aaaaaaaa", handoff="0123456"),
        meta("w3:p1", "conflict t2a t2b", seq, issue="conflict", branch="t2a,t2b", session="?", handoff="?"),
        meta("w5:p1", "t4 unknown", seq, issue="unknown", branch="unknown", session="?", handoff="?"),
        meta("w6:p2", "t5 #5", seq, issue="#5", branch="pool/t5", session="cccccccc≠task", handoff="none"),
    ]
    check(reports == want, "the exact report-metadata calls:\n  " + "\n  ".join(map(" ".join, reports)))
    for line in ("dev8: panes of workspace w8 unreadable", "dev8: no workspace labelled dev8 with an agent pane",
                 "dev9: report to w9:p1 failed", "dev3: no live task, skipped",
                 "dev6: no workspace labelled dev6 with an agent pane", "dev7: no workspace labelled dev7 with an agent pane",
                 "dev0: no summary"):
        check(f"worker-task-pane: {line}" in r.stderr, f"logged: {line}")

    (fake / "calls.jsonl").unlink()
    canned = json.loads((fake / "canned.json").read_text())
    canned["fail"] = [["workspace", "list"]]
    (fake / "canned.json").write_text(json.dumps(canned))
    r = run("report", str(out), *slots, env=env)
    calls = [json.loads(line) for line in (fake / "calls.jsonl").read_text().splitlines()]
    check(r.returncode == 0 and calls == [["workspace", "list"]], "a dead Herdr server reports nothing and exits 0")

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
