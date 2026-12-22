#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("herdr_metrics", HERE / "herdr-metrics.py")
assert spec and spec.loader
hm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hm)

CLAUDE_WEEKLY = """\
> keep going on the review

  ⎿  You've hit your weekly limit · resets Dec 24, 9am (Europe/Stockholm)

  /upgrade to increase your usage limit.

 ╭─────────────────────────────────────────────╮
 │ What do you want to do?                     │
 │ ❯ 1. Stop and wait for limit to reset       │
 │   2. Upgrade your plan                      │
 ╰─────────────────────────────────────────────╯
"""
CODEX_USAGE = """\
• Ran cargo test -p paddock-engine
  └ 734 passed

■ You've hit your usage limit. Upgrade to Pro (https://openai.com/chatgpt/pricing), visit \
https://chatgpt.com/codex/settings/usage to purchase more credits or try again at 4:12 PM.

› Write tests for @filename
"""
CLAUDE_PERMISSION = """\
 Bash command

   nix build .#checks.x86_64-linux.herdr-metrics
   Build the narrow check

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for nix build commands in this project
   3. No, and tell Claude what to do differently (esc)
"""
CODEX_PERMISSION = """\
Would you like to run the following command?

  $ git push origin pool/herdr-blocked

› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)
"""
CLAUDE_QUESTION = """\
 ☐ Scope

Which branch should the fix go on?

❯ 1. pool/herdr-blocked
  2. A new branch off origin/main
  3. Type something.

Enter to select · ↑/↓ to navigate · Esc to cancel
"""
OLD_LIMIT_THEN_WORK = "You've hit your weekly limit · resets Dec 24\n" + "\n".join(
    f"line {i}" for i in range(30)) + "\n> \n"

AGENTS = [
    {"agent": "claude", "agent_status": "idle", "pane_id": "w1:p1",
     "workspace_id": "w1", "name": "dev1", "state_change_seq": 7},
    {"agent": "codex", "agent_status": "idle", "pane_id": "w1:p2",
     "workspace_id": "w1", "state_change_seq": 3},
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w2:p1",
     "workspace_id": "w2", "name": "dev2", "state_change_seq": 11},
    {"agent": "codex", "agent_status": "blocked", "pane_id": "w2:p2",
     "workspace_id": "w2", "name": "rev", "state_change_seq": 4},
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w3:p1",
     "workspace_id": "w3", "name": "q", "state_change_seq": 2},
    {"agent": "pi", "agent_status": "blocked", "pane_id": "w12A:p7", "state_change_seq": 5, "workspace_id": "w12A"},
    {"agent": "codex", "agent_status": "working", "pane_id": "w4:p1",
     "workspace_id": "w4", "state_change_seq": 9},
    {"agent": "claude", "agent_status": "idle", "pane_id": "w4:p2",
     "workspace_id": "w4", "state_change_seq": 1},
    {"agent": "gemini", "agent_status": "done", "pane_id": "w5:p1",
     "workspace_id": "w5", "state_change_seq": 1},
]
WORKSPACES = [
    {"label": "msi-1", "workspace_id": "w1", "number": 1},
    {"label": "msi-2", "workspace_id": "w2", "number": 2},
    {"label": "msi-3", "workspace_id": "w3", "number": 3},
    {"label": 'odd "4"', "workspace_id": "w4", "number": 4},
    {"label": "pi-agents", "workspace_id": "w12A", "number": 12},
]
WORKSPACE_LABELS = {w["workspace_id"]: w["label"] for w in WORKSPACES}
TEXTS = {
    "w1:p1": CLAUDE_WEEKLY,
    "w1:p2": CODEX_USAGE,
    "w2:p1": CLAUDE_PERMISSION,
    "w2:p2": CODEX_PERMISSION,
    "w3:p1": CLAUDE_QUESTION,
    "w12A:p7": "pi thinking...\n",
    "w4:p1": CODEX_USAGE,
    "w4:p2": OLD_LIMIT_THEN_WORK,
    "w5:p1": "",
}


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


