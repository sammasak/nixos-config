#!/usr/bin/env python3
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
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
    {"agent": "claude", "agent_status": "idle", "pane_id": "w1:p1", "name": "dev1", "state_change_seq": 7,
     "agent_session": {"agent": "claude", "kind": "id", "value": "8a543a8b-f394"}},
    {"agent": "codex", "agent_status": "idle", "pane_id": "w1:p2", "state_change_seq": 3},
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w2:p1", "name": "dev2", "state_change_seq": 11,
     "agent_session": {"agent": "claude", "kind": "name", "value": "dev2"},
     "workspace_id": "w2"},
    {"agent": "codex", "agent_status": "blocked", "pane_id": "w2:p2", "name": "rev", "state_change_seq": 4},
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w3:p1", "name": "q", "state_change_seq": 2},
    {"agent": "pi", "agent_status": "blocked", "pane_id": "w3:p2", "state_change_seq": 5},
    {"agent": "codex", "agent_status": "working", "pane_id": "w4:p1", "state_change_seq": 9},
    {"agent": "claude", "agent_status": "idle", "pane_id": "w4:p2", "state_change_seq": 1},
    {"agent": "gemini", "agent_status": "done", "pane_id": "w5:p1", "state_change_seq": 1},
]
TEXTS = {
    "w1:p1": CLAUDE_WEEKLY,
    "w1:p2": CODEX_USAGE,
    "w2:p1": CLAUDE_PERMISSION,
    "w2:p2": CODEX_PERMISSION,
    "w3:p1": CLAUDE_QUESTION,
    "w3:p2": "pi thinking...\n",
    "w4:p1": CODEX_USAGE,
    "w4:p2": OLD_LIMIT_THEN_WORK,
    "w5:p1": "",
}


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


def attempt(fn: Callable[[], object]) -> object:
    """fn's result, or the name of what it raised, so a check names it."""
    try:
        return fn()
    except (ArithmeticError, AttributeError, LookupError, OSError, TypeError, ValueError) as e:
        return f"raised {type(e).__name__}"


panes = {p.pane: p for p in hm.panes_of(AGENTS, TEXTS.__getitem__)}
check("claude weekly-limit dialog on an idle pane is a blocked usage_limit",
      (panes["w1:p1"].status, panes["w1:p1"].reason, panes["w1:p1"].blocked), ("idle", "usage_limit", True))
check("codex usage-limit line on an idle pane is a blocked usage_limit",
      (panes["w1:p2"].reason, panes["w1:p2"].blocked), ("usage_limit", True))
check("claude permission prompt", panes["w2:p1"].reason, "permission_prompt")
check("codex permission prompt", panes["w2:p2"].reason, "permission_prompt")
check("claude question", panes["w3:p1"].reason, "question")
check("blocked with an unrecognised tail is other", panes["w3:p2"].reason, "other")
check("a working pane is never read nor blocked", (panes["w4:p1"].reason, panes["w4:p1"].blocked), ("", False))
check("a limit scrolled out of the tail does not count", (panes["w4:p2"].reason, panes["w4:p2"].blocked), ("", False))
check("an unknown harness is other", panes["w5:p1"].harness, "other")

listed = list(panes.values())
unread = [hm.Pane(**{**vars(p), "reason": ""}) if p.pane == "w1:p1" else p for p in listed]
turned = hm.since(listed, hm.since(unread, {}, 0), 7200)
check("an idle pane whose tail turns usage-limit under the same seq is blocked from first sight, not from its idle clock",
      'herdr_pane_blocked_seconds{pane="w1:p1",name="dev1",harness="claude",role="worker"} 0'
      in hm.render(True, listed, turned, 7200).splitlines(), True)
flap = hm.since(listed, hm.since(unread, turned, 7500), 7800)
check("a run whose pane read fails does not restart the blocked clock",
      'herdr_pane_blocked_seconds{pane="w1:p1",name="dev1",harness="claude",role="worker"} 600'
      in hm.render(True, listed, flap, 7800).splitlines(), True)
first = hm.since(listed, {"w4:p2": {"seq": 1, "idle": 0}}, 1000)
check("a blocked, idle or done pane starts its clock at first sight; a working one leaves the state",
      sorted(first), ["w1:p1", "w1:p2", "w2:p1", "w2:p2", "w3:p1", "w3:p2", "w4:p2", "w5:p1"])
