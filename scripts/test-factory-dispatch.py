#!/usr/bin/env python3
"""factory-dispatch.py against fake gh, ssh and herdr on PATH: the calls it makes, in order, and its exit codes."""

import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "factory-dispatch.py"
STATE = "/var/lib/workers"
TASK = {"id": "herman-21", "repo": "sammasak/herman", "issue": 21, "state": "working"}
REPO = "/home/lukas/work/herman-21/repo"
CLONE = ["test", "-d", REPO, "||", "git", "clone", "-q", "https://github.com/sammasak/herman", REPO, "&&"]

FAKE = r'''#!PYTHON
import json, os, shlex, sys
name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
s = json.load(open(os.environ["FAKE_SCENARIO"]))
data = "" if sys.stdin.isatty() else sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps({"cmd": name, "args": args, "stdin": data}) + "\n")
def out(v, rc=0):
    print(json.dumps(v))
    sys.exit(rc)
if name == "gh":
    out(s["issue"])
if name == "ssh":
    cmd = shlex.split(args[-1])
    if cmd == ["cat", "/etc/worker-assign.json"]:
        out(s["config"])
    if cmd[:3] == ["sudo", "-n", "find"]:
        print("".join(f"{p}\n" for p in s["copies"]), end="")
        sys.exit(1 if len(s["copies"]) < len(cmd) - 5 else 0)
    if cmd[:3] == ["sudo", "-n", "worker-assign"]:
        rc = s["assign"][cmd[3]]
        print(f"worker-assign: {cmd[3]} rc {rc}", file=sys.stderr)
        sys.exit(rc)
    sys.exit(97)
if name == "herdr":
    sub = args[2:]
    if sub[:2] == ["pane", "list"]:
        out({"result": {"panes": [{"pane_id": p, "workspace_id": p.split(":")[0]} for p in s["procs"]]}})
    if sub[:2] == ["pane", "process-info"]:
        out({"result": {"process_info": {"foreground_processes": s["procs"][sub[3]]}}})
    if sub[:2] == ["workspace", "create"]:
        out({"result": {"workspace": {"workspace_id": "w9"}, "root_pane": {"pane_id": "w9:p1"}}})
    if sub[:2] == ["pane", "run"]:
        print("pane run failed" if s["run_rc"] else "", file=sys.stderr)
        out({"result": {"type": "ok"}}, s["run_rc"])
    sys.exit(98)
sys.exit(99)
'''

GOOD = {
    "issue": {"number": 21, "state": "open"},
    "config": {"stateDir": STATE, "lockDir": "/run/worker-assign",
               "slots": ["agent1", "dev10", "dev2", "dev1", "pi1", "pi2", "ticket1"]},
    "copies": [],
    "assign": {"dev1": 0, "dev2": 0, "dev10": 0, "pi2": 0},
    "procs": {"w1:p1": [{"name": "fish", "argv": ["fish"]}],
              "w2:p1": [{"name": "machinectl",
                         "argv": ["machinectl", "shell", "lukas@dev1", "/run/current-system/sw/bin/fish"]}]},
    "run_rc": 0,
}
failures = 0


def run(name: str, change: dict[str, object], argv: tuple[str, ...] = ("21",)) -> tuple[int, str, list[dict]]:
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir, log = Path(tmp, "bin"), Path(tmp, "log")
        bin_dir.mkdir()
        for cmd in ("gh", "ssh", "herdr"):
            fake = bin_dir / cmd
            fake.write_text(FAKE.replace("PYTHON", sys.executable, 1))
            fake.chmod(0o755)
        scenario = Path(tmp, "scenario.json")
        scenario.write_text(json.dumps({**GOOD, **change}))
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE_SCENARIO": str(scenario), "FAKE_LOG": str(log)}
        done = subprocess.run([sys.executable, str(SCRIPT), *argv], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=60, check=False)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    print(f"-- {name}: rc {done.returncode}")
    return done.returncode, done.stdout + done.stderr, calls


def check(what: str, got: object, want: object) -> None:
    global failures
    ok = got == want
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}: {what}" + ("" if ok else f"\n  got  {got!r}\n  want {want!r}"))


def remote(calls: list[dict]) -> list[list[str]]:
    return [shlex.split(c["args"][-1]) for c in calls if c["cmd"] == "ssh"]


def assigned(calls: list[dict]) -> list[str]:
    return [cmd[3] for cmd in remote(calls) if cmd[:3] == ["sudo", "-n", "worker-assign"]]


def herdr(calls: list[dict]) -> list[list[str]]:
    return [c["args"][2:] for c in calls if c["cmd"] == "herdr" and c["args"][:2] == ["--machine", "acer-swift"]]


def launched(calls: list[dict]) -> list[str]:
    runs = [h for h in herdr(calls) if h[:2] == ["pane", "run"]]
    if len(runs) != 1 or runs[0][2] != "w9:p1":
        return [f"pane run calls: {runs}"]
    outer = shlex.split(runs[0][3])
    if outer[:6] != ["machinectl", "shell", outer[2], "/run/current-system/sw/bin/fish", "-l", "-c"] or len(outer) != 7:
        return [f"not one machinectl shell into a login fish: {outer}"]
    return [outer[2], *shlex.split(outer[6])]