with tempfile.TemporaryDirectory() as tmp:
    fake = Path(tmp) / "herdr"
    fake.write_text(f"""#!{sys.executable}
import json, os, sys
agents, texts = json.loads({json.dumps(json.dumps(AGENTS))}), json.loads({json.dumps(json.dumps(TEXTS))})
workspaces = json.loads({json.dumps(json.dumps(WORKSPACES))})
mode = os.environ.get("WORKSPACES", "ok")
if sys.argv[1:3] == ["agent", "list"]:
    agents += json.loads(os.environ.get("EXTRA_AGENTS", "[]"))
    print(json.dumps({{"id": "cli:agent:list", "result": {{"agents": agents, "type": "agent_list"}}}}))
elif sys.argv[1:3] == ["workspace", "list"] and mode == "ok":
    print(json.dumps({{"id": "cli:workspace:list", "result": {{"type": "workspace_list", "workspaces": workspaces}}}}))
elif sys.argv[1:3] == ["workspace", "list"] and mode == "bad-json":
    print("{{not json")
elif sys.argv[1:3] == ["workspace", "list"] and mode == "bad-shape":
    print(json.dumps({{"result": {{"type": "workspace_list", "workspaces": {{"w1": "msi-1"}}}}}}))
elif sys.argv[1:3] == ["pane", "read"]:
    sys.stdout.write(texts.get(sys.argv[3], ""))
else:
    sys.exit(2)
""")
    fake.chmod(0o755)
    out, state = Path(tmp) / "herdr.prom", Path(tmp) / "state.json"
    run = [sys.executable, HERE / "herdr-metrics.py", "--out", out, "--state", state, "--herdr", fake]

    def collect(herdr: Path = fake, **env: str) -> list[str]:
        subprocess.run([*run[:-1], herdr], check=True, env={**os.environ, **env})
        return out.read_text().splitlines()

    def series(lines: list[str]) -> list[str]:
        return [line.rsplit(" ", 1)[0] for line in lines if line.startswith("herdr_pane_")]

    good = collect()
    check("end to end: the dialog pane is in the textfile",
          'herdr_panes{harness="claude",status="idle",reason="usage_limit"} 1' in good, True)
    check("end to end: a blocked series carries its workspace label",
          'herdr_pane_blocked_seconds{pane="w2:p1",name="dev2",harness="claude",workspace="msi-2",role="worker"} 0' in good, True)
    check("end to end: the pi viewer pane's blocked series carries pi-agents",
          'herdr_pane_blocked_seconds{pane="w12A:p7",name="",harness="pi",workspace="pi-agents",role="worker"} 0' in good, True)
    check("end to end: an idle series of an unlisted workspace carries an empty label",
          'herdr_pane_idle_seconds{pane="w5:p1",name="",harness="other",status="done",workspace="",role="worker"} 0' in good, True)
    check("end to end: a good workspace list is workspaces up 1", "herdr_workspaces_up 1" in good, True)
    saved = json.loads(state.read_text())
    check("end to end: the state file caches the workspace labels, an unlisted workspace of a pane as \"\"",
          saved["workspaces"], {**WORKSPACE_LABELS, "w5": ""})
    check("end to end: the state file holds the clocks of the six blocked and two idle or done panes",
          sorted(saved["clocks"]), ["w12A:p7", "w1:p1", "w1:p2", "w2:p1", "w2:p2", "w3:p1", "w4:p2", "w5:p1"])

    down = Path(tmp) / "down"
    down.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
    down.chmod(0o755)
    kept = state.read_text()
    lines = collect(down)
    check("server down: up 0", "herdr_server_up 0" in lines, True)
    check("server down: workspaces up 0", "herdr_workspaces_up 0" in lines, True)
    check("server down: no panes", any(line.startswith("herdr_panes{") for line in lines), False)
    check("server down: the state file is left as it was", state.read_text(), kept)

    cached = series(good)
    for mode in ("fail", "bad-json", "bad-shape"):
        lines = collect(WORKSPACES=mode)
        check(f"workspace list {mode}: server up 1 from agent list", "herdr_server_up 1" in lines, True)
        check(f"workspace list {mode}: workspaces up 0", "herdr_workspaces_up 0" in lines, True)
        check(f"workspace list {mode}: the idle and blocked series are written with the cached labels, the unlisted"
              f" workspace's pane w5:p1 still with an empty one",
              series(lines), cached)
        check(f"workspace list {mode}: the state file keeps the cached workspaces and the clocks",
              json.loads(state.read_text()), saved)

    unseen = [{"agent": "claude", "agent_status": "blocked", "pane_id": "w9:p1", "workspace_id": "w9",
               "state_change_seq": 1},
              {"agent": "codex", "agent_status": "idle", "pane_id": "w9:p2", "workspace_id": "w9",
               "state_change_seq": 2}]
    loose = json.dumps([{"agent": "claude", "agent_status": "blocked", "pane_id": "w0:p1", "state_change_seq": 1}])
    for mode in ("ok", "fail"):
        lines = collect(WORKSPACES=mode, EXTRA_AGENTS=loose)
        check(f"workspace list {mode}: a pane with no workspace_id writes its series with an empty label",
              [line.rsplit(" ", 1)[0] for line in lines if 'pane="w0:p1"' in line and line.startswith("herdr_pane_")],
              ['herdr_pane_blocked_seconds{pane="w0:p1",name="",harness="claude",workspace="",role="worker"}'])
    lines = collect(WORKSPACES="fail", EXTRA_AGENTS=json.dumps(unseen))
    check("workspace list down: a pane of a workspace the cache never saw writes no series",
          [line for line in lines if 'pane="w9:' in line], [])
    check("workspace list down: the cached panes keep their series", series(lines), cached)
    clocks = json.loads(state.read_text())["clocks"]
    check("workspace list down: the unseen panes' clocks are kept",
          (clocks["w9:p1"]["seq"], "blocked" in clocks["w9:p1"], clocks["w9:p2"]["seq"], "idle" in clocks["w9:p2"]),
          (1, True, 2, True))
    check("workspace list down: the state file still caches the workspaces",
          json.loads(state.read_text())["workspaces"], {**WORKSPACE_LABELS, "w5": ""})

    for bad in ([1, 2], {"clocks": [1], "workspaces": 3}, {"clocks": {"w4:p2": "x", "w1:p1": {"seq": "1"}},
                                                           "workspaces": {"w1": 2}}):
        state.write_text(json.dumps(bad))
        check(f"a malformed state file {json.dumps(bad)} loads as no clocks and no workspaces", hm.load(str(state)),
              ({}, {}))
        lines = collect()
        healed = json.loads(state.read_text())
        check(f"a malformed state file {json.dumps(bad)} is rewritten whole on the next good run",
              ("herdr_server_up 1" in lines, sorted(healed["clocks"]) == sorted(saved["clocks"]),
               healed["workspaces"]), (True, True, {**WORKSPACE_LABELS, "w5": ""}))

    state.write_text(json.dumps({"clocks": {"w4:p2": {"seq": 1, "idle": 1000}}}))
    check("a state file with clocks and no workspaces keeps its clocks", hm.load(str(state)),
          ({"w4:p2": {"seq": 1, "idle": 1000}}, {}))
    state.write_text(json.dumps({"w4:p2": {"seq": 1, "idle": 1000}}))
    check("an old flat state file loads as clocks with no workspaces",
          hm.load(str(state)), ({"w4:p2": {"seq": 1, "idle": 1000}}, {}))
    lines = collect(WORKSPACES="fail")
    migrated = json.loads(state.read_text())
    check("an old flat state file's clocks continue", migrated["clocks"]["w4:p2"], {"seq": 1, "idle": 1000})
    check("an old flat state file is rewritten with an empty workspace cache", migrated["workspaces"], {})
    check("with no cached workspace and the list down, no pane series is written", series(lines), [])
    check("no temp file left behind", sorted(os.listdir(tmp)), ["down", "herdr", "herdr.prom", "state.json"])


