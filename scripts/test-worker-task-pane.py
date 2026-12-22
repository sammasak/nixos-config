"""worker-task-pane puts each slot's one live task on the pane that runs its guest, and nothing it cannot read safely.

test-worker-task-pane.py PROGRAM: seeds slot homes (one task, two live tasks, a done task only, odd task.json files,
a missing HANDOFF, Claude and Pi transcripts), runs PROGRAM collect on them, then PROGRAM report against a fake herdr
on PATH that records its argv, and asserts the exact report-metadata calls, the logged skips and the exit codes.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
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


def doc(tid: str, issue: object, **change: object) -> dict[str, object]:
    return {
        "schema": 1, "id": tid, "repo": "sammasak/nixos-config", "issue": issue, "branch": f"pool/{tid}",
        "base": "0" * 40, "pr": None, "check": "true", "harness": "codex", "session": None,
        "host": "acer-swift", "slot": "dev", "state": "working", "paused_reason": None, **change,
    }


def task(work: Path, tid: str, issue: object, **change: object) -> Path:
    d = work / tid
    d.mkdir(parents=True)
    (d / "task.json").write_text(json.dumps(doc(tid, issue, **change)))
    return d


def handoff(d: Path, tid: str, issue: int, head: str, before: int = 1, branch: str = "") -> None:
    pad = "".join(f"line {i}\n" for i in range(before - 1))
    (d / "HANDOFF.md").write_text(
        f"# {tid}\n{pad}Issue: sammasak/nixos-config#{issue}  Branch: {branch or 'pool/' + tid}  Head: {head}"
        f"  Pushed: yes\n## Done\n")


def transcript(home: Path, tid: str, name: str, age: int, harness: str = "claude") -> Path:
    slug = f"{GUEST_HOME}/work/{tid}/repo".replace("/", "-")
    d = home / (f".claude/projects/{slug}" if harness == "claude" else f".pi/agent/sessions/-{slug}--")
    d.mkdir(parents=True, exist_ok=True)
    f = d / name
    f.write_text("{}\n")
    os.utime(f, (time.time() - age, time.time() - age))
    return f


def guest(slot: str, user: str = "lukas") -> list[dict[str, object]]:
    argv = ["machinectl", "shell", f"{user}@{slot}", "/run/current-system/sw/bin/fish", "-l", "-c", "claude"]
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
    slots = [f"dev{i}" for i in range(1, 24)]
    homes = {s: state / s / "home" for s in slots}
    w = {s: h / "work" for s, h in homes.items()}
    for d in w.values():
        d.mkdir(parents=True)

    handoff(task(w["dev1"], "t1", 1688, session=S1, harness="claude"), "t1", 1688, HEAD1)
    (w["dev1"] / "notes.txt").write_text("not a task\n")
    transcript(homes["dev1"], "t1", f"{S1}.jsonl", 60)
    transcript(homes["dev1"], "t1", f"{OLD}.jsonl", 600)
    transcript(homes["dev1"], "t1", "cccccccc-0000-4000-8000-000000000000.txt", 1)
    planted = transcript(root / "elsewhere", "t1", f"{X5}.jsonl", 0)
    link = homes["dev1"] / ".claude/projects" / f"{GUEST_HOME}/work/t1/repo".replace("/", "-") / f"{X5}.jsonl"
    link.symlink_to(planted)
    os.utime(link, (time.time(), time.time()), follow_symlinks=False)
    task(w["dev2"], "t2a", 21)
    task(w["dev2"], "t2b", 22, state="paused", paused_reason="operator")
    task(w["dev3"], "t3", 3, state="done")
    elsewhere = task(root / "elsewhere" / "x" / "work", "t4", 4).joinpath("task.json")
    (w["dev4"] / "t4").mkdir()
    (w["dev4"] / "t4" / "task.json").symlink_to(elsewhere)
    task(w["dev5"], "t5", 5, session=S5, harness="claude")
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
    os.write(writer, json.dumps(doc("t11", 11)).encode())
    task(w["dev12"], "t12", 12, branch="pool/other")
    task(w["dev13"], "t13", True)
    task(w["dev14"], "t14", 14, harness="pi")
    transcript(homes["dev14"], "t14", f"2026-11-15T12-11-04-094Z_{P14}.jsonl", 60, harness="pi")
    transcript(homes["dev14"], "t14", f"2026-11-14T10-00-00-000Z_{OLD}.jsonl", 6000, harness="pi")
    task(w["dev15"], "t15", 15, session=S5, harness="claude")
    task(w["dev16"], "t16", 16)
    (w["dev16"] / "x\x1b]0;pwned\x07").symlink_to("/x")
    (w["dev16"] / "latest").symlink_to("t16")
    (w["dev16"] / "Bad\x1bName").mkdir()
    (w["dev16"] / "Bad\x1bName" / "task.json").write_text("{}")
    d17 = task(w["dev17"], "t17", 17)
    head = f"# t17\nIssue: sammasak/nixos-config#17  Branch: pool/t17  Head: {HEAD1}  Pushed: no\n".encode()
    (d17 / "HANDOFF.md").write_bytes(head + b"x" * (65535 - len(head)) + "é tail\n".encode())
    for tid, change in (("t18a", {"id": "t18z"}), ("t18b", {"schema": 2}), ("t18c", {"state": "paused"}),
                        ("t18d", {"harness": "claude", "session": "not-a-uuid"}), ("t18f", {"state": "bogus"}),
                        ("t18g", {"paused_reason": "operator"}), ("t18h", {"harness": "claude"}),
                        ("t18i", {"harness": "bogus"})):
        task(w["dev18"], tid, 18, **change)
    handoff(task(w["dev18"], "t18e", 18), "t18e", 18, HEAD1, branch="pool/other")
    (task(w["dev18"], "t18j", 18) / "task.json").write_text(json.dumps(
        {k: v for k, v in doc("t18j", 18).items() if k != "session"}))
    task(w["dev19"], "t19", 19, harness="claude", session=S1)
    real = transcript(root / "elsewhere" / "c", "t19", f"{S1}.jsonl", 0).parent
    (homes["dev19"] / ".claude/projects").mkdir(parents=True)
    (homes["dev19"] / ".claude/projects" / real.name).symlink_to(real)
    task(w["dev20"], "t20", 20, harness="pi")
    real = transcript(root / "elsewhere" / "p", "t20", f"2026-11-15T12-11-04-094Z_{P14}.jsonl", 0, "pi").parent
    (homes["dev20"] / ".pi/agent/sessions").mkdir(parents=True)
    (homes["dev20"] / ".pi/agent/sessions" / real.name).symlink_to(real)
    task(w["dev21"], "t21", 21, session=S1)
    task(w["dev22"], "t22", 22).chmod(0)
    shutil.rmtree(state / "dev23")

    env = {**os.environ, "PATH": f"{fake}:{os.environ.get('PATH', '')}", "FAKE_HERDR": str(fake)}
    c = run("collect", str(state), str(out), GUEST_HOME, *slots, env=env)
    os.close(writer)
    (w["dev22"] / "t22").chmod(0o755)
    check(c.returncode == 0, f"collect exits 0 ({c.returncode}: {c.stderr.strip()[-300:]})")
    summary = {s: json.loads((out / f"{s}.json").read_text()) for s in slots}
    check(all((out / f"{s}.json").stat().st_mode & 0o777 == 0o640 for s in slots), "summaries are 0640")
    check(summary["dev1"] == {"slot": "dev1", "unknown": [], "tasks": [
        {"id": "t1", "issue": 1688, "branch": "pool/t1", "session": S1, "harness": "claude", "observed": S1,
         "head": "0123456"}]},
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
    check(summary["dev9"]["unknown"] == [] and [x["id"] for x in summary["dev9"]["tasks"]] == ["t9a"],
          f"a symlinked task dir is skipped: {summary['dev9']}")
    check(summary["dev16"]["unknown"] == [] and [x["id"] for x in summary["dev16"]["tasks"]] == ["t16"],
          f"links and names that are no task id are skipped: {summary['dev16']}")
    check([x["head"] for x in summary["dev17"]["tasks"]] == ["0123456"] and summary["dev17"]["unknown"] == [],
          f"a multibyte character cut at the read limit keeps the task: {summary['dev17']}")
    check(summary["dev18"] == {"slot": "dev18", "tasks": [], "unknown": [
        "t18a", "t18b", "t18c", "t18d", "t18e", "t18f", "t18g", "t18h", "t18i", "t18j"]},
        f"unknown: id, schema, paused without a reason, Claude UUID, HANDOFF branch, state, reason when not paused,"
        f" Claude without a session, harness, no session key: {summary['dev18']}")
    check(summary["dev19"]["tasks"][0]["observed"] is None, "a symlinked Claude project dir is not followed")
    check(summary["dev20"]["tasks"][0]["observed"] is None, "a symlinked Pi session dir is not followed")
    check(summary["dev5"]["tasks"][0]["head"] == "none", "a missing HANDOFF is none")
    check(summary["dev5"]["tasks"][0]["observed"] == X5, "the newest transcript is the observed session")
    check(summary["dev6"]["tasks"][0]["head"] == "unknown", "a Head line below the header is not the header")
    check(summary["dev14"]["tasks"][0]["observed"] == P14, "Pi's newest session file names the session")
    check(summary["dev15"]["tasks"][0]["observed"] is None, "no transcript observes no session")
    check(summary["dev22"]["unknown"] == ["t22"] and "worker-task-pane: dev22: t22 unknown: PermissionError" in c.stderr,
          f"an unreadable task dir is unknown and says why: {summary['dev22']} {c.stderr.strip()[-300:]}")
    check(summary["dev23"] == {"slot": "dev23", "tasks": [], "unknown": []}, f"a slot with no home yet: {summary['dev23']}")
    (out / "dev24.json").write_text("[]")

    loader = SourceFileLoader("wtp", PROGRAM)
    spec = importlib.util.spec_from_loader("wtp", loader)
    assert spec is not None
    wtp = importlib.util.module_from_spec(spec)
    loader.exec_module(wtp)
    race = root / "race"
    task(race / "dev" / "home" / "work", "t1", 1, harness="claude", session=S1)
    transcript(race / "dev" / "home", "t1", f"{S1}.jsonl", 60)
    gone = transcript(race / "dev" / "home", "t1", f"{OLD}.jsonl", 0).name
    bad = "--x\x1b]0;pwned\x07"
    (race / "dev" / "home" / "work" / bad).mkdir()
    real_stat = os.stat

    def racy(path: object, *a: object, **k: object) -> os.stat_result:
        if path in (bad, gone):
            raise FileNotFoundError(2, "unlinked by the guest", path)
        return real_stat(path, *a, **k)  # type: ignore[arg-type]

    os.stat = racy  # type: ignore[assignment]
    try:
        got = wtp.collect_slot(str(race), GUEST_HOME, "dev")
    finally:
        os.stat = real_stat
    check(got["unknown"] == [] and [(x["id"], x["observed"]) for x in got["tasks"]] == [("t1", S1)],
          f"entries unlinked between listdir and stat: a bad name stays out, a valid task stays valid: {got}")
    out2 = root / "out2"
    (out2 / "dev1.json").mkdir(parents=True)
    rc = wtp.collect(str(state), str(out2), GUEST_HOME, ["dev1", "dev2"])
    check(rc == 0 and (out2 / "dev2.json").is_file() and not (out2 / ".dev1.json").exists(),
          f"one slot's failed summary write leaves no temp file and the other slots reported ({rc})")
    check(stat.S_IMODE((out2 / "dev2.json").stat().st_mode) == 0o640, "a summary is created 0640")
    rc = wtp.collect(str(state), str(out2), GUEST_HOME, ["dev1"])
    check(rc == 1, f"collect fails when no summary could be written ({rc})")

    (fake / "herdr").write_text(FAKE.format(python=sys.executable))
    (fake / "herdr").chmod(0o755)
    panes = {
        "w1:p1": host_claude(), "w2:p1": [{"name": "fish", "argv": ["fish"]}], "w3:p1": guest("dev1"),
        "w4:p1": host_claude(), "w5:p1": guest("dev2"), "w3:p2": guest("dev3"), "w7:p1": guest("dev4"),
        "w8:p1": guest("dev5"), "w9:p1": guest("dev7"), "w10:p1": guest("dev7"), "w11:p1": guest("dev8"),
        "w12:p1": guest("dev9"), "w13:p1": guest("dev14"), "w13:p2": guest("dev15"), "w19:p1": guest("dev16"),
        "w20:p1": [{"name": "machinectl", "argv": ["machinectl", "status", "lukas@dev6"]}],
        "w21:p1": [{"name": "machinectl", "argv": ["machinectl", "login", "lukas@dev6"]}],
        "w16:p1": guest("dev2", user="root"),
        "w22:p1": guest("dev21"), "w23:p1": guest("dev23"),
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
    sock_path = str(root / "herdr.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    server.listen(64)
    sock = ["--socket", sock_path]
    r = run("report", str(out), "lukas", *sock, *slots, "dev0", "dev24", env=env)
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
        + meta("w12:p1", "t9a #9", tail, issue="#9", branch="pool/t9a", session="none", handoff="none")
        + meta("w13:p1", "t14 #14", tail, issue="#14", branch="pool/t14", session="01a1df1e", handoff="none")[:1]
        + meta("w13:p2", "t15 #15", tail, issue="#15", branch="pool/t15", session="none≠task", handoff="none")[:1]
        + meta("w19:p1", "t16 #16", tail, issue="#16", branch="pool/t16", session="none", handoff="none")
        + meta("w22:p1", "t21 #21", tail, issue="#21", branch="pool/t21", session="none", handoff="none")
    )
    check(not any("\x1b" in arg for c in calls for arg in c), "no escape character reaches Herdr")
    check(reports == want, "the exact report-metadata calls:\n  " + "\n  ".join(map(" ".join, reports)))
    asked = [c[3] for c in calls if c[:2] == ["pane", "process-info"]]
    check(sorted(asked) == sorted([*panes, "w15:p1"]), f"process-info only for listed pane ids: {asked}")
    for line in ("process-info of w15:p1 unreadable",
                 "dev6: no pane runs machinectl shell lukas@dev6, skipped", "dev8: report failed",
                 "workspace w13 holds more than one slot pane, its tokens left alone",
                 "dev0: no summary", "dev24: no summary"):
        check(f"worker-task-pane: {line}" in r.stderr, f"logged: {line}")
    check("dev3" not in r.stderr, "a slot with no live task is skipped without a journal line")

    for name, change in (("a pane list that fails on a listening server", {"fail": [["pane", "list"]]}),
                         ("a renamed pane list field", {"panes_key": "items"}),
                         ("every slot's report failing", {"fail": [["pane", "report-metadata"]]})):
        (fake / "calls.jsonl").unlink()
        (fake / "canned.json").write_text(json.dumps({**canned, **change}))
        r = run("report", str(out), "lukas", *sock, *slots, env=env)
        check(r.returncode == 1, f"report exits 1 on {name} ({r.returncode})")
    check(calls_of(fake)[0] == ["pane", "list"], "the pane list comes first")
    server.close()
    refused = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    refused.bind(str(root / "refused.sock"))
    refused.close()
    (fake / "canned.json").write_text(json.dumps(canned))
    for name, path in (("no socket", root / "absent.sock"), ("a socket that refuses", root / "refused.sock")):
        (fake / "calls.jsonl").unlink(missing_ok=True)
        r = run("report", str(out), "lukas", "--socket", str(path), *slots, env=env)
        check(r.returncode == 0 and not (fake / "calls.jsonl").exists() and r.stderr == "",
              f"{name} is nothing to show: exit 0, no herdr call, no journal line ({r.returncode} {r.stderr!r})")
    stuck = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stuck.bind(str(root / "stuck.sock"))
    stuck.listen(0)
    queued = []
    while True:
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.setblocking(False)
        try:
            c.connect(str(root / "stuck.sock"))
        except BlockingIOError:
            c.close()
            break
        queued.append(c)
    for name, change, rc in (("answers", {}, 0), ("fails its pane list", {"fail": [["pane", "list"]]}, 1)):
        (fake / "calls.jsonl").unlink(missing_ok=True)
        (fake / "canned.json").write_text(json.dumps({**canned, **change}))
        r = run("report", str(out), "lukas", "--socket", str(root / "stuck.sock"), *slots, env=env)
        asked = calls_of(fake) if (fake / "calls.jsonl").exists() else []
        check(r.returncode == rc and asked[:1] == [["pane", "list"]] and "does not accept" in r.stderr,
              f"a server that never accepts is still asked, and {name}: exit {rc} ({r.returncode})")
    stuck.close()

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