rc, out, calls = run("an open issue, dev1 run by a pane", {})
check("exit 0", rc, 0)
check("the issue is read by REST, then acer's slots and any copy of the task", [
    *[c["args"] for c in calls if c["cmd"] == "gh"], *remote(calls)[:2]], [
    ["api", "repos/sammasak/herman/issues/21"],
    ["cat", "/etc/worker-assign.json"],
    ["sudo", "-n", "find", *[f"{STATE}/{s}/home/work/herman-21" for s in ("dev10", "dev2", "dev1", "pi1", "pi2")],
     "-maxdepth", "0"]])
check("worker-assign --wait 0 on the first dev slot by number that no pane runs", remote(calls)[2:],
      [["sudo", "-n", "worker-assign", "dev2", "--wait", "0"]])
check("task.json is the 4 fields", [json.loads(c["stdin"]) for c in calls if "worker-assign" in c["args"][-1]], [TASK])
check("herdr reads every pane's foreground, then opens a workspace named after the task", herdr(calls)[:4], [
    ["pane", "list"], ["pane", "process-info", "--pane", "w1:p1"], ["pane", "process-info", "--pane", "w2:p1"],
    ["workspace", "create", "--label", "herman-21", "--cwd", "/home/lukas", "--no-focus"]])
got = launched(calls)
prompt = got[-1]
check("its pane clones herman if missing, trusts the checkout and starts claude with the prompt", got, [
    "lukas@dev2", *CLONE, "worker-task-trust", "herman-21", ">/dev/null", "&&", "cd", REPO, "&&",
    "claude", "--dangerously-skip-permissions", prompt])
check("the prompt names the issue, the branch, the REST calls, the Progress line and push first", [
    s in prompt for s in ("sammasak/herman#21", "pool/herman-21", "gh api repos/sammasak/herman/issues/21/comments",
                          "Progress (head <sha>):", "Push before commenting")], [True] * 5)
check("the prompt quotes alike in fish and sh: no quote or backslash", [c for c in prompt if c in "'\\"], [])
check("it says where the task went", "herman-21" in out and "dev2" in out and "w9:p1" in out, True)

rc, out, calls = run("dev2 busy", {"assign": {**GOOD["assign"], "dev2": 75}})
check("exit 0", rc, 0)
check("the next dev slot by number takes it", assigned(calls), ["dev2", "dev10"])
check("and its pane runs it", launched(calls)[:1], ["lukas@dev10"])

rc, out, calls = run("SLOT pi2", {}, ("21", "pi2"))
check("exit 0", rc, 0)
check("only the named slot is assigned", assigned(calls), ["pi2"])
check("a pi slot runs pi on homelab/auto, with no trust step", launched(calls)[:-1], [
    "lukas@pi2", *CLONE, "cd", REPO, "&&", "pi", "--model", "homelab/auto"])

rc, out, calls = run("a copy in dev10", {"copies": [f"{STATE}/dev10/home/work/herman-21"]})
check("exit 0", rc, 0)
check("the task continues in the slot that holds it, not the first free one", assigned(calls), ["dev10"])

rc, out, calls = run("a copy in dev10, SLOT pi2", {"copies": [f"{STATE}/dev10/home/work/herman-21"]}, ("21", "pi2"))
check("exit 1 naming the slot that holds it, nothing assigned", (rc, "dev10" in out, assigned(calls)), (1, True, []))

rc, out, calls = run("copies in two slots", {"copies": [f"{STATE}/dev10/home/work/herman-21",
                                                        f"{STATE}/pi2/home/work/herman-21"]})
check("exit 1, nothing assigned", (rc, assigned(calls)), (1, []))

rc, out, calls = run("a copy in dev1, which a pane runs", {"copies": [f"{STATE}/dev1/home/work/herman-21"]})
check("exit 75, nothing assigned, no workspace", (rc, assigned(calls), herdr(calls)[3:]), (75, [], []))

rc, out, calls = run("every dev slot busy", {"assign": {**GOOD["assign"], "dev2": 75, "dev10": 75}})
check("exit 75 and no workspace", (rc, assigned(calls), herdr(calls)[3:]), (75, ["dev2", "dev10"], []))

rc, out, calls = run("worker-assign refuses", {"assign": {**GOOD["assign"], "dev2": 1}})
check("exit 1 with its reason, no workspace", (rc, "dev2 rc 1" in out, herdr(calls)[3:]), (1, True, []))

rc, out, calls = run("pane run fails", {"run_rc": 1})
check("exit 1, saying task.json is in dev2", (rc, "dev2" in out and "task.json" in out), (1, True))

for name, issue in (("a closed issue", {"number": 21, "state": "closed"}),
                    ("a pull request", {"number": 21, "state": "open", "pull_request": {"url": "x"}})):
    rc, out, calls = run(name, {"issue": issue})
    check("exit 1 and nothing on acer", (rc, [c["cmd"] for c in calls]), (1, ["gh"]))

for argv in ((), ("abc",), ("0",), ("21", "agent1"), ("21", "pi2", "x")):
    rc, out, calls = run(f"usage {argv}", {}, argv)
    check("exit 2 and no call", (rc, calls), (2, []))

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