panes = {p.pane: p for p in hm.panes_of(AGENTS, TEXTS.__getitem__, WORKSPACE_LABELS, "")}
check("claude weekly-limit dialog on an idle pane is a blocked usage_limit",
      (panes["w1:p1"].status, panes["w1:p1"].reason, panes["w1:p1"].blocked), ("idle", "usage_limit", True))
check("codex usage-limit line on an idle pane is a blocked usage_limit",
      (panes["w1:p2"].reason, panes["w1:p2"].blocked), ("usage_limit", True))
check("claude permission prompt", panes["w2:p1"].reason, "permission_prompt")
check("codex permission prompt", panes["w2:p2"].reason, "permission_prompt")
check("claude question", panes["w3:p1"].reason, "question")
check("blocked with an unrecognised tail is other", panes["w12A:p7"].reason, "other")
check("a working pane is never read nor blocked", (panes["w4:p1"].reason, panes["w4:p1"].blocked), ("", False))
check("a limit scrolled out of the tail does not count", (panes["w4:p2"].reason, panes["w4:p2"].blocked), ("", False))
check("an unknown harness is other", panes["w5:p1"].harness, "other")
check("a pane carries its workspace's label",
      (panes["w2:p1"].workspace, panes["w4:p2"].workspace), ("msi-2", 'odd "4"'))
