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
CLAUDE_SHELLS = """\
✻ Crunched for 33s · done 10:32 AM · 11 shells still running
────────────────────
❯
────────────────────
  ~/scratch/fx3 on pool/safe-reassign Opus 5.5 ctx 29%
  ⏵⏵ bypass permissions on · 11 shells · ↓ to manage
  ● main
  ◯ general-purpose  waiting on 10 shells · Port #1714
"""
CLAUDE_SHELLS_OVER = """\
✻ Crunched for 33s · done 10:32 AM · 1 shell still running
────────────────────
❯
────────────────────
  ⏵⏵ bypass permissions on (shift+tab to cycle)
"""
OLD_LIMIT_THEN_WORK = "You've hit your weekly limit · resets Dec 24\n" + "\n".join(
    f"line {i}" for i in range(30)) + "\n> \n"

AGENTS = [
    {"agent": "claude", "agent_status": "idle", "pane_id": "w1:p1", "name": "dev1", "state_change_seq": 7},
    {"agent": "codex", "agent_status": "idle", "pane_id": "w1:p2", "state_change_seq": 3},
    {"agent": "claude", "agent_status": "blocked", "pane_id": "w2:p1", "name": "dev2", "state_change_seq": 11,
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
waiting = hm.panes_of([{"agent": "claude", "agent_status": "done", "pane_id": p, "state_change_seq": 1}
                        for p in ("w6:p1", "w6:p2")], {"w6:p1": CLAUDE_SHELLS, "w6:p2": CLAUDE_SHELLS_OVER}.__getitem__)
check("a done pane whose status bar counts shells is idle and waiting on them; a turn footer naming shells since ended is not",
      [(p.idle, p.shells) for p in waiting], [(True, True), (True, False)])
check("the idle series says which pane waits on its shells",
      [line.split(" ")[0][-11:] for line in hm.render(True, waiting, hm.since(waiting, {}, 0), 60).splitlines()
       if line.startswith("herdr_pane_idle_seconds{")], ['shells="1"}', 'shells="0"}'])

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
    'herdr_pane_idle_seconds{pane="w4:p2",name="",harness="claude",status="idle",role="worker",shells="0"} 1600',
    'herdr_pane_idle_seconds{pane="w5:p1",name="",harness="other",status="done",role="worker",shells="0"} 600',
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
    'herdr_pane_idle_seconds{pane="w0:p2",name="",harness="claude",status="done",role="coordinator",shells="0"} 700',
    'herdr_pane_blocked_seconds{pane="w8:p1",name="a3-pi1",harness="pi",role="worker"} 700',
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
    check("end to end: the state file holds the six blocked and two idle or done panes, and the driver pane w2:p1",
          sorted(k for k in json.loads(state.read_text()) if k.startswith("driver:")), ["driver:w2:p1"])
    check("end to end: eight slot clocks beside it", len(json.loads(state.read_text())), 9)
    check("end to end: the coordinator pane is a blocked driver pane",
          'herdr_driver_pane_state{pane="w2:p1",name="dev2",harness="claude",role="coordinator",state="blocked"} 1'
          in out.read_text().splitlines(), True)
    check("end to end: no --unmatched, no unmatched series", "factory_unmatched_total" in out.read_text(), False)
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
    check("a run that lists agents lists workspaces once, also when every pane works (a working driver pane is judged)",
          ((Path(tmp) / "busy.workspace-calls").read_text(), (Path(tmp) / "herdr.workspace-calls").read_text()),
          ("1", "1"))
    empty = Path(tmp) / "empty"
    empty.write_text(f"""#!{sys.executable}
import json, sys
if sys.argv[1:3] == ["agent", "list"]:
    print(json.dumps({{"result": {{"agents": []}}}}))
elif sys.argv[1:3] == ["workspace", "list"]:
    open(sys.argv[0] + ".workspace-calls", "a").write("1")
""")
    empty.chmod(0o755)
    subprocess.run([*run[:-1], empty], check=True)
    check("a run whose agent list is empty lists no workspaces", (Path(tmp) / "empty.workspace-calls").exists(), False)
    for extra in ("busy", "empty", "busy.workspace-calls", "herdr.workspace-calls"):
        os.remove(Path(tmp) / extra)
    check("no temp file left behind", sorted(os.listdir(tmp)), ["down", "herdr", "herdr.prom", "state.json"])

CLAUDE_TYPED = """\
✻ Running nix build .#checks.x86_64-linux.herdr-metrics
────────────────────
❯ gh pr view 2098 --json state
────────────────────
  ⏵⏵ bypass permissions on (shift+tab to cycle)
"""
CLAUDE_PROMPT_IN_HISTORY = """\
> earlier brief, already sent
✻ Running nix build
────────────────────
❯\u00a0
────────────────────
  ⏵⏵ bypass permissions on (shift+tab to cycle)
"""
DRIVER_SPACES = {"wc": "coordinator", "wd": "drivers", "ws": "dev1", "wp": "pi2"}
DRIVER_AGENTS = [
    {"agent": "claude", "agent_status": "blocked", "pane_id": "wc:p1", "workspace_id": "wc", "state_change_seq": 1},
    {"agent": "claude", "agent_status": "working", "pane_id": "wd:p1", "workspace_id": "wd", "state_change_seq": 2,
     "name": "typer"},
    {"agent": "claude", "agent_status": "working", "pane_id": "wd:p2", "workspace_id": "wd", "state_change_seq": 3},
    {"agent": "claude", "agent_status": "done", "pane_id": "wd:p3", "workspace_id": "wd", "state_change_seq": 4,
     "name": "rev1"},
    {"agent": "claude", "agent_status": "done", "pane_id": "wd:p4", "workspace_id": "wd", "state_change_seq": 5,
     "name": "rev1"},
    {"agent": "codex", "agent_status": "idle", "pane_id": "wd:p5", "workspace_id": "wd", "state_change_seq": 6,
     "name": "rev2"},
    {"agent": "pi", "agent_status": "unknown", "pane_id": "wd:p6", "workspace_id": "wd", "state_change_seq": 7},
    {"agent": "claude", "agent_status": "idle", "pane_id": "ws:p1", "workspace_id": "ws", "state_change_seq": 1,
     "name": "dev1"},
    {"agent": "pi", "agent_status": "working", "pane_id": "wp:p1", "workspace_id": "wp", "state_change_seq": 1},
    {"agent": "claude", "agent_status": "idle", "pane_id": "wx:p1", "workspace_id": "wx", "state_change_seq": 1},
]
DRIVER_TEXTS = {"wc:p1": CLAUDE_PERMISSION, "wd:p1": CLAUDE_TYPED, "wd:p2": CLAUDE_PROMPT_IN_HISTORY,
                "wd:p3": CLAUDE_SHELLS, "wd:p4": CLAUDE_SHELLS_OVER, "wd:p5": "› \n", "wd:p6": "",
                "ws:p1": CLAUDE_TYPED, "wp:p1": CLAUDE_TYPED, "wx:p1": ""}
reads: list[str] = []


def driver_read(pane: str) -> str:
    reads.append(pane)
    return DRIVER_TEXTS[pane]


dpanes = hm.panes_of(DRIVER_AGENTS, driver_read, DRIVER_SPACES)
check("a working driver pane's tail is read, a working slot pane's is not",
      ("wd:p1" in reads, "wd:p2" in reads, "wp:p1" in reads), (True, True, False))
check("only panes in a listed workspace that is not a slot's are driver panes",
      [p.pane for p in dpanes if p.driver], ["wc:p1", "wd:p1", "wd:p2", "wd:p3", "wd:p4", "wd:p5", "wd:p6"])
check("a working driver pane keeps the old series: a usage-limit line in a working tail does not block it",
      [p.reason for p in hm.panes_of([{**DRIVER_AGENTS[1]}], {"wd:p1": CLAUDE_WEEKLY}.__getitem__, DRIVER_SPACES)],
      [""])
with tempfile.TemporaryDirectory() as rev:
    box = Path(rev) / "rev1-outbox"
    (box / "posted" / "old").mkdir(parents=True)
    (box / "drafts").mkdir()
    (box / "posted" / "a.md").write_text("x")
    (box / "posted" / "old" / "b.md").write_text("x")
    (box / "c.md").write_text("x")
    (box / "drafts" / "d.md").write_text("x")
    (box / "drafts" / "posted").mkdir()
    (box / "drafts" / "posted" / "e.md").write_text("x")
    os.utime(box / "c.md", (1000, 1000))
    os.utime(box / "drafts" / "d.md", (1500, 1500))
    os.utime(box / "drafts" / "posted" / "e.md", (1800, 1800))
    (Path(rev) / "rev2-outbox" / "posted").mkdir(parents=True)
    (Path(rev) / "rev2-outbox" / "posted" / "f.md").write_text("x")
    (Path(rev) / "notes").mkdir()
    (Path(rev) / "notes" / "g.md").write_text("x")
    (Path(rev) / "loose-outbox").write_text("x")
    boxes = hm.outboxes(rev, 2000)
check("outbox counting skips the posted/ subtree, counts nested files, ages from the oldest pending file",
      boxes, {"rev1": (3, 1000), "rev2": (0, 0)})
check("a missing rev directory is no outboxes", hm.outboxes("/nonexistent/rev", 0), {})
old = {"wg:p1": {"state": "idle", "since": 100, "name": "gone1", "harness": "codex", "role": "worker",
                 "workspace": "drivers"},
       "wh:p1": {"state": "gone", "since": 1000 - hm.GONE_FOR, "name": "", "harness": "pi", "role": "worker",
                 "workspace": "drivers"},
       "wd:p5": {"state": "idle", "since": 400, "name": "rev2", "harness": "codex", "role": "worker",
                 "workspace": "drivers"},
       "wd:p1": {"state": "working", "since": 400, "name": "typer", "harness": "claude", "role": "worker",
                 "workspace": "drivers"},
       "ws:p1": {"state": "idle", "since": 400}}
records, rows = hm.drivers(dpanes, old, boxes, 1000)
check("one driver state per fixture, first that fits wins",
      [(d.pane, d.state) for d in rows],
      [("wc:p1", "blocked"), ("wd:p1", "typed"), ("wd:p2", "working"), ("wd:p3", "waiting_shell"),
       ("wd:p4", "done_outbox"), ("wd:p5", "idle"), ("wd:p6", "unmatched"), ("wg:p1", "gone")])
check("a gone pane is kept from the first run that missed it; one gone an hour is dropped; a slot pane is dropped",
      (records["wg:p1"]["since"], "wh:p1" in records, "ws:p1" in records), (1000, False, False))
check("a pane that keeps its state keeps its clock, a state change restarts it",
      {d.pane: d.seconds for d in rows if d.pane in ("wd:p5", "wd:p1", "wc:p1")},
      {"wc:p1": 0, "wd:p1": 0, "wd:p5": 600})
later, rows2 = hm.drivers(dpanes, records, boxes, 1300)
check("seconds in state run on across runs", {d.pane: d.seconds for d in rows2 if d.pane in ("wd:p1", "wg:p1")},
      {"wd:p1": 300, "wg:p1": 300})
unlisted = hm.panes_of(DRIVER_AGENTS, DRIVER_TEXTS.__getitem__, {})
kept, none = hm.drivers(unlisted, records, boxes, 1300)
check("with no workspace list a listed pane's record is kept as it was and only the gone pane is reported",
      (kept["wd:p1"], [d.pane for d in none]), (records["wd:p1"], ["wg:p1"]))
dtext = hm.render(True, dpanes, hm.since(dpanes, {}, 1000), 1000, rows, boxes, {})
for line in [
    'herdr_driver_pane_state{pane="wc:p1",name="",harness="claude",role="coordinator",state="blocked"} 1',
    'herdr_driver_pane_state{pane="wd:p1",name="typer",harness="claude",role="worker",state="typed"} 1',
    'herdr_driver_pane_state_seconds{pane="wd:p5",name="rev2",harness="codex",role="worker",state="idle"} 600',
    'herdr_driver_pane_state{pane="wg:p1",name="gone1",harness="codex",role="worker",state="gone"} 1',
    'herdr_driver_pane_outbox_pending{pane="wd:p4",name="rev1",harness="claude",role="worker"} 3',
    'herdr_driver_pane_outbox_pending{pane="wd:p5",name="rev2",harness="codex",role="worker"} 0',
    'herdr_outbox_pending_files{outbox="rev1"} 3',
    'herdr_outbox_oldest_seconds{outbox="rev1"} 1000',
    'herdr_outbox_oldest_seconds{outbox="rev2"} 0',
    "# TYPE factory_unmatched_total counter",
    'factory_unmatched_total{machine="driver_pane",kind="pane_state"} 0',
]:
    check(f"textfile has {line}", line in dtext.splitlines(), True)
check("slot panes have no driver series",
      [line for line in dtext.splitlines() if line.startswith("herdr_driver_pane") and ('"ws:p1"' in line or '"wp:p1"' in line)], [])
check("no pane text in the driver series", any(w in dtext for w in ("gh pr", "proceed", "nix build")), False)
once = hm.count_unmatched({}, dpanes, rows, 50.0)
twice = hm.count_unmatched(once, dpanes, rows2, 60.0)
check("one pane in no state counts once across two runs and keeps the first example",
      (twice[hm.UNMATCHED_KEY]["count"], twice[hm.UNMATCHED_KEY]["first"], twice[hm.UNMATCHED_KEY]["at"],
       twice[hm.UNMATCHED_KEY]["seen"]), (1, "wd:p6 status=unknown harness=pi", 50.0, ["wd:p6#7"]))
moved_seq = [hm.Pane(**{**vars(p), "seq": 8}) if p.pane == "wd:p6" else p for p in dpanes]
thrice = hm.count_unmatched(twice, moved_seq, rows2, 70.0)
check("a new state_change_seq is a new observation, the first example stays",
      (thrice[hm.UNMATCHED_KEY]["count"], thrice[hm.UNMATCHED_KEY]["first"]), (2, "wd:p6 status=unknown harness=pi"))
check("the counter renders the store's count",
      'factory_unmatched_total{machine="driver_pane",kind="pane_state"} 2'
      in hm.render(True, [], {}, 0, [], {}, thrice).splitlines(), True)

with tempfile.TemporaryDirectory() as tmp:
    fake = Path(tmp) / "herdr"
    fake.write_text(f"""#!{sys.executable}
import json, sys
agents, texts = json.loads({json.dumps(json.dumps(DRIVER_AGENTS))}), json.loads({json.dumps(json.dumps(DRIVER_TEXTS))})
if sys.argv[1:3] == ["agent", "list"]:
    print(json.dumps({{"result": {{"agents": agents}}}}))
elif sys.argv[1:3] == ["workspace", "list"]:
    spaces = {json.dumps(DRIVER_SPACES)}
    print(json.dumps({{"result": {{"workspaces": [{{"workspace_id": k, "label": v}} for k, v in spaces.items()]}}}}))
elif sys.argv[1:3] == ["pane", "read"]:
    sys.stdout.write(texts[sys.argv[3]])
""")
    fake.chmod(0o755)
    down = Path(tmp) / "down"
    down.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
    down.chmod(0o755)
    out, state, store = Path(tmp) / "herdr.prom", Path(tmp) / "state.json", Path(tmp) / "unmatched.json"
    run = [sys.executable, HERE / "herdr-metrics.py", "--out", out, "--state", state, "--unmatched", store,
           "--rev", Path(tmp) / "rev", "--herdr"]
    state.write_text(json.dumps({"ws:p1": {"seq": 1, "idle": 5}, "w1:p1": {"seq": 7, "idle": 5}}))
    store.write_text("{not json")
    bad = subprocess.run([*run, fake], check=True, capture_output=True, text=True)
    check("end to end: a malformed unmatched store restarts with one line on stderr", len(bad.stderr.splitlines()), 1)
    subprocess.run([*run, fake], check=True)
    loaded = json.loads(state.read_text())
    check("end to end: an old state file still loads and its slot clock is kept beside the driver records",
          ("driver:wd:p1" in loaded, loaded.get("ws:p1"), "w1:p1" in loaded), (True, {"seq": 1, "idle": 5}, False))
    check("end to end: the unmatched pane counts once over two runs",
          'factory_unmatched_total{machine="driver_pane",kind="pane_state"} 1' in out.read_text().splitlines(), True)
    check("end to end: the store follows the contract",
          sorted(json.loads(store.read_text())[hm.UNMATCHED_KEY]), ["at", "count", "first", "seen"])
    kept_state, kept_store = state.read_text(), store.read_text()
    subprocess.run([*run, down], check=True)
    check("end to end: server down writes no driver series, keeps the state and the counter, still emits it",
          ("herdr_driver_pane_state{" in out.read_text(), state.read_text(), store.read_text(),
           'factory_unmatched_total{machine="driver_pane",kind="pane_state"} 1' in out.read_text().splitlines()),
          (False, kept_state, kept_store, True))
    check("end to end: no temp file left behind", sorted(os.listdir(tmp)),
          ["down", "herdr", "herdr.prom", "state.json", "unmatched.json"])