check("an idle pane that keeps its seq keeps its clock", first["w4:p2"], {"seq": 1, "idle": 0})
check("a done pane is clocked", first["w5:p1"], {"seq": 1, "idle": 1000})
check("first sight is now", first["w2:p1"], {"seq": 11, "blocked": 1000})
moved = [hm.Pane(**{**vars(p), "seq": p.seq + 1}) if p.pane == "w2:p2" else p for p in listed]
second = hm.since(moved, first, 1600)
check("the same seq keeps its clock", second["w2:p1"]["blocked"], 1000)
check("a new seq restarts the clock", second["w2:p2"], {"seq": 5, "blocked": 1600})

text = hm.render(True, listed, second, 1600)
for line in [
    "herdr_server_up 1",
    'herdr_panes{harness="claude",status="idle",reason="usage_limit"} 1',
    'herdr_panes{harness="codex",status="idle",reason="usage_limit"} 1',
    'herdr_panes{harness="claude",status="blocked",reason="permission_prompt"} 1',
    'herdr_panes{harness="codex",status="blocked",reason="permission_prompt"} 1',
    'herdr_panes{harness="claude",status="blocked",reason="question"} 1',
    'herdr_panes{harness="pi",status="blocked",reason="other"} 1',
    'herdr_panes{harness="codex",status="working",reason=""} 1',
    'herdr_panes{harness="claude",status="idle",reason=""} 1',
    'herdr_pane_blocked_seconds{pane="w2:p1",name="dev2",harness="claude",role="worker"} 600',
    'herdr_pane_blocked_seconds{pane="w2:p2",name="rev",harness="codex",role="worker"} 0',
    'herdr_pane_blocked_seconds{pane="w1:p2",name="",harness="codex",role="worker"} 600',
    'herdr_pane_idle_seconds{pane="w4:p2",name="",harness="claude",status="idle",role="worker"} 1600',
    'herdr_pane_idle_seconds{pane="w5:p1",name="",harness="other",status="done",role="worker"} 600',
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
check("an unreadable workspace list is empty, so every pane but a pi-view one is a worker",
      [Listing(t).workspaces() for t in (None, "not json", '{"result": {"workspaces": 3}}')], [{}, {}, {}])
role_text = hm.render(True, roles, hm.since(roles, {}, 0), 700).splitlines()
for line in [
    'herdr_pane_blocked_seconds{pane="w0:p1",name="",harness="claude",role="coordinator"} 700',
    'herdr_pane_blocked_seconds{pane="w9:p7",name="",harness="pi",role="viewer"} 700',
    'herdr_pane_idle_seconds{pane="w0:p2",name="",harness="claude",status="done",role="coordinator"} 700',
    'herdr_pane_blocked_seconds{pane="w8:p1",name="a3-pi1",harness="pi",role="worker"} 700',
]:
    check(f"textfile has {line}", line in role_text, True)
check("a label with a lone surrogate renders as valid UTF-8, the surrogate as ?", attempt(lambda: hm.label("w\ud800x")), "w?x")
odd = hm.Pane(pane="w6:p1", name="", harness="claude", status="idle", seq=1, reason="", session='a"b\\c\nd\udcff')
check("a pane's session is escaped in herdr_pane_info and stays valid UTF-8",
      attempt(lambda: [line for line in hm.render(True, [odd], {}, 0).splitlines() if line.startswith("herdr_pane_info{")]),
      ['herdr_pane_info{pane="w6:p1",name="",harness="claude",session="a\\"b\\\\c\\nd?"} 1'])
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
    check("end to end: a pane's info carries its agent session id, and a pane without one, or with another kind, an empty session",
          [line for line in ('herdr_pane_info{pane="w1:p1",name="dev1",harness="claude",session="8a543a8b-f394"} 1',
                             'herdr_pane_info{pane="w1:p2",name="",harness="codex",session=""} 1',
                             'herdr_pane_info{pane="w2:p1",name="dev2",harness="claude",session=""} 1')
           if line not in out.read_text().splitlines()], [])
    check("end to end: the state file holds the six blocked and two idle or done panes",
          len(json.loads(state.read_text())), 8)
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