check("a pane whose workspace is not listed has an empty workspace", panes["w5:p1"].workspace, "")

listed = list(panes.values())
unread = [hm.Pane(**{**vars(p), "reason": ""}) if p.pane == "w1:p1" else p for p in listed]
turned = hm.since(listed, hm.since(unread, {}, 0), 7200)
check("an idle pane whose tail turns usage-limit under the same seq is blocked from first sight, not from its idle clock",
      'herdr_pane_blocked_seconds{pane="w1:p1",name="dev1",harness="claude",workspace="msi-1",role="worker"} 0'
      in hm.render(True, True, listed, turned, 7200).splitlines(), True)
flap = hm.since(listed, hm.since(unread, turned, 7500), 7800)
check("a run whose pane read fails does not restart the blocked clock",
      'herdr_pane_blocked_seconds{pane="w1:p1",name="dev1",harness="claude",workspace="msi-1",role="worker"} 600'
      in hm.render(True, True, listed, flap, 7800).splitlines(), True)
first = hm.since(listed, {"w4:p2": {"seq": 1, "idle": 0}}, 1000)
check("a blocked, idle or done pane starts its clock at first sight; a working one leaves the state",
      sorted(first), ["w12A:p7", "w1:p1", "w1:p2", "w2:p1", "w2:p2", "w3:p1", "w4:p2", "w5:p1"])
check("an idle pane that keeps its seq keeps its clock", first["w4:p2"], {"seq": 1, "idle": 0})
check("a done pane is clocked", first["w5:p1"], {"seq": 1, "idle": 1000})
check("first sight is now", first["w2:p1"], {"seq": 11, "blocked": 1000})
moved = [hm.Pane(**{**vars(p), "seq": p.seq + 1}) if p.pane == "w2:p2" else p for p in listed]
second = hm.since(moved, first, 1600)
check("the same seq keeps its clock", second["w2:p1"]["blocked"], 1000)
check("a new seq restarts the clock", second["w2:p2"], {"seq": 5, "blocked": 1600})

text = hm.render(True, True, listed, second, 1600)
for line in [
    "herdr_server_up 1",
    "herdr_workspaces_up 1",
    'herdr_panes{harness="claude",status="idle",reason="usage_limit"} 1',
    'herdr_panes{harness="codex",status="idle",reason="usage_limit"} 1',
    'herdr_panes{harness="claude",status="blocked",reason="permission_prompt"} 1',
    'herdr_panes{harness="codex",status="blocked",reason="permission_prompt"} 1',
    'herdr_panes{harness="claude",status="blocked",reason="question"} 1',
    'herdr_panes{harness="pi",status="blocked",reason="other"} 1',
    'herdr_panes{harness="codex",status="working",reason=""} 1',
    'herdr_panes{harness="claude",status="idle",reason=""} 1',
    'herdr_pane_blocked_seconds{pane="w2:p1",name="dev2",harness="claude",workspace="msi-2",role="worker"} 600',
    'herdr_pane_blocked_seconds{pane="w2:p2",name="rev",harness="codex",workspace="msi-2",role="worker"} 0',
    'herdr_pane_blocked_seconds{pane="w12A:p7",name="",harness="pi",workspace="pi-agents",role="worker"} 600',
    'herdr_pane_blocked_seconds{pane="w1:p2",name="",harness="codex",workspace="msi-1",role="worker"} 600',
    'herdr_pane_idle_seconds{pane="w4:p2",name="",harness="claude",status="idle",workspace="odd \\"4\\"",role="worker"} 1600',
    'herdr_pane_idle_seconds{pane="w5:p1",name="",harness="other",status="done",workspace="",role="worker"} 600',
]:
    check(f"textfile has {line}", line in text.splitlines(), True)
idle = [line for line in text.splitlines() if line.startswith("herdr_pane_idle_seconds{")]
check("only idle and done panes that are not blocked have idle seconds: no working, blocked or usage-limit pane",
      [line.split('"')[1] for line in idle], ["w4:p2", "w5:p1"])
ROLE_AGENTS = [
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w0:p1", "workspace_id": "w0", "state_change_seq": 1},
    {"agent": "pi", "agent_status": "blocked", "pane_id": "w9:p7", "workspace_id": "w9", "state_change_seq": 1,
     "title": "pi: codex: q4-shell-guard: In modules/comment-ban.py adjust"},
    {"agent": "claude", "agent_status": "done", "pane_id": "w0:p2", "workspace_id": "w0", "state_change_seq": 1},
    {"agent": "pi", "agent_status": "blocked", "pane_id": "w8:p1", "workspace_id": "w8", "state_change_seq": 1,
     "name": "a3-pi1"},
]
WORKSPACES = {"w0": "coordinator", "w9": "pi-agents", "w8": "acer-4"}
roles = hm.panes_of(ROLE_AGENTS, lambda _: "", WORKSPACES)
check("a pane in the coordinator workspace is the coordinator, a pi-view pane a viewer, any other a worker",
      [p.role for p in roles], ["coordinator", "viewer", "coordinator", "worker"])
check("with no workspace list every pane but a pi-view one is a worker, so a failed lookup still pages",
      [p.role for p in hm.panes_of(ROLE_AGENTS, lambda _: "", {})], ["worker", "viewer", "worker", "worker"])
check("a non-pi agent whose title starts like a pi-view one is still a worker",
      hm.panes_of([{"agent": "claude", "agent_status": "blocked", "pane_id": "w7:p1", "state_change_seq": 1,
                    "title": "pi: looks like a viewer"}], lambda _: "", {})[0].role, "worker")


class Listing(hm.Reader):
    def __init__(self, text: str | None) -> None:
        super().__init__("herdr")
        self.text = text

    def run(self, *args: str) -> str | None:
        return self.text


check("a malformed workspace entry is skipped and the others are kept",
      Listing(json.dumps({"result": {"workspaces": [{"workspace_id": "w0", "label": "coordinator"}, {"label": "x"}, 3]}}))
      .workspaces(), {"w0": "coordinator"})
check("an unreadable workspace list is None, so its run labels panes from the cached list",
      [Listing(t).workspaces() for t in (None, "not json", '{"result": {"workspaces": 3}}')], [None, None, None])
role_text = hm.render(True, True, roles, hm.since(roles, {}, 0), 700).splitlines()
for line in [
    'herdr_pane_blocked_seconds{pane="w0:p1",name="",harness="claude",workspace="coordinator",role="coordinator"} 700',
    'herdr_pane_blocked_seconds{pane="w9:p7",name="",harness="pi",workspace="pi-agents",role="viewer"} 700',
    'herdr_pane_idle_seconds{pane="w0:p2",name="",harness="claude",status="done",workspace="coordinator",role="coordinator"} 700',
    'herdr_pane_blocked_seconds{pane="w8:p1",name="a3-pi1",harness="pi",workspace="acer-4",role="worker"} 700',
]:
    check(f"textfile has {line}", line in role_text, True)
check("no pane text in the textfile", any(w in text for w in ("weekly", "proceed", "cargo", "branch")), False)
check("--list names every metric", subprocess.run([sys.executable, HERE / "herdr-metrics.py", "--list"],
      capture_output=True, text=True, check=True).stdout.split(), list(hm.METRICS))

with tempfile.TemporaryDirectory() as tmp:
    fake = Path(tmp) / "herdr"
    fake.write_text(f"""#!{sys.executable}
import json, sys
agents, texts = json.loads({json.dumps(json.dumps(AGENTS))}), json.loads({json.dumps(json.dumps(TEXTS))})
if sys.argv[1:3] == ["agent", "list"]:
    print(json.dumps({{"id": "cli:agent:list", "result": {{"agents": agents, "type": "agent_list"}}}}))
elif sys.argv[1:3] == ["workspace", "list"]:
    open(sys.argv[0] + ".workspace-calls", "a").write("1")
    print(json.dumps({{"result": {{"workspaces": [{{"workspace_id": "w2", "label": "coordinator"}}]}}}}))
elif sys.argv[1:3] == ["pane", "read"]:
    sys.stdout.write(texts[sys.argv[3]])
else:
    sys.exit(2)
""")
    fake.chmod(0o755)
    out, state = Path(tmp) / "herdr.prom", Path(tmp) / "state.json"
    run = [sys.executable, HERE / "herdr-metrics.py", "--out", out, "--state", state, "--herdr", fake]
    subprocess.run(run, check=True)
    check("end to end: the dialog pane is in the textfile",
          'herdr_panes{harness="claude",status="idle",reason="usage_limit"} 1' in out.read_text(), True)
    check("end to end: a pane in the coordinator workspace (w2, from herdr workspace list) is not a worker",
          [line.split("role=")[1][:14] for line in out.read_text().splitlines()
           if line.startswith("herdr_pane_blocked_seconds{pane=\"w2:p1\"")], ['"coordinator"}'])
    check("end to end: the state file holds the six blocked and two idle or done panes",
          len(json.loads(state.read_text())["clocks"]), 8)
    down = Path(tmp) / "down"
    down.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
    down.chmod(0o755)
    kept = state.read_text()
    subprocess.run([*run[:-1], down], check=True)
    check("server down: up 0, no panes, and every clock kept for the next good read",
          ("herdr_server_up 0" in out.read_text(), "herdr_panes{" in out.read_text(), state.read_text()),
          (True, False, kept))
    busy = Path(tmp) / "busy"
    busy.write_text(f"""#!{sys.executable}
import json, sys
if sys.argv[1:3] == ["agent", "list"]:
    print(json.dumps({{"result": {{"agents": [{{"agent": "claude", "agent_status": "working", "pane_id": "w1:p1"}}]}}}}))
elif sys.argv[1:3] == ["workspace", "list"]:
    open(sys.argv[0] + ".workspace-calls", "a").write("1")
""")
    busy.chmod(0o755)
    subprocess.run([*run[:-1], busy], check=True)
    check("a run with every pane working never lists workspaces, and the one with waiting panes lists them once",
          ((Path(tmp) / "busy.workspace-calls").exists(), (Path(tmp) / "herdr.workspace-calls").read_text()), (False, "1"))
    for extra in ("busy", "herdr.workspace-calls"):
        os.remove(Path(tmp) / extra)
    check("no temp file left behind", sorted(os.listdir(tmp)), ["down", "herdr", "herdr.prom", "state.json"])
