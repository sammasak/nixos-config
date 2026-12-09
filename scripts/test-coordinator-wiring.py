import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib

import gate_probe

COORDINATOR_FILES = {".claude/agents/coordinator.md"}


def commands(text):
    """A rendered script without its comment lines: a flag named in a comment is not one the script passes."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def check(condition, message):
    if not condition:
        print(f"FAIL (scripts/{__file__.rsplit('/', 1)[-1]}): {message}")
        sys.exit(1)
    print(f"PASS: {message}")


def pool_check(pool):
    """lenovo's exec-pool runs acer's over ssh: a fake ssh records the command line, which acer's login shell (fish) and
    bash must both split back into the caller's arguments, the prompt on stdin as --prompt-file -."""
    fake = pathlib.Path(tempfile.mkdtemp())
    (fake / "ssh").write_text("#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read()}))\nsys.exit(75)\n")
    (fake / "ssh").chmod(0o755)
    env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}")
    run = lambda *a: subprocess.run([pool, *a], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    prompt = "it's a \"test\"\n$HOME `id` \\ ; (x) # y"
    args = ["submit", "--agent", "claude", "--repo", "https://github.com/a/b", "--rev", "0" * 40, "--workdir", "a b/$c",
            "--key", "coord:a/b#1@" + "0" * 40, "--prompt", prompt, "--model", "opus"]
    r = run(*args)
    seen = json.loads(r.stdout)
    want = ["/run/current-system/sw/bin/exec-pool", *args[:11], "--prompt-file", "-", "--model", "opus"]
    check(r.returncode == 75 and seen["argv"][:6] == ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "acer-swift"] and seen["stdin"] == prompt,
          f"exec-pool submit runs over ssh to acer in batch mode, exits as the remote did, the prompt byte for byte on stdin (got {r.returncode}, {seen})")
    line = " ".join(seen["argv"][6:])
    for shell in ("fish", "bash"):
        split = subprocess.run([shell, "-c", "printf '%s\\0' " + line], capture_output=True, text=True, check=True).stdout.split("\0")[:-1]
        check(split == want, f"{shell} splits the remote command back into the arguments, --prompt as --prompt-file - (got {split})")
    r = run("status", "cli-0123456789abcdef")
    check(json.loads(r.stdout)["argv"][6:] == ["/run/current-system/sw/bin/exec-pool", "'status'", "'cli-0123456789abcdef'"]
          and json.loads(r.stdout)["stdin"] == "" and r.returncode == 75,
          "a read passes its id quoted, the caller's stdin not forwarded, and exits as the remote did")
    (fake / "prompt.md").write_text(prompt + "\n")
    r = subprocess.run([pool, *args[:11], "--prompt-file", str(fake / "prompt.md")], env=env, capture_output=True, text=True)
    check(json.loads(r.stdout)["stdin"] == prompt + "\n" and json.loads(r.stdout)["argv"][-2:] == ["'--prompt-file'", "'-'"],
          "--prompt-file PATH is read on this host and sent as stdin, never resolved on the queue's host")
    # every verb the skills pool:* tasks call goes through unchanged: start and send with the prompt on stdin, wait with
    # its timeout, the sessions listing and work:status's one list call
    for verb in (["start", *args[1:11]], ["send", "cli-0123456789abcdef"]):
        r = run(*verb, "--prompt", prompt)
        seen = json.loads(r.stdout)
        check(r.returncode == 75 and seen["stdin"] == prompt
              and seen["argv"][6:] == ["/run/current-system/sw/bin/exec-pool", *(f"'{a}'" for a in verb), "'--prompt-file'", "'-'"],
              f"exec-pool {verb[0]} reaches acer's CLI with its arguments quoted and the prompt on stdin (got {seen})")
    for verb in (["wait", "cli-0123456789abcdef", "--timeout", "60"], ["sessions"], ["sessions", "--gc"], ["list", "--limit", "200"]):
        seen = json.loads(run(*verb).stdout)
        check(seen["argv"][6:] == ["/run/current-system/sw/bin/exec-pool", *(f"'{a}'" for a in verb)] and seen["stdin"] == "",
              f"exec-pool {' '.join(verb)} reaches acer's CLI as given, no stdin forwarded (got {seen})")
    for bad in ("a'b", "a\\b"):
        r = run("status", bad)
        check(r.returncode == 2 and r.stdout == "", f"an argument holding ' or \\ ({bad!r}) is refused before ssh")


def main():
    P = gate_probe.section("coordinator-wiring")
    skills = pathlib.Path(P["skills"])
    role_path = skills / "agents/coordinator/ROLE.md"
    front = json.loads(subprocess.run(["yq", "--front-matter=extract", "-o=json", ".", str(role_path)],
                                      check=True, capture_output=True, text=True).stdout)
    role_skills = front["skills"]

    common = (skills / "task-modules/common.nix").read_text()
    check("mayApprove = lib.mkOption { type = t.bool;" in common and "approvalDecision = lib.mkOption { type = t.nullOr t.str;" in common
          and "panes = lib.mkOption { type = t.str;" in common,
          "the pinned skills input declares coordinator.mayApprove (bool), approvalDecision (nullable string) and panes (comma string) (skills#53, #54), the types the fixed options use")
    changed = (skills / "agents/coordinator/changed.nix").read_text()
    check("options.coordinator.interactiveQuietSeconds = lib.mkOption {" in changed and "type = lib.types.ints.unsigned;" in changed.split("interactiveQuietSeconds", 1)[1][:200],
          "the pinned skills input declares coordinator.interactiveQuietSeconds (unsigned int, skills#66), the type lenovo's flag uses")

    pool_module = (skills / "task-modules/pool.nix").read_text()
    check("options.coordinator.poolCommand = lib.mkOption {" in pool_module and "type = lib.types.nullOr lib.types.str;" in pool_module,
          "the pinned skills input declares coordinator.poolCommand (nullable string, skills#150), the type lenovo's flag uses")
    check(all(f'"{t}" = {{' in pool_module for t in ("pool:start", "pool:send", "pool:wait")),
          "the pinned skills input has the session tasks the wake prompt dispatches with (pool:start, pool:send, pool:wait; skills#162)")
    check("poolCommand} list --limit" in (skills / "agents/coordinator/tasks.nix").read_text(),
          "the pinned skills work:status reads session states with one exec-pool list call, the verb the wrapper test covers")
    pools = set(re.findall(r"--option coordinator\.poolCommand:string (/nix/store/[a-z0-9]+-exec-pool/bin/exec-pool)", P["script"] or ""))
    check(len(pools) == 1, f"lenovo passes one exec-pool wrapper as coordinator.poolCommand (got {pools})")
    pool = pools.pop()
    pool_check(pool)

    # the heavy-build guard: on the deployer alone, named as the hook's argument, between check-loop and the shunt hook
    guard = skills / "hooks/check-heavy-build.py"
    on_lenovo = [c for c in P["bashHooks"]["lenovo"] if "check-heavy-build.py" in c]
    on_acer = [c for c in P["bashHooks"]["acer-swift"] if "check-heavy-build.py" in c]
    check(guard.exists(), f"the pinned skills input carries {guard.name}, the guard lenovo registers")
    names = [c.split(" ")[-2 if "check-heavy-build.py" in c else -1].rsplit("/", 1)[-1] for c in P["bashHooks"]["lenovo"]]
    check(len(on_lenovo) == 1 and on_lenovo[0].endswith(f" {guard} {P['deployer']}") and "/bin/python3 " in on_lenovo[0]
          and not on_acer and P["deployer"] == "lenovo-21CB001PMX",
          f"lenovo alone runs check-heavy-build.py with the deployer's hostname as its argument (lenovo {on_lenovo}, acer {on_acer})")
    check(names.index("check-loop.sh") < names.index("check-heavy-build.py")
          and all(names.index("check-heavy-build.py") < i for i, n in enumerate(names) if n.startswith("shunt-")),
          f"the guard runs after check-loop.sh and before the shunt hook ({names})")
    blocked = subprocess.run(on_lenovo[0], shell=True, capture_output=True, text=True,
                             input='{"tool_input":{"command":"devenv tasks run nixos:qa"}}',
                             env=dict(os.environ, CHECK_HEAVY_BUILD_TEST_HOST=P["deployer"]))
    passed = subprocess.run(on_lenovo[0], shell=True, capture_output=True, text=True,
                            input='{"tool_input":{"command":"devenv tasks run nixos:qa"}}',
                            env=dict(os.environ, CHECK_HEAVY_BUILD_TEST_HOST="acer-swift"))
    check(blocked.returncode == 2 and "BLOCKED: heavy build" in blocked.stderr and passed.returncode == 0,
          f"the registered command refuses nixos:qa under lenovo's hostname as the kernel spells it and passes on acer ({blocked.returncode}, {passed.returncode})")

    lenovo, acer = set(P["files"]["lenovo"]), set(P["files"]["acer-swift"])
    check(COORDINATOR_FILES <= lenovo, "lenovo links the Claude and Codex coordinator adapters")
    # the same options for an interactive session: devenv.local.nix in the checkout, evaluated as Nix so a malformed value
    # fails here, not at the Coordinator's next act; nothing else is written into the checkout
    local_cfg = P["local"]
    check(local_cfg == {"coordinator": {"mayApprove": True, "approvalDecision": "https://github.com/sammasak/skills/issues/28#issuecomment-6629911996",
                                        "panes": "lenovo-21CB001PMX/wM:p1", "poolCommand": pool}},
          f"lenovo's devenv.local.nix carries exactly the delegation, the decision comment and the Coordinator pane the wrappers pass (got {local_cfg})")
    check([f for f in lenovo if f.startswith("claude-code-skills/")] == ["claude-code-skills/devenv.local.nix"]
          and not any(f.startswith("claude-code-skills/") for f in acer),
          "devenv.local.nix is the only file Home Manager writes into the checkout, and only on lenovo")
    check(not COORDINATOR_FILES & acer, "acer, a worker, links no coordinator adapter")
    check(".claude/agents/quality.md" in acer, "acer keeps the other role adapters")
    for name in role_skills:
        check(f".agents/skills/{name}" in lenovo, f"lenovo's Codex has the coordinator skill {name}")
        check(f".agents/skills/{name}" not in acer, f"acer's Codex does not get the coordinator skill {name}")

    for host, files in (("lenovo", lenovo), ("acer-swift", acer)):
        check(not any(f.startswith(".codex/agents/") for f in files),
              f"{host} links nothing into ~/.codex/agents (Codex refuses a symlinked role file at spawn)")

    lenovo_cfg, acer_cfg = tomllib.loads(P["codex"]["lenovo"]), tomllib.loads(P["codex"]["acer-swift"])
    for host, cfg in (("lenovo", lenovo_cfg), ("acer-swift", acer_cfg)):
        check("model" not in cfg, f"{host}'s Codex config pins no model (the account default applies)")
    check("coordinator" not in acer_cfg.get("agents", {}), "acer's Codex declares no coordinator agent")

    role_file = lenovo_cfg.get("agents", {}).get("coordinator", {}).get("config_file", "")
    check(role_file == str(skills / "agents/coordinator/codex.toml"),
          "lenovo declares agents.coordinator.config_file as the shipped codex.toml in the pinned input")
    # Codex re-reads config_file at spawn with O_NOFOLLOW (codex-rs/exec-server/src/regular_file.rs, rust-v0.162.1)
    fd = os.open(role_file, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as f:
        agent = tomllib.loads(f.read())
    check(True, "the role file opens with O_NOFOLLOW, as Codex reads it at spawn")
    check(agent["name"] == "coordinator", "the Codex agent is named coordinator")
    check("agents/coordinator/ROLE.md" in agent["developer_instructions"], "the Codex instructions point at the pinned ROLE.md")
    check(agent["description"].strip() != "", "the Codex agent has a description")

    lenovo_timers, acer_timers = P["timers"]["lenovo"], P["timers"]["acer-swift"]
    lenovo_services = P["services"]
    check("coordinator-wakeup" in lenovo_timers and "coordinator-wakeup" in lenovo_services,
          "lenovo has the coordinator-wakeup timer and service")
    check("coordinator-wakeup" not in acer_timers, "acer, a worker, has no coordinator-wakeup timer")
    timer = lenovo_timers["coordinator-wakeup"]["Timer"]
    check(timer["Unit"] == "coordinator-wakeup.service" and timer["OnUnitInactiveSec"] == "20min",
          "the timer re-arms 20min after the service went inactive (never while a session runs; #1232: 15 to 30 min)")
    service = lenovo_services["coordinator-wakeup"]["Service"]
    exec_start = service["ExecStart"] if isinstance(service["ExecStart"], list) else [service["ExecStart"]]
    check(service["Type"] == "oneshot" and len(exec_start) == 1 and exec_start[0].endswith("/bin/coordinator-wakeup"),
          "the service is a oneshot running the coordinator-wakeup script")
    check(any(e.startswith("PATH=/run/current-system/sw/bin:") for e in service["Environment"]),
          "the service sees devenv and claude through the system and user profiles")
    wakeup, script = P["wakeup"], P["script"]
    check('devenv tasks run coord:changed --input-json \'{"consume":true}\'' in script, "the timer runs coord:changed in its consuming form")
    # the owner's skills config for the host rides on every devenv call as fixed --option flags (sam.herdr.coordinatorWakeup);
    # the exact flags are the contract: the delegation, the decision it cites, the Coordinator's pane
    OPTS = ("--option coordinator.mayApprove:bool true --option coordinator.approvalDecision:string "
            "'https://github.com/sammasak/skills/issues/28#issuecomment-6629911996' --option coordinator.panes:string lenovo-21CB001PMX/wM:p1"
            " --option coordinator.interactiveQuietSeconds:int 600 --option coordinator.poolCommand:string " + pool)
    check('devenv tasks run coord:changed --input-json \'{"consume":true}\' ' + OPTS + " >" in script,
          "the timer's coord:changed carries the host's fixed skills options: delegated approval citing the owner's decision comment, the Coordinator's pane")
    check(commands(script).count("--option coordinator.interactiveQuietSeconds:int 600") == commands(script).count("--option coordinator.mayApprove:bool true"),
          "lenovo's interactiveQuietSeconds (600) rides on every devenv call beside the delegation flags (skills#66: no wake while the interactive Coordinator works)")
    # the report timers ride on the wake-up's enable and gate; their job's week rule is scripts/test-coordinator-report.py
    for name, mode, cal in (("coordinator-report-daily", "daily", "*-*-* 03:00"), ("coordinator-report-fortnight", "fortnight", "Mon 07:00")):
        t = lenovo_timers.get(name, {}).get("Timer", {})
        check(t.get("OnCalendar") == cal and t.get("Persistent") is True and name not in acer_timers,
              f"lenovo alone has the {name} timer, {cal}, Persistent (got {t})")
        svc = lenovo_services.get(name, {}).get("Service", {})
        check(svc.get("Type") == "oneshot" and svc.get("ExecStart") in (want := f"{P['report']}/bin/coordinator-report {mode}", [want])
              and svc.get("MemoryMax") == "2G" and any(e.startswith("PATH=/run/current-system/sw/bin:") for e in svc.get("Environment", [])),
              f"{name} is a memory-bounded oneshot running coordinator-report {mode}, devenv from the profiles (got {svc})")
    check("coordinator-report-daily.service" in lenovo_services["coordinator-report-fortnight"]["Unit"].get("After", []),
          "the fortnight run orders after the daily, so a boot catch-up renders the weekly after Sunday's daily")
    report = P["reportScript"] or ""
    # writeShellApplication puts its shebang and set -o lines before the text
    check(('\nset -- "$@" ' + OPTS + "\n") in report and commands(report).count("--option coordinator.") == OPTS.count("--option coordinator.")
          and 'no skills checkout at $skills' in report,
          f"the report job passes exactly the host's fixed skills options to devenv and skips without a checkout ({report[:160]!r})")
    seeded = "sam.herdr.coordinatorWakeup (the wake-up and the coordinator-report timers) runs only on the coordinator host"
    check(any("panes entries must be host/agent_id" in m for m in P["failing"]["badPane"]) and not any("panes entries" in m for m in P["failing"]["lenovo"]),
          "a coordinatorWakeup.panes entry that is not host/agent_id fails evaluation; lenovo's passes")
    check(any(m.startswith(seeded) for m in P["failing"]["acerWakeup"]) and not any(m.startswith(seeded) for m in P["failing"]["lenovo"]),
          "coordinatorWakeup on acer, a host without sam.herdr.machines, fails evaluation; lenovo passes")
    check("does not exist" in script and "older than the pinned skills input" in script and "pull --ff-only origin main" in script,
          "a checkout that lacks the options (older than the pin) is named in the journal and toasted, not retried silently")
    quiet = script.index('if [ ! -s "$pending" ]; then')
    check(quiet < script.index("claude -p") and "  exit 0\nfi\n" in script[quiet:script.index("claude -p")],
          "the script exits before any model call when nothing is actionable or pending")
    check("claude -p --agent coordinator --max-budget-usd" in script, "the session is headless, the coordinator agent, spend-capped")
    check(script.index("flock -w 20 9") < script.index("devenv tasks run coord:changed"), "the lock is taken before coord:changed runs, so two runs never race on the snapshot")
    check("--disallowedTools 'Bash(devenv:*)'" in script and "'Bash(herdr:*)'" in script and "'Bash(gh:*)'" in script
          and "'Bash(git:*)'" in script and "'Bash(ssh:*)'" in script and "'Bash(sudo:*)'" in script and "Edit Write" in script,
          "the headless session cannot reach devenv directly, herdr, gh, git, ssh, sudo or file edits")
    # the allow list is the contract the owner approved (skills#28): any change here is a deliberate change to this test
    tools = script.split("--allowedTools")[1].split("> \"$report\"")[0]
    allowed = re.findall(r"'([^']+)'", tools.split("--disallowedTools")[0])
    denied = [q or bare for q, bare in re.findall(r"'([^']+)'|\b(Edit|Write|NotebookEdit)\b", tools.split("--disallowedTools")[1])]
    check(allowed == ["Read(//home/lukas/claude-code-skills/**)", "Read(//home/lukas/.local/state/coordinator/**)",
                      "Bash(cd ~/claude-code-skills:*)", "Bash(cd /home/lukas/claude-code-skills:*)",
                      "Bash(coordinator-read:*)", "Bash(coordinator-act:*)"],
          f"the allow list is exactly the two wrappers, cd into the checkout and the two Read scopes; no Herdr command (got {allowed})")
    check(denied == ["Bash(devenv:*)", "Bash(herdr:*)", "Bash(gh:*)", "Bash(git:*)", "Bash(ssh:*)", "Bash(sudo:*)",
                     "Edit", "Write", "NotebookEdit"],
          f"the deny list is exactly devenv, every herdr command, gh, git, ssh, sudo and the file-editing tools (got {denied})")
    check(not any(t.startswith(("Bash(cat", "Bash(jq", "Bash(tee", "Bash(sed", "Bash(bash", "Bash(sh", "Bash(python")) for t in allowed),
          "no shell read, write or interpreter primitive is allowed")
    check("coordinator-act <task>" in script and "Tasks run only through two wrappers" in script
          and "the label gate stays the authority" in script and "coordinator-prompt" not in script and "This session only reports" not in script,
          "the wake prompt names the two wrappers and the label gate, and no Herdr prompt wrapper")
    check("The owner delegated approval (coordinator.mayApprove, decision https://github.com/sammasak/skills/issues/28#issuecomment-6629911996)" in script
          and "never a PR, never one carrying needs-live, blocked or needs-decision) may get the approved label through coordinator-act gh:label, one issue per call" in script
          and "so approve, then pool:start it." in script,
          "the wake prompt states the owner's delegation (approve issues a worker can finish through coordinator-act gh:label, citing the decision), then a pool session")
    check("Work is dispatched as execution pool sessions, never to Herdr panes" in script
          and "One session per issue: pool:start it (key coord:OWNER/REPO#N)" in script
          and "is pool:send to the same session, never a new session or task" in script
          and "A session in waiting has ended its turn: it is a free slot, not a stuck worker" in script
          and "needs_review is the one state that wants a look" in script
          and "pool:wait only with timeout_seconds 60 or less" in script
          and "On outcome_unknown run the status_command it returns and nothing else" in script,
          "the prompt dispatches as pool sessions: one per issue, follow-ups as sends to it, waiting is a free slot, needs_review wants a look, a short wait, an uncertain answer is only checked")
    check("A session has its own diff reviewed in that session: a subagent that did not write it returns its review, first line Grade: N/10 (head <sha>), last line -- pool/<session_id> reviewer, which the session posts unchanged, until a 9 or more on the current head or three rounds below 9." in script and "markdown-only" not in script
          and "An open PR head that is unreviewed, no grade on that head, gets one pool:send to its implementing session asking for that review on that head, never a separate review task." in script
          and "A head already graded below 9 gets no second review: pool:send its findings to the implementing session" in script
          and "a merged or closed PR is never reviewed" in script and "is reported as ready to merge, and the interactive coordinator session merges it." in script,
          "the prompt has a session review its own diff in-session with a graded comment, sends an unreviewed head back to its implementing session for it, sends findings to the implementing session, never reviews a merged PR, and reports a 9+ head ready to merge for the interactive coordinator (pool slots have no merge route)")
    check("herdr:message" not in script.split("Work is dispatched", 1)[1].split("' \"$ts\"", 1)[0].replace("coord:handoff, herdr:message and coord:capacity are not yours", ""),
          "the prompt sends nothing over Herdr")
    check(': > "$pending"; rm -f "$attempts"' in script and 'if [ "$rc" -eq 0 ]; then' in script
          and script.index("|| rc=$?") < script.index(': > "$pending"; rm -f "$attempts"', script.index('if [ "$rc" -eq 0 ]; then')),
          "pending changes and the attempt counter are cleared only after claude exited 0")
    check('[ -n "$after" ] && [ "$after" != "$before" ]' in script and "-nt" not in script,
          "a latest.json not rewritten by this run is not trusted, judged by its inode (coord:changed renames a new record in), not the clock")
    check('rm -f "$state/quiet.last"' in script and script.index('rm -f "$state/quiet.last"') < script.index("starting one Coordinator session"),
          "a session start forgets the last quiet reason, so the first quiet tick after a session is explained again")
    check('[ "$tries" -ge 2 ]' in script and 'cat "$pending" >> "$parked"' in script and script.index('[ "$tries" -ge 2 ]') < script.index("claude -p"),
          "after two failed sessions the pending lines are parked instead of buying a third")
    check("--permission-mode dontAsk" in script and "'Bash(coordinator-read:*)'" in script and "'Bash(devenv:*)'" in script
          and "'Bash(herdr:*)'" in script and "Bash(devenv tasks run" not in script,
          "the session runs dontAsk; tasks only through coordinator-read, devenv itself and herdr denied")
    check("'Bash(cat:*)'" not in script and "'Bash(jq:*)'" not in script and " Read " not in script.split("--allowedTools")[1].split("--disallowedTools")[0]
          and "'Read(//home/lukas/claude-code-skills/**)'" in script and "'Read(//home/lukas/.local/state/coordinator/**)'" in script
          and "'Read(/home/lukas" not in script,
          "no shell read/write primitive; Read is scoped to the checkout and the coordinator state with // (filesystem-root) anchors, never a single slash")
    check("CLAUDE_CODE_OAUTH_TOKEN=$(cat " in script and "/.claude/.credentials.json" in script and 'log "credential source: $auth"' in script,
          "the session's credential is the OAuth token file the Fish session also uses, else credentials.json, and the source is logged")
    check("flock -w 20 9 ||" in script and "exit 75;" in script.split("flock -w 20 9 ||")[1].split("\n")[0],
          "a lock still held after 20 s ends the run non-zero and is toasted, never silently passed")
    for child, end in (("devenv tasks run coord:changed", "\n"), ("claude -p", "|| rc=$?"), ("herdr notification show", "\n")):
        check(" 9>&-" in script.split(child)[1].split(end)[0], f"fd 9 (the lock) is closed for the child '{child}'")
    check('[ -s "$parked" ] && {' not in script and 'grep -vxFf "$parked" "$pending"' in script
          and script.index('grep -vxFf "$parked" "$pending"') < script.index("claude -p"),
          "a parked line no longer stops the run: it only suppresses a repeat of itself before a session starts")
    wrapper_dirs = re.findall(r"/nix/store/[a-z0-9]+-coordinator-read/bin", script)
    check(wrapper_dirs != [], "coordinator-read is on the wake-up script's PATH")
    wrapper = pathlib.Path(wrapper_dirs[0], "coordinator-read").read_text()
    check("coord:brief|coord:changed|gh:work|gh:repos|git:recent|harness:session-summary|work:status|pool:status|pool:result|pool:wait) ;;" in wrapper
          and commands(wrapper).count("--option") == 2 * OPTS.count("--option") and wrapper.count(OPTS) == 2 and '[ "$#" -le 2 ]' in wrapper
          and "input=$(jq -c '. + {consume:false}'" in wrapper and "consume:true" not in wrapper,
          "coordinator-read takes only one of the role's read tasks and an input object, never consumes with coord:changed, and the only --option flags are the host's fixed ones (both devenv calls)")
    check(" 9>&-" in wrapper.split("exec devenv")[1], "coordinator-read closes the lock fd before devenv")
    act_dirs = re.findall(r"/nix/store/[a-z0-9]+-coordinator-act/bin", script)
    check(act_dirs != [] and "coordinator-prompt" not in script, "coordinator-act is on the wake-up script's PATH, coordinator-prompt is gone")
    act = pathlib.Path(act_dirs[0], "coordinator-act").read_text()
    check("pool:start|pool:send|pool:submit|gh:label|gh:comment|deploy:host) ;;" in act and commands(act).count("--option") == OPTS.count("--option") and OPTS in act
          and "coord:spawn" not in act and '[ "$#" -eq 2 ]' in act and " 9>&-" in act.split("exec devenv")[1],
          "coordinator-act takes exactly one of pool:start, pool:send, pool:submit, gh:label, gh:comment, deploy:host plus one input object (never coord:spawn), the only --option flags the host's fixed ones, lock fd closed")
    check("Task does not exist: coord:changed" in script, "a checkout without the task is skipped, not failed")
    check("coordinator-read coord:brief prints the Markdown brief" in script and "/.local/state/coordinator/brief/latest.json, readable with Read" in script,
          "the wake prompt tells the session that coordinator-read coord:brief prints the Markdown and where the JSON record is")
    behaviour_checks(pathlib.Path(wakeup, "bin/coordinator-wakeup"), pathlib.Path(wrapper_dirs[0], "coordinator-read"),
                     pathlib.Path(act_dirs[0], "coordinator-act"), pool)
    deployers = re.findall(r"/nix/store/[a-z0-9]+-deploy-approved/bin/deploy-approved", act)
    check(len(set(deployers)) == 1 and 'deploy:host) ;;' in act and '[ "$task" != deploy:host ] || exec ' + deployers[0] + ' start "$input" 9>&-' in act
          and act.index("deploy:host ] || exec") < act.index("exec devenv"),
          "coordinator-act routes deploy:host to deploy-approved start with the checked object, before devenv and lock fd closed")
    check("deploy:host takes {\"issue\":N,\"host\":HOST,\"sha\":SHA} for one host on the deploy-hosts: line" in script, "the wake prompt names deploy:host and its input")
    check("\nexport COORDINATOR_WAKE=1\n" in script and script.index("export COORDINATOR_WAKE=1") < script.index("claude -p"),
          "the wake script exports COORDINATOR_WAKE=1 before its session, the marker deploy:host refuses a chat order under")
    check(P["actOff"] is not None and str(pathlib.Path(P["actOff"], "bin")) == act_dirs[0],
          "the interactive Coordinator's PATH gets coordinator-act, the same wrapper the wake script runs")
    switch_msg = "sam.herdr.coordinatorWakeup.mayDeploy needs deployDecision"
    check(any(switch_msg in m for m in P["failing"]["mayDeployAlone"])
          and not any("mayDeploy" in m or "deployDecision" in m for m in P["failing"]["lenovo"] + P["failing"]["lenovoDeploy"]),
          "mayDeploy without deployDecision fails evaluation; with it, and with the switch off, lenovo passes")
    on_act = pathlib.Path(P["actOn"], "bin", "coordinator-act")
    on_deployers = set(re.findall(r"/nix/store/[a-z0-9]+-deploy-approved/bin/deploy-approved", on_act.read_text()))
    check(len(on_deployers) == 1 and on_deployers != set(deployers) and "may_deploy=0" in pathlib.Path(deployers[0]).read_text()
          and "may_deploy=1" in pathlib.Path(min(on_deployers)).read_text() and f"decision='{P['decision']}'" in pathlib.Path(min(on_deployers)).read_text(),
          "the switch and its decision are baked into deploy-approved's closure: off on lenovo, on only in the switched variant")
    deploy_checks(pathlib.Path(deployers[0]), pathlib.Path(act_dirs[0], "coordinator-act"), pathlib.Path(min(on_deployers)), on_act, P["decision"])


def behaviour_checks(script_path, read_path, act_path, pool):
    """Run the built script against fakes: the lock fd must not reach children, a held lock must fail loudly,
    an empty change set must end before any session, and an unreadable credential must not start one;
    coordinator-read coord:brief must hand the session the Markdown brief alone; coordinator-act reaches devenv
    only with a listed act task and one object."""
    import fcntl
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        fakes, skills, state = tmp / "bin", tmp / "skills", tmp / "state" / "coordinator" / "changed"
        fakes.mkdir(); skills.mkdir(); state.mkdir(parents=True)
        (skills / "devenv.nix").write_text("{ }\n")
        (fakes / "devenv").write_text(
            "#!/bin/sh\n"
            'echo "devenv $*" >> "$XDG_STATE_HOME/devenv.log"\n'
            'if [ -e /proc/$$/fd/9 ]; then echo FD9_LEAKED; else echo FD9_CLOSED; fi\n'
            'if [ "$3" = pool:start ]; then printf \'%s\\n\' "$5" >> "$XDG_STATE_HOME/starts.jsonl"; echo "${COORDINATOR_WAKE:-unset}" >> "$XDG_STATE_HOME/start-wake.log"\n'
            '  key="coord:$(printf \'%s\' "$5" | jq -r \'.authorized_by.issue_url | capture("github.com/(?<r>.+)/issues/(?<n>[0-9]+)") | "\\(.r)#\\(.n)"\')"\n'
            '  if [ -n "${FAKE_START_GATE:-}" ]; then echo "{\\"task\\":\\"pool:start\\",\\"error\\":{\\"kind\\":\\"$FAKE_START_GATE\\",\\"message\\":\\"refused by the gate\\"}}"; exit 2; fi\n'
            '  o=${FAKE_START_OUTCOME:-done}; mkdir -p "$XDG_STATE_HOME/coordinator"\n'
            '  a=$(date +%s%N); jq -cn --arg k "$key" --arg a "$a" \'{audit_id:$a,phase:"pool",stage:"attempt",task:"pool:start",key:$k,session_id:"cli-0000000000000000"}\' >> "$XDG_STATE_HOME/coordinator/audit.jsonl"\n'
            '  [ "$o" = none ] || jq -cn --arg k "$key" --arg a "$a" --arg o "$o" \'{audit_id:$a,phase:"pool",stage:"outcome",task:"pool:start",key:$k,outcome:$o}\' >> "$XDG_STATE_HOME/coordinator/audit.jsonl"\n'
            '  jq -cn --arg o "$o" \'{task:"pool:start",outcome:$o,session_id:"cli-0000000000000000",error:null}\'; [ "$o" = done ]; exit; fi\n'
            'case "$*" in *coord:brief*) echo \'{"task":"herdr:inventory","hosts":[{"agents":[]}]}\'; echo \'{"task":"coord:brief","items":[]}\'\n'
            '  if [ -n "${FAKE_BRIEF_MD:-}" ]; then mkdir -p "$XDG_STATE_HOME/coordinator/brief"; printf \'%s\\n\' "$FAKE_BRIEF_MD" > "$XDG_STATE_HOME/coordinator/brief/latest.md"; fi\n'
            '  exit "${FAKE_BRIEF_RC:-0}";; esac\n'
            'if [ -n "${FAKE_OLD:-}" ]; then echo "error: The option \\`coordinator.panes\' does not exist. Definition values:" >&2; exit 1; fi\n'
            'if [ -n "${FAKE_FAIL:-}" ]; then echo "error: some other evaluation failure" >&2; exit 1; fi\n'
            'case "${FAKE_STALE:-}" in none) exit 0;; touch) touch "$XDG_STATE_HOME/coordinator/changed/latest.json"; exit 0;; esac\n'
            'printf \'{"schema_version":1,"task":"coord:changed","observed_at":"now","changes":%s%s}\\n\' "${FAKE_CHANGES:-[]}" "${FAKE_EXTRA:-}" > "$XDG_STATE_HOME/coordinator/changed/.rec.tmp"\n'
            'mv "$XDG_STATE_HOME/coordinator/changed/.rec.tmp" "$XDG_STATE_HOME/coordinator/changed/latest.json"\n')
        (fakes / "gh").write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            "open(os.environ['XDG_STATE_HOME'] + '/gh.log', 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "src = os.environ.get('FAKE_GH_SEARCH')\n"
            "args = sys.argv[1:]\n"
            "if 'search/issues' in args:\n"
            "    if src == 'fail':\n        print('gh: HTTP 403', file=sys.stderr); sys.exit(1)\n"
            "    print(open(src).read() if src else '{\"total_count\":0,\"items\":[]}'); sys.exit(0)\n"
            "if args[1].endswith('/commits/HEAD'):\n"
            "    head = os.environ.get('FAKE_GH_HEAD', 'a' * 40)\n"
            "    sys.exit(1) if head == 'fail' else print(head); sys.exit(0)\n"
            "if args[1] != 'graphql' or not src or src == 'fail':\n    sys.exit(1)\n"
            "q = next(a[6:] for a in args if a.startswith('query='))\n"
            "if not all(f in q for f in ('query($o: String!, $r: String!, $n: Int!)', 'issue(number: $n)', 'lastEditedAt', 'author { login }', 'labels(first: 100) { nodes { name } }',\n"
            "                           'timelineItems(itemTypes: [LABELED_EVENT], last: 100) { nodes { ... on LabeledEvent { createdAt label { name } } } }')) or args[args.index(next(a for a in args if a.startswith('n='))) - 1] != '-F':\n"
            "    print('gh: Field error', file=sys.stderr); sys.exit(1)\n"
            "v = dict(a.split('=', 1) for a in args[2:] if '=' in a and not a.startswith('query='))\n"
            "url = f\"https://github.com/{v['o']}/{v['r']}/issues/{v['n']}\"\n"
            "item = next((i for i in json.load(open(src))['items'] if i.get('html_url') == url), None)\n"
            "if item is None:\n    sys.exit(1)\n"
            "print(json.dumps({'data': {'repository': {'issue': {'state': item.get('state', 'OPEN'), 'title': item['title'], 'body': item['body'], 'url': url,\n"
            "    'lastEditedAt': item.get('edited_at'), 'author': item['user'], 'labels': {'nodes': [{'name': n} for n in item.get('live_labels', ['approved'])]},\n"
            "    'timelineItems': {'nodes': [{'createdAt': '2001-01-01T00:00:00Z', 'label': {'name': 'approved'}}, {'createdAt': item.get('labeled_at', '2099-01-01T00:00:00Z'), 'label': {'name': 'approved'}},\n"
            "                                {'createdAt': '2999-01-01T00:00:00Z', 'label': {'name': 'other'}}]}}}}}))\n")
        (fakes / "herdr").write_text('#!/bin/sh\necho "herdr $*" >> "$XDG_STATE_HOME/toasts.log"\nif [ -e /proc/$$/fd/9 ]; then echo FD9_LEAKED >> "$XDG_STATE_HOME/toasts.log"; fi\n'
                                     'if [ -e /proc/$$/fd/8 ]; then echo FD8_LEAKED >> "$XDG_STATE_HOME/toasts.log"; fi\n'
                                     'case "$*" in *"agent list"*) printf \'%s\\n\' "${FAKE_AGENTS:-}";; esac\n'
                                     'case "$*" in *"${FAKE_HERDR_FAIL:-@@}"*) exit 1;; esac\n')
        (fakes / "claude").write_text('#!/bin/sh\nif [ -e /proc/$$/fd/9 ]; then echo FD9_LEAKED; else echo FD9_CLOSED; fi; echo "oauth token ${CLAUDE_CODE_OAUTH_TOKEN:+set}${CLAUDE_CODE_OAUTH_TOKEN:-unset}" | sed "s/set.*/set/"; echo "wake marker ${COORDINATOR_WAKE:-unset}"\n')
        for f in fakes.iterdir():
            f.chmod(0o755)
        env = {"PATH": f"{fakes}:/run/current-system/sw/bin", "HOME": str(tmp), "XDG_STATE_HOME": str(tmp / "state"),
               "COORDINATOR_SKILLS_DIR": str(skills), "TZ": "UTC"}
        noon = "1796558400"

        def run(extra_env=None):
            e = dict(env, **(extra_env or {}))
            return subprocess.run([str(script_path)], env=e, capture_output=True, text=True)

        r = run()
        check(r.returncode == 0 and "FD9_CLOSED" in (state / "run.log").read_text() and not (state / "pending.txt").exists(),
              "an empty change set ends before any session and devenv saw no lock fd")
        check("no session: fleet not idle (null worker(s), 0 other agent(s) on null host(s)); no actionable change" in r.stdout and (state / "quiet.last").exists(),
              "a quiet tick logs why there is no session (here: the fleet is not idle) and remembers it")
        r = run()
        check(r.returncode == 0 and "no session" not in r.stdout, "the same quiet reason is not logged again on the next tick")
        r = run({"FAKE_EXTRA": ',"idle_wake":{"fleet_idle":false,"agents":2,"non_workers":2,"hosts":2,"evaluated":false,"fired":false,"fingerprint":null}'})
        check("no session: fleet not idle (2 worker(s), 2 other agent(s) on 2 host(s)); no actionable change" in r.stdout,
              "the not-idle reason counts workers and the other agents apart (skills#51: Coordinator panes are not workers)")
        (state / "snapshot.json").write_text('{"idle_wake":{"at":"2026-11-03T22:04:05Z","fingerprint":{}}}\n')
        idle = {"FAKE_EXTRA": ',"idle_wake":{"fleet_idle":true,"agents":4,"hosts":2,"evaluated":true,"skipped":null,"fired":false,'
                              '"fingerprint":{"agents":["h/a","h/b","h/c","h/d"],"work":["pr:o/r#123","pr:o/r#47","pr:o/r#50"]}}'}
        r = run(idle)
        check("no session: fleet idle with 3 work item(s) left; the idle line already printed at 2026-11-03T22:04:05Z for this fleet+work fingerprint, "
              "so no new session until the fleet or the work changes" in r.stdout,
              "an idle fleet whose fingerprint already woke a session is explained in the journal once (the overnight no-wake of skills#28)")
        r = run(idle)
        check(r.returncode == 0 and "no session" not in r.stdout,
              f"the idle explanation is not repeated while nothing changes (rc {r.returncode}, {r.stdout.strip()!r})")
        for stale in ("none", "touch"):
            r = run(dict(idle, FAKE_STALE=stale))
            check(r.returncode == 1 and "was not rewritten by this run; not trusted" in r.stdout,
                  f"a run that leaves latest.json in place ({stale}: kept, or only its mtime moved) is not trusted (rc {r.returncode}, {r.stdout.strip()!r})")
        r = run({"FAKE_EXTRA": ',"wake":{"deferred":true,"reason":"per_hour_cap","next_allowed_at":"2026-11-04T00:44:00Z"}'})
        check("no session: wake budget deferred (per_hour_cap) until 2026-11-04T00:44:00Z" in r.stdout, "a run deferred by the wake budget says so once")
        r = run({"FAKE_EXTRA": ',"idle_wake":{"fleet_idle":true,"agents":4,"hosts":2,"evaluated":false,"skipped":{"kind":"gh_failed"},"fired":false,"fingerprint":null}'})
        check('no session: fleet idle; the idle check was skipped: {"kind":"gh_failed"}' in r.stdout, "a skipped idle check (gh failure) is named")
        (state / "quiet.last").unlink()
        r = run({"FAKE_OLD": "1"})
        check(r.returncode == 1 and "older than the pinned skills input" in r.stdout and "pull the checkout" in r.stdout
              and "skills checkout behind the pin" in (tmp / "state" / "toasts.log").read_text(),
              "a checkout older than the pin (devenv: the option does not exist) ends the run non-zero with the pull command in the journal and a toast")
        r = run({"FAKE_OLD": "1"})
        check(r.returncode == 1 and "older than the pinned skills input" in r.stdout
              and (tmp / "state" / "toasts.log").read_text().count("skills checkout behind the pin") == 1,
              "the next tick behind the pin logs again but does not toast again")
        r = run()
        check(r.returncode == 0 and not (state / "behind-pin.toasted").exists(), "a run that evaluates again forgets the behind-pin toast, so a later regression toasts once more")
        run({"FAKE_OLD": "1"}); r = run({"FAKE_FAIL": "1"})
        check(r.returncode == 1 and "coord:changed failed" in r.stdout and not (state / "behind-pin.toasted").exists(),
              "any other failure after a stretch behind the pin also forgets the toast marker (it marks the stretch, not the last success)")

        def read(task, extra_env=None):
            return subprocess.run([str(read_path), task], env=dict(env, **(extra_env or {})), capture_output=True, text=True)

        r = read("coord:brief", {"FAKE_BRIEF_MD": "# Fleet brief (now)\n- nothing", "FAKE_BRIEF_RC": "2"})
        check(r.returncode == 2 and r.stdout == "# Fleet brief (now)\n- nothing\n" and '{"' not in r.stdout + r.stderr,
              "coordinator-read coord:brief prints the fresh latest.md alone, with devenv's exit code, never the tasks' JSON")
        stale = (tmp / "state" / "coordinator" / "brief" / "latest.md"); os.utime(stale, (0, 0))
        r = read("coord:brief")
        check(r.returncode == 0 and "Fleet brief" not in r.stdout and '"task":"coord:brief"' in r.stdout and "FD9_CLOSED" in r.stdout,
              "a checkout that did not rewrite latest.md (skills#44 not pulled) gets the full output instead of a stale brief")
        r = read("gh:work")
        check(r.returncode == 0 and '"task":"coord:changed"' not in r.stdout and "Fleet brief" not in r.stdout,
              "other read tasks are unchanged (no latest.md read)")
        r = read("pool:start")
        check(r.returncode == 3 and "coordinator-act pool:start" in r.stderr, "coordinator-read refuses an act task and names coordinator-act")
        before = (tmp / "state" / "devenv.log").read_text()
        check(all(read(t).returncode == 3 for t in ("herdr:inventory", "herdr:await", "coord:capacity"))
              and (tmp / "state" / "devenv.log").read_text() == before,
              "coordinator-read refuses the Herdr worker reads without touching devenv")

        devenv_log = tmp / "state" / "devenv.log"

        def act(*args):
            return subprocess.run([str(act_path), *args], env=env, capture_output=True, text=True)

        before = devenv_log.read_text()
        r = act("pool:start", '{"repo":"https://github.com/o/r","rev":"%s","workdir":".","prompt":"x","authorized_by":{"issue_url":"https://github.com/o/r/issues/1","label":"approved"}}' % ("0" * 40))
        opts_log = ("--option coordinator.mayApprove:bool true --option coordinator.approvalDecision:string "
                    "https://github.com/sammasak/skills/issues/28#issuecomment-6629911996 --option coordinator.panes:string lenovo-21CB001PMX/wM:p1"
                    " --option coordinator.interactiveQuietSeconds:int 600 --option coordinator.poolCommand:string " + pool)
        check(r.returncode == 0 and "FD9_CLOSED" in r.stdout and devenv_log.read_text().endswith(
                  'devenv tasks run pool:start --input-json {"repo":"https://github.com/o/r","rev":"' + "0" * 40 + '","workdir":".","prompt":"x",'
                  '"authorized_by":{"issue_url":"https://github.com/o/r/issues/1","label":"approved"}} --show-output ' + opts_log + "\n"),
              "coordinator-act pool:start reaches devenv as exactly that task with the given object, --show-output and the host's fixed options, lock fd closed")
        before = devenv_log.read_text()
        refusals = [("coord:changed", '{"consume":true}'), ("coord:spawn", '{"kind":"review"}'), ("gh:repos", "{}"),
                    ("pool:send",), ("pool:send", "{}"), ("pool:send", "[1]"), ("pool:send", "not json"),
                    ("herdr:message", '{"handoff_id":"0123456789ab"}'), ("coord:handoff", '{"to":"h/w:p1"}'),
                    ("gh:comment", '{"body":"x"}', "--option", "coordinator.ghCommand:string:rm"),
                    ("pool:start", "--help"), ("gh:label", '{"label":"approved"}', "extra")]
        check(all(act(*a).returncode == 3 for a in refusals) and devenv_log.read_text() == before,
              "coordinator-act refuses a read task, coord:spawn, the Herdr handoff tasks, a missing, empty or non-object input and any third argument, without touching devenv")
        r = act("gh:comment", '{"repo":"sammasak/skills","number":28,"body":"x","reason":"test"}')
        r2 = act("gh:label", '{"repo":"sammasak/nixos-config","number":1,"label":"blocked","action":"add","reason":"test"}')
        check(r.returncode == 0 and r2.returncode == 0 and 'run gh:comment --input-json {"repo":"sammasak/skills"' in devenv_log.read_text()
              and 'run gh:label --input-json {"repo":"sammasak/nixos-config"' in devenv_log.read_text(),
              "coordinator-act forwards gh:comment and gh:label for the owner's repositories")
        r = act("gh:label", '{"repo":"sammasak/skills","number":36,"label":"approved","action":"add","reason":"delegated: fits a worker"}')
        check(r.returncode == 0 and devenv_log.read_text().endswith(
                  'devenv tasks run gh:label --input-json {"repo":"sammasak/skills","number":36,"label":"approved","action":"add","reason":"delegated: fits a worker"} --show-output ' + opts_log + "\n"),
              "an approval reaches devenv as exactly gh:label with the given object and the host's fixed options: the task's mayApprove gate decides (issues only, holds refuse), the wrapper forwards")
        before = devenv_log.read_text()
        check(act("gh:label", '{"repo":"sammasak/skills","number":36,"label":"approved","action":"add"}', "--option", "coordinator.mayApprove:bool", "true").returncode == 3
              and devenv_log.read_text() == before, "a caller-supplied --option (even one repeating the fixed set) is refused before devenv")
        before = devenv_log.read_text()
        foreign = [("gh:comment", '{"repo":"someone-else/repo","number":1,"body":"x"}'), ("gh:label", '{"repo":"someone-else/repo","number":1,"label":"blocked","action":"add"}'),
                   ("gh:comment", '{"repo":"sammasak","number":1,"body":"x"}'), ("gh:comment", '{"repo":"sammasak/a/b","number":1,"body":"x"}'),
                   ("gh:comment", '{"repo":"sammasakx/repo","number":1,"body":"x"}'), ("gh:comment", '{"repo":"SAMMASAK/repo","number":1,"body":"x"}'),
                   ("gh:comment", '{"number":1,"body":"x"}'), ("gh:label", '{"repo":["sammasak/skills"],"number":1,"label":"blocked","action":"add"}'),
                   ("gh:comment", '{"repo":"sammasak/skills\\n","number":1,"body":"x"}')]
        check(all(act(*a).returncode == 3 for a in foreign) and devenv_log.read_text() == before,
              "coordinator-act refuses gh:comment and gh:label for any repository outside the owner's account (or with no repo) without touching devenv")

        dispatch_checks(run, tmp, state)

        lock = open(state / "session.lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        r = run()
        check(r.returncode == 75 and "still held" in r.stdout and "herdr notification show Coordinator wake-up stuck" in (tmp / "state" / "toasts.log").read_text(),
              "a held lock ends the run with exit 75 after the wait, logged and toasted (not silently passed)")
        fcntl.flock(lock, fcntl.LOCK_UN); lock.close()

        (tmp / ".claude").mkdir(exist_ok=True); (tmp / ".claude" / ".credentials.json").write_text("{}")
        claude_log = tmp / "state" / "claude.log"
        (fakes / "claude").write_text('#!/bin/sh\necho call >> "$XDG_STATE_HOME/claude.log"\n' + (fakes / "claude").read_text().split("\n", 1)[1])
        (fakes / "claude").chmod(0o755)
        chatter = json.dumps([
            {"kind": "repo", "repo": "o/r", "line": "repo o/r open_prs 1→2 approved_issues 0→0"},
            {"kind": "new", "line": "new host/w:p1 - claude idle seq 1"},
            {"kind": "session", "line": "session coord:o/r#1 pool/cli-1 waiting (turn_done) parked, wants its next turn"},
            {"kind": "grade", "line": "grade o/r#5 9/10 head abcdef0 (the PR head is now 1234567)"},
            {"kind": "grade", "line": "grade o/r#5 8/10 head abcdef0 on the PR head"},
            {"kind": "host", "line": "host acer-swift reachable again (3 agents)"},
            {"kind": "host", "line": "host msi-ms7758 no longer listed (3 agents)"},
            {"kind": "idle", "line": "idle pool: no session queued or running (2 waiting); work left: 1 approved issue(s)"},
            {"kind": "retry", "line": "retry o/r#1 1 send(s) refused agent_busy"},
            {"kind": "snapshot", "line": "snapshot x was unreadable; baseline rebuilt"},
            {"line": "session coord:o/r#9 pool/cli-9 failed wants a look"}, "not an object", {"kind": "audit", "line": 5}])
        for hour in range(24):
            r = run({"FAKE_CHANGES": chatter, "COORDINATOR_WAKEUP_NOW": str(int(noon) - 12 * 3600 + hour * 3600)})
            check(r.returncode == 0, f"a chatter tick at {hour:02d}:00 UTC exits 0 (got {r.returncode}, {r.stdout.strip()!r})")
        check(not claude_log.exists() and not (state / "pending.txt").exists() and not list(state.glob("wake-*.md")),
              "a day of ticks whose changes are only chatter (repo counts, new agents, parked turns, a grade below 9 or off the head, idle, retry, snapshot, unkinded or malformed lines) starts no session: zero model calls (#1232)")
        check((state / "quiet.last").read_text().startswith("13 change(s), none that wakes a session"),
              "a tick with only non-actionable changes says why there is no session")
        night = str(int(noon) + 9 * 3600 + 30 * 60)
        alerts = json.dumps([{"kind": "grade", "line": "grade o/r#5 9/10 head abcdef0 on the PR head"},
                             {"kind": "audit", "line": "audit /x unreadable (not JSON lines); herdr:message refuses to send until the owner inspects it"},
                             {"kind": "unavailable", "line": "unavailable h/a claude rate_limited needs the owner: switch its model or reroute its work"},
                             {"kind": "host", "line": "host acer-swift unreachable (timeout)"},
                             {"kind": "blocked", "line": "blocked h/a o/r#4 claude seq 7 needs the owner"},
                             {"kind": "gone", "line": "gone h/b o/r#6 handoff 0123456789ab no longer listed"},
                             {"kind": "host", "line": "host msi-ms7758 no longer listed (2 agents, open handoffs 0123456789ab)"},
                             {"kind": "session", "line": "session coord:o/r#3 pool/cli-3 needs_review wants a look"}])
        for at in (night, str(int(noon) + 20 * 3600 + 29 * 60)):
            r = run({"FAKE_CHANGES": alerts, "COORDINATOR_WAKEUP_NOW": at})
            check(r.returncode == 0 and not claude_log.exists() and "8 actionable change(s) held: quiet hours 21:00-08:30" in (state / "quiet.last").read_text(),
                  f"an actionable change at {time.strftime('%H:%M', time.gmtime(int(at)))} UTC is held for the quiet hours 21:00-08:30, no session (got {r.stdout.strip()!r})")
        check(sorted((state / "pending.txt").read_text().splitlines()) == sorted(json.loads(alerts)[i]["line"] for i in range(8)),
              "the quiet hours keep exactly the merge-ready grade, the audit, unavailable and unreachable alerts, the blocked and gone agents, a host gone with open handoffs and the needs_review session pending")
        r = run({"COORDINATOR_WAKEUP_NOW": str(int(noon) - 3 * 3600 - 31 * 60)})
        check(r.returncode == 0 and "quiet hours" in (state / "quiet.last").read_text() and not claude_log.exists(), "08:29 is still inside the quiet hours")
        r = run({"COORDINATOR_WAKEUP_NOW": str(int(noon) - 3 * 3600 - 30 * 60)})
        check(r.returncode == 0 and claude_log.read_text().count("call") == 1 and (state / "pending.txt").read_text() == "",
              "at 08:30 the held changes start one session and are cleared")
        r = run({"FAKE_CHANGES": alerts, "COORDINATOR_WAKEUP_NOW": str(int(noon) - 3 * 3600 - 30 * 60 + 1799)})
        check(r.returncode == 0 and claude_log.read_text().count("call") == 1 and "(wakeMinGapSeconds 1800), a slot frees at 09:00" in (state / "quiet.last").read_text(),
              f"a second actionable tick within 1800 s of the last session is held by the gap (got {r.stdout.strip()!r})")
        r = run({"COORDINATOR_WAKEUP_NOW": str(int(noon) - 3 * 3600 - 30 * 60 + 1800)})
        check(r.returncode == 0 and claude_log.read_text().count("call") == 2, "at the end of the gap the held change starts the second session")
        (state / "sessions.log").write_text(f"{int(noon) - 3500}\n{int(noon) - 1800}\nnot-a-number\n")
        r = run({"FAKE_CHANGES": alerts, "COORDINATOR_WAKEUP_NOW": noon})
        check(r.returncode == 0 and claude_log.read_text().count("call") == 2 and "2 session(s) in the last hour (wakeMaxPerHour 2), a slot frees at 12:01" in (state / "quiet.last").read_text(),
              f"a third session within an hour is held by wakeMaxPerHour 2 until the oldest start leaves the hour (got {(state / 'quiet.last').read_text()!r})")
        r = run({"COORDINATOR_WAKEUP_NOW": str(int(noon) + 100)})
        check(r.returncode == 0 and claude_log.read_text().count("call") == 3
              and (state / "sessions.log").read_text().split() == [str(int(noon) - 1800), str(int(noon) + 100)],
              "once a slot frees the session starts, and sessions.log keeps only the starts within the window plus this one, dropping junk")
        (state / "sessions.log").unlink()
        r = run({"FAKE_CHANGES": '[{"kind":"session","line":"session coord:o/r#1 pool/cli-1 failed wants a look"}]', "COORDINATOR_WAKEUP_NOW": noon})
        report = next(state.glob("wake-*.md")).read_text() if list(state.glob("wake-*.md")) else ""
        check("wake marker 1" in report, f"the session runs with COORDINATOR_WAKE=1, even with none in the caller's environment ({report[:200]!r})")
        check(r.returncode == 0 and "FD9_CLOSED" in report and "credential source:" in r.stdout
              and "FD9_LEAKED" not in (tmp / "state" / "toasts.log").read_text() and (state / "pending.txt").read_text() == "",
              "a session sees no lock fd (nor does the toast), the credential source is logged, pending is cleared on success")

        for f in ("pending.txt", "sessions.log", "quiet.last", "pending.attempts"):
            (state / f).unlink(missing_ok=True)
        toasts = tmp / "state" / "toasts.log"
        calls = claude_log.read_text().count("call")
        repeat = "blocked asus/w1:p1 #93 claude seq 3 needs the owner"
        (state / "snapshot.json").write_text(json.dumps({"hosts": {"h1": {"host": "asus", "agents": {"w1:p1": {"state": "blocked"}}}}}))
        (state / "pending.failed").write_text(repeat + "\nblocked acer-swift/wW:p1 #93 claude seq 1 needs the owner\n\nsession coord:o/r#8 pool/cli-8 failed wants a look")
        r = run({"FAKE_CHANGES": json.dumps([{"kind": "blocked", "line": repeat}]), "COORDINATOR_WAKEUP_NOW": noon})
        check(r.returncode == 0 and claude_log.read_text().count("call") == calls and (state / "pending.txt").read_text() == ""
              and (state / "pending.failed").read_text() == repeat + "\nsession coord:o/r#8 pool/cli-8 failed wants a look\n"
              and "dropped a parked line, its agent is gone or no longer blocked: blocked acer-swift/wW:p1" in r.stdout,
              f"a parked line whose agent is gone is dropped, a still-blocked one is kept, and a repeat of a parked line starts no session (got {r.stdout.strip()!r})")
        check(toasts.read_text().count("herdr notification show Coordinator wake-up: parked lines") == 1,
              "a run with a parked line left says so through a toast")
        (state / "pending.txt").write_text("")
        r = run({"FAKE_CHANGES": json.dumps([{"kind": "session", "line": "session coord:o/r#9 pool/cli-9 failed wants a look"}]), "COORDINATOR_WAKEUP_NOW": str(int(noon) + 3600)})
        check(r.returncode == 0 and claude_log.read_text().count("call") == calls + 1 and "starting one Coordinator session" in r.stdout
              and toasts.read_text().count("parked lines") == 1,
              f"a new actionable line still wakes a session while a line is parked, and the toast does not repeat within a day (got {r.stdout.strip()!r})")
        r = run({"COORDINATOR_WAKEUP_NOW": str(int(noon) + 3600 + 86400)})
        check(toasts.read_text().count("herdr notification show Coordinator wake-up: parked lines") == 2,
              "the parked-line toast comes again after a day")
        (state / "snapshot.json").write_text(json.dumps({"hosts": {"h1": {"host": "asus", "agents": {"w1:p1": {"state": "idle"}}}}}))
        (state / "pending.failed").write_text(repeat + "\n")
        run({"COORDINATOR_WAKEUP_NOW": str(int(noon) + 3600 + 86400)})
        check((state / "pending.failed").read_text() == "" and not (state / "parked.toasted").exists(),
              "a parked blocked line whose agent is no longer blocked is dropped on the next run, and the toast stamp goes with the last line")

        wait = json.dumps({"deferred": True, "reason": "interactive_coordinator", "pending": [{"kind": "blocked", "line": repeat}, {"kind": "grade", "line": "grade o/r#5 9/10 head abcdef0 on the PR head"}]})
        r = run({"FAKE_EXTRA": ',"wake":' + wait, "COORDINATOR_WAKEUP_NOW": str(int(noon) + 7200)})
        log_text = toasts.read_text()
        check(r.returncode == 0 and claude_log.read_text().count("call") == calls + 1
              and f"herdr notification show Agent waits on a question --body {repeat}" in log_text
              and f"herdr agent prompt wM:p1 Coordinator wake-up: {repeat}. It waits on a question for the owner; the service did not answer it." in log_text
              and "FD9_LEAKED" not in log_text and log_text.count("Agent waits on a question") == 1 and "9/10" not in log_text,
              f"a blocked agent held back by the interactive Coordinator is toasted and prompted to its pane, no session, nothing else handed over (got {r.stdout.strip()!r})")
        wake = lambda t, **e: run(dict({"FAKE_EXTRA": ',"wake":' + wait, "COORDINATOR_WAKEUP_NOW": str(int(noon) + t)}, **e))
        wake(7500)
        check(toasts.read_text().count("Agent waits on a question") == 1 and toasts.read_text().count("agent prompt") == 1,
              "the same blocked line is not handed over again within 15 minutes while it stays pending")
        wake(7200 + 901)
        check(toasts.read_text().count("Agent waits on a question") == 2 and toasts.read_text().count("agent prompt") == 2,
              "a line still blocked 15 minutes later is handed over again (toast and prompt)")
        delivered = state / "blocked.delivered"
        before = delivered.read_text()
        r = wake(7200 + 901 + 901, FAKE_HERDR_FAIL="notification show")
        check(toasts.read_text().count("agent prompt") == 3 and "could not toast" in r.stdout and delivered.read_text() != before,
              f"one failing route is logged and the other still delivers, so the line counts as delivered ({r.stdout.strip()!r})")
        before = delivered.read_text()
        r = wake(7200 + 3 * 901, FAKE_HERDR_FAIL="needs the owner")
        check(r.returncode == 0 and "could not toast" in r.stdout and "/wM:p1' (exit 1)" in r.stdout
              and "no route delivered, retrying next tick" in r.stdout and delivered.read_text() == before,
              f"with both routes failing both are logged and the line keeps its old stamp (got {r.stdout.strip()!r})")
        wake(7200 + 3 * 901 + 5)
        check(toasts.read_text().count("agent prompt") == 5 and delivered.read_text().split("\t")[0] == str(int(noon) + 7200 + 3 * 901 + 5),
              "the next tick retries a line no route delivered at once, not after 15 minutes")
        delivered.unlink()
        r = wake(7200, COORDINATOR_WAKEUP_PANE="other-host/wX:p2")
        check("herdr --machine other-host agent prompt wX:p2 Coordinator wake-up:" in toasts.read_text(),
              "a pane on another host is prompted through herdr --machine <host>")
        for bad in ("nohost", "h/", "/p1", "h/a b", "h/a/b"):
            delivered.unlink()
            n = toasts.read_text().count("agent prompt")
            r = wake(7200, COORDINATOR_WAKEUP_PANE=bad)
            check(toasts.read_text().count("agent prompt") == n and f"the interactive pane '{bad}' is not host/agent" in r.stdout and delivered.exists(),
                  f"a malformed pane entry {bad!r} is refused and logged, the toast still delivers")
        delivered.unlink()
        n = toasts.read_text().count("agent prompt")
        wake(7200, COORDINATOR_WAKEUP_PANE="")
        check(toasts.read_text().count("agent prompt") == n and delivered.exists(), "no pane configured: only the toast, no failure logged")

        agents = json.dumps({"result": {"agents": [{"pane_id": "wB:p1", "agent_status": "blocked"}, {"pane_id": "wW:p2", "agent_status": "working"},
                                                  {"pane_id": "bad id", "agent_status": "blocked"}]}})
        calls = claude_log.read_text().count("call")
        n = toasts.read_text().count("agent prompt")
        polled = lambda t, *a, **e: subprocess.run([str(script_path), "blocked-only"], env=dict(env, FAKE_AGENTS=agents, COORDINATOR_WAKEUP_NOW=str(int(noon) + t), **e), capture_output=True, text=True)
        labels = re.search(r"for label in ([^;]*); do", script_path.read_text()).group(1).split()
        check(labels != [], "the script polls the host's saved machines")
        base = toasts.read_text().count("Agent waits on a question")
        r = polled(0)
        log_text = toasts.read_text()
        check(r.returncode == 0 and all(f"herdr --machine {label} agent list" in log_text for label in labels),
              f"the blocked-only check lists agents on each saved machine ({r.stdout.strip()!r})")
        for label in labels:
            check(f"herdr notification show Agent waits on a question --body blocked {label}/wB:p1 needs the owner" in log_text
                  and f"agent prompt wM:p1 Coordinator wake-up: blocked {label}/wB:p1 needs the owner." in log_text,
                  f"the blocked agent on {label} goes through the same toast and prompt routes")
        check("FD8_LEAKED" not in log_text, "the blocked-only lock descriptor is closed for every herdr call, so a long-lived child cannot hold the lock")
        check("wW:p2 needs" not in log_text and "bad id" not in log_text and claude_log.read_text().count("call") == calls,
              "a working agent and a malformed pane id are not delivered, and no session starts")
        n2 = toasts.read_text().count("Agent waits on a question")
        polled(60)
        check(toasts.read_text().count("Agent waits on a question") == n2, "a blocked agent seen again within 15 minutes is not re-sent by the blocked-only check")
        polled(1000)
        check(toasts.read_text().count("Agent waits on a question") == base + 2 * (n2 - base), "and is re-sent after 15 minutes while it stays blocked")
        r = polled(2000, FAKE_HERDR_FAIL="agent list")
        check(r.returncode == 0 and "herdr agent list on " in r.stdout and toasts.read_text().count("Agent waits on a question") == base + 2 * (n2 - base) + 1,
              f"a machine whose agent list fails is logged and skipped ({r.stdout.strip()!r})")

        blind = "blocked check blind: no saved machine answered the poll"
        check(toasts.read_text().count(blind) == 2 and "FD8_LEAKED" not in toasts.read_text(),
              "when every saved machine is unreachable one message is delivered (toast and prompt)")
        polled(2060, FAKE_HERDR_FAIL="agent list")
        check(toasts.read_text().count(blind) == 2, "and it is not repeated within 15 minutes")
        polled(2000 + 901, FAKE_HERDR_FAIL="agent list")
        check(toasts.read_text().count(blind) == 4, "and is repeated after 15 minutes while the check stays blind")
        polled(5000)
        check(not (state / "blocked.blind").exists(), "a machine answering again clears the blind state")

        (state / "blocked.delivered").unlink(missing_ok=True)
        (state / "blocked.polled").unlink(missing_ok=True)
        label = labels[0]
        dup = f"blocked {label}/wB:p1 #93 claude seq 3 needs the owner"
        dwait = json.dumps({"deferred": True, "reason": "interactive_coordinator", "pending": [{"kind": "blocked", "line": dup}]})
        polled_line = f"--body blocked {label}/wB:p1 needs the owner"
        n = toasts.read_text().count(polled_line)
        run({"FAKE_EXTRA": ',"wake":' + dwait, "COORDINATOR_WAKEUP_NOW": str(int(noon) + 6000)})
        polled(6060)
        log_text = toasts.read_text()
        check(log_text.count(f"--body {dup}") == 1 and log_text.count(polled_line) == n and log_text.count(f"--body blocked {labels[-1]}/wB:p1 needs the owner") > 0,
              "an agent the wake-up delivered is not delivered again by the poll within 15 minutes")
        (state / "blocked.delivered").unlink()
        polled(7000)
        n = toasts.read_text().count(polled_line)
        run({"FAKE_EXTRA": ',"wake":' + dwait, "COORDINATOR_WAKEUP_NOW": str(int(noon) + 7060)})
        check(n > 0 and toasts.read_text().count(f"--body {dup}") == 1,
              "nor the reverse: a wake-up line for an agent the poll just delivered is skipped")

        before = toasts.read_text().count("Agent waits on a question")
        run({"FAKE_EXTRA": ',"wake":' + wait.replace("interactive_coordinator", "min_gap"), "COORDINATOR_WAKEUP_NOW": str(int(noon) + 9600)})
        check(toasts.read_text().count("Agent waits on a question") == before and not (state / "blocked.delivered").exists(),
              "a wake held back for another reason hands nothing over and forgets the delivered set")

        (tmp / ".claude" / ".credentials.json").unlink()
        if not pathlib.Path("/run/secrets/claude_oauth_token").exists():
            r = run({"FAKE_CHANGES": '[{"kind":"session","line":"session coord:o/r#2 pool/cli-2 needs_review wants a look"}]', "COORDINATOR_WAKEUP_NOW": str(int(noon) + 7200)})
            check(r.returncode == 1 and "no Claude credential" in r.stdout, "without any credential no session is started and the run fails loudly")

def dispatch_checks(run, tmp, state):
    """#1237: an approved issue without a session gets one pool:start per tick of the wake-up, through coordinator-act and
    the fake devenv, with no model call. Any pool:start the audit holds for the key ends it; three final refusals of the
    label gate hand it to a Coordinator session; only the owner's issues approved since the dispatcher first ran, still
    open, unheld and unedited since, are started, five a tick."""
    starts, gh_log, claude = tmp / "state" / "starts.jsonl", tmp / "state" / "gh.log", tmp / "state" / "claude.log"
    audit = tmp / "state" / "coordinator" / "audit.jsonl"
    for f in (audit, starts, gh_log, claude, tmp / "state" / "start-wake.log", state / "dispatch.since", state / "dispatch.failures"):
        f.unlink(missing_ok=True)
    fake_claude = tmp / "bin" / "claude"
    original = fake_claude.read_text()
    fake_claude.write_text('#!/bin/sh\necho call >> "$XDG_STATE_HOME/claude.log"\n')
    (tmp / ".claude").mkdir(exist_ok=True); (tmp / ".claude" / ".credentials.json").write_text("{}")
    issue = lambda repo, n, body="Do the thing.\r\nAcceptance: a test.", **x: dict(
        {"repository_url": f"https://api.github.com/repos/{repo}", "number": n, "title": f"Issue {n}", "user": {"login": "sammasak"},
         "html_url": f"https://github.com/{repo}/issues/{n}", "body": body, "labels": [{"name": "approved"}]}, **x)
    found = tmp / "search.json"
    count = lambda: len(starts.read_text().splitlines()) if starts.exists() else 0
    calls = lambda: claude.read_text().count("call") if claude.exists() else 0
    found.write_text(json.dumps({"total_count": 8, "items": [
        issue("sammasak/nixos-config", 1237), issue("someone-else/repo", 5),
        issue("sammasak/skills", 9, pull_request={"url": "x"}), issue("sammasak/skills", 10, body=None),
        issue("sammasak/skills", 12, labeled_at="2020-01-01T00:00:00Z"),
        issue("sammasak/skills", 13, live_labels=["approved", "blocked"]),
        issue("sammasak/skills", 14, user={"login": "someone-else"}),
        issue("sammasak/skills", 16, state="CLOSED")]}))
    sha = "c" * 40
    devenv_log = tmp / "state" / "devenv.log"
    seen = len(devenv_log.read_text()) if devenv_log.exists() else 0
    r = run({"FAKE_GH_SEARCH": str(found), "FAKE_GH_HEAD": sha})
    since = (state / "dispatch.since").read_text().strip() if (state / "dispatch.since").exists() else "?"
    sent = [json.loads(line) for line in starts.read_text().splitlines()] if starts.exists() else []
    wake_marks = (tmp / "state" / "start-wake.log").read_text().split() if (tmp / "state" / "start-wake.log").exists() else []
    check(len(wake_marks) >= len(sent) > 0 and set(wake_marks) == {"1"} and "deploy:host" not in devenv_log.read_text()[seen:],
          f"the dispatcher's pool:start runs under COORDINATOR_WAKE=1 and the tick opens no deploy ({wake_marks})")
    query = next((a for a in map(json.loads, gh_log.read_text().splitlines()) if "search/issues" in a), [])
    check(r.returncode == 0 and query[-7:-6] == ["q=user:sammasak author:sammasak is:issue is:open archived:false label:approved -label:blocked -label:needs-decision -label:needs-live updated:>=" + since]
          and [s["authorized_by"]["issue_url"] for s in sent] == ["https://github.com/sammasak/nixos-config/issues/1237", "https://github.com/sammasak/skills/issues/10"],
          f"one tick searches the owner's own open approved issues without a hold updated since the dispatcher's first tick and pool:starts each, never a PR, another account's, one approved before that tick, held, closed, not the owner's or edited after its approval (got {r.returncode}, {query}, {sent}, {r.stdout!r})")
    check("sammasak/skills#12" not in r.stdout and "dispatch: coord:sammasak/skills#13: not open, not the owner's, not approved or held now" in r.stdout
          and "dispatch: coord:sammasak/skills#14: not open, not the owner's" in r.stdout and "dispatch: coord:sammasak/skills#16: not open, not the owner's" in r.stdout
          and query[-6:-2] == ["-f", "sort=updated", "-f", "order=desc"],
          f"an issue approved before the first tick is left to the Coordinator silently; one held, closed or not the owner's is logged; the search reads the latest updated first (got {r.stdout!r})")
    tid = "cli-" + __import__("hashlib").sha256(b"coord:sammasak/nixos-config#1237").hexdigest()[:16]
    first = sent[0] if sent else {}
    check(set(first) == {"authorized_by", "repo", "rev", "workdir", "prompt"} and first["authorized_by"]["label"] == "approved"
          and first["repo"] == "https://github.com/sammasak/nixos-config" and first["rev"] == sha and first["workdir"] == "."
          and "-----\nIssue 1237\n\nDo the thing.\nAcceptance: a test.\n-----" in first["prompt"] and f"-- pool/{tid} reviewer" in first["prompt"]
          and "Grade: N/10 (head <sha>)" in first["prompt"] and "Stop before any deploy" in first["prompt"] and "naming #1237" in first["prompt"],
          f"the start names the approved label, the https repo, the default branch head, the root workdir and a prompt with the title and text inside the data block and the rules, its reviewer line on the session's own id (got {first})")
    check(calls() == 0 and "dispatch: coord:sammasak/nixos-config#1237 at " + sha + ": pool:start exited 0: done" in r.stdout
          and "the search found" not in r.stdout,
          f"the dispatch makes no model call (a logging claude with a credential present saw none) and logs each start with its outcome (got {r.stdout!r})")
    r = run({"FAKE_GH_SEARCH": str(found), "FAKE_GH_HEAD": "d" * 40})
    check(r.returncode == 0 and count() == 2 and "pool:start exited" not in r.stdout,
          f"the next tick starts nothing, the head moved or not: the audit holds a pool:start for each key (got {r.stdout!r})")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 20)]}))
    run({"FAKE_GH_SEARCH": str(found), "FAKE_START_OUTCOME": "outcome_unknown"})
    r = run({"FAKE_GH_SEARCH": str(found), "FAKE_GH_HEAD": "d" * 40})
    check(count() == 3 and "skills#20" not in r.stdout, "a start whose outcome was unknown is never submitted again (the skill's rule; exec-pool would refuse a new rev under the key)")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 21)]}))
    for e in ({"FAKE_START_GATE": "busy"}, {"FAKE_START_GATE": "busy"}, {"FAKE_START_OUTCOME": "pool_unavailable"}, {"FAKE_START_OUTCOME": "capability_unoffered"}):
        r = run(dict(e, FAKE_GH_SEARCH=str(found), FAKE_GH_HEAD="e" * 40))
    check(count() == 7 and not (state / "dispatch.failures").exists() and "pool:start exited 1: capability_unoffered" in r.stdout,
          f"a transient failure, before the attempt line (busy) or after it with nothing queued (pool_unavailable, capability_unoffered), is logged and retried every tick, never counted (got {r.stdout!r})")
    r = run({"FAKE_GH_SEARCH": str(found), "FAKE_START_OUTCOME": "none"})
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(count() == 8 and "skills#21" not in r.stdout, "an attempt with no outcome line (interrupted) counts as started, as coord:brief counts it")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 22)]}))
    run({"FAKE_GH_SEARCH": str(found), "FAKE_START_OUTCOME": "pool_refused"})
    check(count() == 9 and (state / "dispatch.failures").read_text() == "coord:sammasak/skills#22\n", "a pool_refused start (a key conflict) is a final refusal, counted")
    found.write_text(json.dumps({"total_count": 60, "items": [issue("sammasak/factum", 3, body="ü" * 9000)]}))
    out = []
    for i in range(4):
        out.append(run({"FAKE_GH_SEARCH": str(found), "FAKE_START_GATE": "authorization_missing", "COORDINATOR_WAKEUP_NOW": "1796558400"}).stdout)
    sent = starts.read_text().splitlines()
    big = json.loads(sent[9])["prompt"] if len(sent) > 9 else ""
    pending = (state / "pending.txt").read_text() if (state / "pending.txt").exists() else ""
    check(len(sent) == 12 and "pool:start exited 2: authorization_missing  refused by the gate" in out[0]
          and "dispatch: coord:sammasak/factum#3: refused three times (authorization_missing); left to a Coordinator session" in out[2]
          and calls() == 1 and "factum" not in out[3],
          f"a final refusal of the label gate is counted; the third starts a Coordinator session with it as its pending line, and the dispatcher stops trying it (got {len(sent)} starts, {calls()} sessions, {out!r})")
    check("dispatch: the search found 60 issues and read the first 1" in out[0], "a search with more results than it read says so")
    check(7990 <= len(big.encode()) <= 8000 and "[truncated; the full text is at https://github.com/sammasak/factum/issues/3]" in big and "-- pool/cli-" in big,
          f"a body over the prompt limit is cut to 8000 bytes, multibyte text included, the rules and the issue link kept (got {len(big.encode())} bytes)")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 11)]}))
    r = run({"FAKE_GH_SEARCH": str(found), "FAKE_GH_HEAD": "fail"})
    check(r.returncode == 0 and count() == 12 and "could not read the head commit of sammasak/skills; not started" in r.stdout,
          "an unreadable head commit starts nothing and says so")
    found.write_text(json.dumps({"items": [issue("sammasak/many", n) for n in range(1, 8)]}))
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(r.returncode == 0 and count() == 17 and "dispatch: five starts this tick; coord:sammasak/many#6 and any later issue wait for the next" in r.stdout,
          f"at most five starts a tick (got {count() - 12}, {r.stdout!r})")
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(r.returncode == 0 and count() == 19, "the next tick starts the rest")
    r = run({"FAKE_GH_SEARCH": "fail"})
    check(r.returncode == 0 and "dispatch: the approved-issue search failed (gh: HTTP 403 (gh exited 1) ); nothing started" in r.stdout and "FD9_CLOSED" in (state / "run.log").read_text(),
          f"a failed search is logged and the wake-up still runs coord:changed (got {r.stdout!r})")
    (tmp / "odd.json").write_text('{"items":{"number":1}}')
    r = run({"FAKE_GH_SEARCH": str(tmp / "odd.json")})
    check(r.returncode == 0 and count() == 19 and "dispatch: the approved-issue search failed" in r.stdout,
          "a search answer whose items is not a list starts nothing")
    found.write_text(json.dumps({"items": [issue("sammasak/gone", 1)]}))
    r = run({"FAKE_GH_SEARCH": str(found)}); found.write_text(json.dumps({"items": [issue("sammasak/gone", 1, html_url="x")]}))
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(r.returncode == 0 and count() == 20 and "dispatch: coord:sammasak/gone#1: could not read the issue; not started" not in r.stdout,
          "a started key is skipped before its issue is read")
    found.write_text(json.dumps({"items": [issue("sammasak/gone", 2, html_url="x")]}))
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(r.returncode == 0 and count() == 20 and "dispatch: coord:sammasak/gone#2: could not read the issue; not started" in r.stdout,
          "an issue the GraphQL read cannot return starts nothing and says so")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 15, edited_at="2099-06-01T00:00:00Z")]}))
    edited = [run({"FAKE_GH_SEARCH": str(found), "COORDINATOR_WAKEUP_NOW": str(1796558400 + 7200 * i)}).stdout for i in (1, 2)]
    check("dispatch: coord:sammasak/skills#15: its text was edited after the approval (2099-01-01T00:00:00Z); not started until it is approved again" in edited[0]
          and calls() == 2 and "skills#15" not in edited[1] and calls() == 2 and count() == 20,
          f"an issue edited after its last approval is not started; the first tick hands it to one Coordinator session, later ticks stay silent (got {calls()} sessions, {edited!r})")
    audit.write_text("not json\n")
    found.write_text(json.dumps({"items": [issue("sammasak/skills", 11)]}))
    r = run({"FAKE_GH_SEARCH": str(found)})
    check(r.returncode == 0 and count() == 20 and "is not JSON lines; nothing started" in r.stdout,
          "an unreadable audit log starts nothing: a session there cannot be ruled out")
    check(calls() == 2, "no dispatch tick called the model; only the Coordinator sessions the third refusal and the edit asked for")
    for f in (audit, claude, tmp / ".claude" / ".credentials.json", state / "pending.txt", state / "sessions.log", state / "quiet.last", state / "pending.attempts"):
        f.unlink(missing_ok=True)
    for f in [*state.glob("wake-*.md"), *state.glob("wake-*.err")]:
        f.unlink()
    fake_claude.write_text(original)


def deploy_checks(deployer, act_path, on_deployer, on_act, decision):
    """deploy-approved against a local origin, a fake Justfile and fake gh, ssh, nix and systemd-run, its clock set by
    faketime (TZ=UTC): what it refuses, what it runs and the one comment it posts per host."""
    faketime = shutil.which("faketime")
    check(faketime is not None, "faketime is on PATH for the clock-dependent cases")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        fakes, state = tmp / "bin", tmp / "state"
        fakes.mkdir(); state.mkdir()
        (fakes / "gh").write_text(
            "#!/bin/sh\n"
            'echo "gh $*" >> "$T/calls.log"\n'
            '[ -z "${FAKE_GH_FAIL:-}" ] || exit 1\n'
            'case "$2" in */comments) f=${4#body=@}; { cat "$f"; echo "=====" ; } >> "$T/comments.log"; echo "{}";;\n'
            '  graphql) printf \'%s\' "$FAKE_ISSUE"; exit "${FAKE_GH_RC:-0}";; *) exit 9;; esac\n')
        (fakes / "ssh").write_text(
            "#!/bin/sh\n"
            'echo "ssh $*" >> "$T/calls.log"\n'
            '[ -z "${FAKE_SSH_DOWN:-}" ] || exit 255\n'
            'case "$*" in *list-units*) printf \'%s\' "${FAKE_BUSY:-}";; esac\n')
        (fakes / "nix").write_text('#!/bin/sh\necho "nix $*" >> "$T/calls.log"\n[ -z "${FAKE_NIX_FAIL:-}" ] || exit 1\n'
                                   'h=${3#.#deploy.nodes.}; h=${h%.hostname}; [ -z "${FAKE_ALIAS:-}" ] || h=$h.lan; printf %s "$h"\n')
        (fakes / "systemd-run").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$T/systemd-run.args"\nexit "${FAKE_RUN_RC:-0}"\n')
        (fakes / "devenv").write_text('#!/bin/sh\necho "devenv $*" >> "$T/calls.log"\n')
        for f in fakes.iterdir():
            f.chmod(0o755)

        def git(*a, cwd=tmp, date=None):
            e = dict(os.environ, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date) if date else None
            return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True, env=e).stdout.strip()
        origin, work = tmp / "origin.git", tmp / "work"
        git("init", "-q", "--bare", "-b", "main", str(origin))
        git("init", "-q", "-b", "main", str(work))
        (work / "scripts").mkdir()
        (work / "scripts" / "hosts-table.sh").write_text('#!/bin/sh\ncase "$2" in black-pi|msi-ms7758|asus-b460m) exit 0;; esac\nexit 1\n')
        (work / "scripts" / "hosts-table.sh").chmod(0o755)
        (work / "Justfile").write_text(
            "deploy HOST:\n"
            "    @echo \"deploy: fake {{HOST}} ungated=${DEPLOY_UNGATED:-unset}\"\n"
            "    @echo 'post-deploy: system running, `fenced` line'\n"
            "    @echo noise\n"
            "    @sleep ${FAKE_DEPLOY_SLEEP:-0}\n"
            "    @exit ${FAKE_DEPLOY_RC:-0}\n")
        ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
        git("add", ".", cwd=work); git(*ident, "commit", "-qm", "base", cwd=work, date="2026-12-07T08:00:00Z")
        sha = git("rev-parse", "HEAD", cwd=work)
        (work / "later").write_text("y"); git("add", "later", cwd=work)
        git(*ident, "commit", "-qm", "later", cwd=work, date="2026-12-07T09:30:00Z")
        sha2 = git("rev-parse", "HEAD", cwd=work)
        git("push", "-q", str(origin), "main", cwd=work)
        git("checkout", "-qb", "side", sha, cwd=work); (work / "x").write_text("x"); git("add", "x", cwd=work)
        git(*ident, "commit", "-qm", "side", cwd=work, date="2026-12-07T08:30:00Z"); git("push", "-q", str(origin), "side", cwd=work)
        side = git("rev-parse", "HEAD", cwd=work)
        checkout = state / "deploy-approved" / "nixos-config"
        checkout.parent.mkdir(parents=True)
        git("clone", "-q", str(origin), str(checkout))

        def issue(labels=("approved", "needs-live"), approved="2026-12-07T09:00:00Z", edited=None, by="sammasak", relabel=(),
                  body="Deploy main.\r\ndeploy-hosts: black-pi msi-ms7758, asus-b460m\r\nRun it from lenovo; do not deploy acer-swift.", **over):
            d = {"state": "OPEN", "author": {"login": "sammasak"}, "body": body, "createdAt": "2026-12-06T12:00:00Z", "lastEditedAt": edited,
                 "labels": {"nodes": [{"name": n} for n in labels]},
                 "reactions": {"nodes": [{"createdAt": approved, "user": {"login": by}}] if approved else []},
                 "timelineItems": {"nodes": [{"createdAt": "2026-12-06T12:01:00Z", "label": {"name": "needs-live"}},
                                             {"createdAt": "2026-12-06T12:02:00Z", "label": {"name": "approved"}}, {}]
                                   + [{"createdAt": t, "label": {"name": n}} for n, t in relabel]}}
            d.update(over)
            return json.dumps({"data": {"repository": {"issue": d}}})

        env = {"PATH": f"{fakes}:/run/current-system/sw/bin", "HOME": str(tmp), "XDG_STATE_HOME": str(state), "T": str(tmp),
               "TZ": "UTC", "FAKE_ISSUE": issue()}
        done = state / "deploy-approved" / "done"

        def fresh():
            for f in ("calls.log", "comments.log", "systemd-run.args"):
                (tmp / f).unlink(missing_ok=True)

        def calls():
            return (tmp / "calls.log").read_text() if (tmp / "calls.log").exists() else ""

        def comments():
            return (tmp / "comments.log").read_text() if (tmp / "comments.log").exists() else ""

        def start(inp, at="2026-12-07 10:00:00", **e):
            fresh()
            return subprocess.run([faketime, at, str(deployer), "start", inp], env=dict(env, **e), capture_output=True, text=True)

        def run(host="black-pi", at="2026-12-07 10:00:00", rev=None, frozen=False, **e):
            fresh()
            return subprocess.run([faketime, *(["-f"] if frozen else []), at, str(deployer), "run", "1219", host, rev or sha],
                                  env=dict(env, **e), capture_output=True, text=True)

        good = json.dumps({"issue": 1219, "host": "black-pi", "sha": sha})
        r = start(good)
        args = (tmp / "systemd-run.args").read_text().splitlines() if (tmp / "systemd-run.args").exists() else []
        check(r.returncode == 0 and json.loads(r.stdout)["unit"] == "deploy-approved-black-pi"
              and args[:4] == ["--user", "--unit=deploy-approved-black-pi", "--collect", "--quiet"] and "TimeoutStopSec=300" in args
              and "--setenv=PATH=/run/current-system/sw/bin:/etc/profiles/per-user/lukas/bin" in args and f"--setenv=XDG_STATE_HOME={state}" in args
              and args[-5:] == [str(deployer.resolve()), "run", "1219", "black-pi", sha] and "ssh" not in calls() and comments() == ""
              and "gh api graphql" in calls(),
              f"start reads the issue over GraphQL, then hands run ISSUE HOST SHA to a transient user unit, posting nothing (rc {r.returncode}, {r.stderr.strip()}, {args})")
        later = json.dumps({"issue": 1219, "host": "black-pi", "sha": sha2})
        r = start(later)
        check(r.returncode == 3 and sha in r.stderr and sha2 in r.stderr and not (tmp / "systemd-run.args").exists() and comments() == "",
              f"start refuses a later main sha, names the approved one, starts no unit and posts nothing (rc {r.returncode}, {r.stderr.strip()[:200]})")
        r = start(json.dumps({"issue": 1219, "host": "black-pi", "sha": "d" * 40}))
        check(r.returncode == 3 and sha in r.stderr and not (tmp / "systemd-run.args").exists() and comments() == "",
              f"start refuses a sha that is not on main at all ({r.stderr.strip()[:200]})")
        shapes = ["{}", '{"issue":"1219","host":"black-pi","sha":"%s"}' % sha, '{"issue":1219,"host":"black-pi","sha":"%s","x":1}' % sha,
                  '{"issue":1219,"host":"black-pi","sha":"%s"}' % sha.upper(), '{"issue":1219,"host":"black-pi","sha":"%s"}' % sha[:39],
                  '{"issue":1219,"host":"black-pi\\n","sha":"%s"}' % sha, '{"issue":0,"host":"black-pi","sha":"%s"}' % sha,
                  '{"issue":1000000000,"host":"black-pi","sha":"%s"}' % sha, '{"issue":1.5,"host":"black-pi","sha":"%s"}' % sha,
                  '{"issue":1219,"host":"","sha":"%s"}' % sha, '{"issue":1219,"host":"-x","sha":"%s"}' % sha, "[1]", "not json", ""]
        for inp in shapes:
            r = start(inp)
            check(r.returncode == 3 and calls() == "" and not (tmp / "systemd-run.args").exists(),
                  f"start refuses the input {inp!r} before any gh call or unit (rc {r.returncode})")
        r = start('{"issue":999999999,"host":"a","sha":"%s"}' % sha, FAKE_ISSUE=issue(body="deploy-hosts: a"))
        check(r.returncode == 0, f"the largest issue number and a one-letter host are accepted (rc {r.returncode}, {r.stderr.strip()})")
        r = start('{"issue":1219.0,"host":"black-pi","sha":"%s"}' % sha)
        args = (tmp / "systemd-run.args").read_text().splitlines() if (tmp / "systemd-run.args").exists() else []
        check(r.returncode == 0 and args[-3:-1] == ["1219", "black-pi"], f"an integral float issue (1219.0) is passed on as 1219 ({args[-3:]})")
        for argv in (["0", "black-pi", sha], ["1219", "Black-pi", sha], ["1219", "black-pi", sha[:39]], ["1219.0", "black-pi", sha], ["1219", "black-pi"]):
            fresh()
            r = subprocess.run([str(deployer), "run", *argv], env=env, capture_output=True, text=True)
            check(r.returncode == 3 and calls() == "" and comments() == "", f"run refuses the arguments {argv} before any call")
        r = subprocess.run([str(deployer), "start", good, "extra"], env=env, capture_output=True, text=True)
        check(r.returncode == 3, "a third argument is refused")
        nothing = json.dumps({"data": {"repository": {"issue": None}}})
        for why, iss in (("no needs-live", issue(("approved",))), ("no approved", issue(("needs-live",))),
                         ("blocked", issue(("approved", "needs-live", "blocked"))),
                         ("needs-decision", issue(("approved", "needs-live", "needs-decision"))),
                         ("closed", issue(state="CLOSED")), ("not an issue", nothing),
                         ("whose hold was added after the thumbs-up", issue(relabel=(("blocked", "2026-12-07T09:10:00Z"),))),
                         ("re-labelled approved after the thumbs-up", issue(relabel=(("approved", "2026-12-07T09:10:00Z"),))),
                         ("someone else's", issue(author={"login": "mallory"})),
                         ("without a deploy-hosts: line naming the host, though the text names it", issue(body="deploy black-pi now")),
                         ("naming only a longer word", issue(body="deploy-hosts: black-pix")),
                         ("not approved with a thumbs-up", issue(approved=None)),
                         ("thumbs-up only from someone else", issue(by="mallory")),
                         ("edited after the thumbs-up", issue(edited="2026-12-07T09:05:00Z")),
                         ("approved more than 24 h ago", issue(approved="2026-12-06T09:59:00Z"))):
            r = start(good, FAKE_ISSUE=iss)
            check(r.returncode == 3 and "refused" in r.stderr and not (tmp / "systemd-run.args").exists() and comments() == "",
                  f"start refuses an issue {why}, starts nothing and posts nothing ({r.stderr.strip()[:160]})")
        for host in ("lenovo", "acer-swift"):
            r = start(json.dumps({"issue": 1219, "host": host, "sha": sha}))
            check(r.returncode == 3 and "deploy-hosts" in r.stderr, f"{host}, named in the text but not on the deploy-hosts: line, is refused")
        r = start(good, FAKE_ISSUE=issue(relabel=(("agent:pool-running", "2026-12-07T09:10:00Z"),)))
        check(r.returncode == 0, "another label changed after the thumbs-up does not void it")
        r = start(good, FAKE_ISSUE='{"data":{"repository":{"issue":null}},"errors":[{"type":"NOT_FOUND"}]}', FAKE_GH_RC="1")
        check(r.returncode == 2 and not (tmp / "systemd-run.args").exists(), "a PR number (GraphQL NOT_FOUND, gh exit 1) is a read failure (2), never a start")
        r = start(good, FAKE_ISSUE=issue(edited="2026-12-07T08:55:00Z"))
        check(r.returncode == 0, "a body edited before the thumbs-up is accepted")
        r = start(good, FAKE_GH_FAIL="1")
        check(r.returncode == 2 and not (tmp / "systemd-run.args").exists(), "an unreadable issue is a failure (2), never a start")
        r = start(good, FAKE_RUN_RC="1")
        check(r.returncode == 2 and "could not start" in r.stderr, "a unit that cannot start (one for the host already runs) is a failure")

        r = run(DEPLOY_UNGATED="1")
        c = comments()
        check(r.returncode == 0 and "Deploy of `black-pi` at `%s`: **ok**" % sha in c and "deploy: fake black-pi ungated=unset" in c
              and "(bounded to 480 min)" in c and "post-deploy: system running, 'fenced' line" in c and "noise" not in c and c.count("=====") == 1
              and "-- deploy-approved on lenovo (automated; not the owner)" in c and (done / "1219-black-pi").read_text().strip() == sha
              and git("rev-parse", "HEAD", cwd=checkout) == sha and calls().count("gh api graphql") == 2,
              f"run checks the approval twice, checks out main as approved, deploys with DEPLOY_UNGATED unset within 8 h and posts one comment (rc {r.returncode}, {r.stderr.strip()[:200]}, {c[:300]!r})")
        check("ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes deploy@black-pi true" in calls()
              and "list-units --plain --no-legend --state=active,activating,deactivating 'exec-pool-exec@*'" in calls(),
              "run asks the target over ssh whether it answers and whether a pool slot runs a turn")
        r = run()
        check(r.returncode == 3 and "deployed under" in comments() and "Nothing was deployed" in comments() and comments().count("=====") == 1,
              "a second run under the same issue for the same host is refused, in one comment")
        (done / "1219-black-pi").unlink()
        r = run(rev=sha2)
        check(r.returncode == 3 and f"which is {sha}" in comments(), "main merged after the approval is refused, naming the approved sha")
        r = run(rev=side)
        check(r.returncode == 3 and "as it stood at the owner's approval" in comments(), "a sha off origin/main is refused")
        r = run(at="2026-12-07 10:00:00", rev=sha2, FAKE_ISSUE=issue(approved="2026-12-07T09:45:00Z"))
        check(r.returncode == 0 and "**ok**" in comments(), f"a later approval covers the later main ({r.stderr.strip()[:160]})")
        (done / "1219-black-pi").unlink()
        r = run(FAKE_DEPLOY_RC="4")
        c = comments()
        check(r.returncode == 4 and "**failed (exit 4)**" in c and "noise" in c and not (done / "1219-black-pi").exists() and c.count("=====") == 1,
              "a failed deploy is posted once with its exit and log tail, and leaves no done record")
        for at, why in (("2026-12-12 10:00:00", "on a Saturday"), ("2026-12-07 07:00:00", "before 08:30"),
                        ("2026-12-07 19:01:00", "within 2 h of 21:00"), ("2026-12-07 22:00:00", "after 21:00")):
            for host in ("msi-ms7758", "asus-b460m"):
                r = run(host, at, rev=sha2, FAKE_ISSUE=issue(approved="2026-12-07T09:45:00Z" if at.startswith("2026-12-07") else at[:10] + "T06:00:00Z"))
                check(r.returncode == 3 and "is outside the power window" in comments() and "ssh" not in calls() and "deploy: fake" not in comments(),
                      f"{host} is refused {why}, without ssh or a deploy ({r.stderr.strip()[:120]})")
        r = run("msi-ms7758", "2026-12-12 10:00:00", rev=sha2, FAKE_ALIAS="1", FAKE_ISSUE=issue(approved="2026-12-12T06:00:00Z"))
        check(r.returncode == 3 and "is outside the power window" in comments() and "ssh" not in calls(),
              f"a windowed host whose deploy hostname is an alias (msi-ms7758.lan) still gets its window, by flake attribute ({r.stderr.strip()[:120]})")
        r = run("msi-ms7758", "2026-12-07 10:00:00")
        check(r.returncode == 0 and "**ok**" in comments() and "(bounded to 480 min)" in comments(), f"msi-ms7758 is deployed inside its window ({r.stderr.strip()[:160]})")
        (done / "1219-msi-ms7758").unlink()
        r = run("msi-ms7758", "2026-12-07 08:15:00", TZ="CET-1")
        check(r.returncode == 3 and "is outside the power window" in comments(), f"outside UTC (TZ=CET-1) 08:15 local is still before the window ({r.stderr.strip()[:160]})")
        r = run("msi-ms7758", "2026-12-07 08:45:00", TZ="CET-1")
        check(r.returncode == 0 and "**ok**" in comments(), f"outside UTC (TZ=CET-1) 08:45 local is inside the window ({r.stderr.strip()[:160]})")
        r = run("asus-b460m", "2026-12-11 18:55:00", rev=sha2, frozen=True, FAKE_ISSUE=issue(approved="2026-12-11T06:00:00Z"))
        check(r.returncode == 0 and "**ok**" in comments() and "(bounded to 110 min)" in comments(),
              f"asus-b460m on a Friday 2 h 5 min before 21:00 is deployed, bounded to end 15 min before the power-off ({r.stderr.strip()[:160]})")
        fresh()
        p = subprocess.Popen([faketime, "2026-12-07 10:00:00", str(deployer), "run", "1219", "black-pi", sha], env=dict(env, FAKE_DEPLOY_SLEEP="30"),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        fresh_wait = time.monotonic() + 60
        while time.monotonic() < fresh_wait and not list((state / "deploy-approved").glob("black-pi-*.log")):
            time.sleep(0.2)
        time.sleep(1)
        os.killpg(p.pid, signal.SIGTERM)
        p.communicate(timeout=60)
        posted_by = time.monotonic() + 60
        while time.monotonic() < posted_by and "=====" not in comments():
            time.sleep(0.2)
        time.sleep(1)
        c = comments()
        check(c.count("=====") == 1 and "did not finish: the deploy (log" in c and "ended with exit 143" in c
              and "whether it activated is unknown" in c and not (done / "1219-black-pi").exists(),
              f"a TERM during the deploy (a unit stop) posts one 'did not finish' comment with exit 143 ({c[:200]!r})")
        for f in (state / "deploy-approved").glob("black-pi-*.log"):
            f.unlink()
        r = run("black-pi", FAKE_SSH_DOWN="1")
        check(r.returncode == 3 and "asleep or unreachable" in comments() and "list-units" not in calls() and "deploy: fake" not in comments(),
              "a host that does not answer ssh is refused, not woken")
        r = run("black-pi", FAKE_BUSY="exec-pool-exec@pool1.service loaded active running x\n")
        check(r.returncode == 3 and "exec-pool-exec@pool1.service" in comments() and "deploy: fake" not in comments(),
              "a host running a pool session turn is refused, the unit named")
        r = run("acer-swift", FAKE_ISSUE=issue(body="deploy-hosts: acer-swift"))
        check(r.returncode == 3 and "not a deploy node" in comments(), "a host the hosts table lacks is refused")
        (checkout / "stray").write_text("x")
        r = run("black-pi")
        check(r.returncode == 3 and "is dirty" in comments() and "deploy: fake" not in comments(), "a dirty deploy checkout (an untracked file) is refused")
        (checkout / "stray").unlink()
        r = run("black-pi", FAKE_NIX_FAIL="1")
        check(r.returncode == 2 and "did not finish: the target's evaluation ended with exit 2 (could not evaluate the hostname of black-pi)" in comments()
              and comments().count("=====") == 1, "a failure after start (the hostname's evaluation) is posted on the issue, once")
        good_origin = git("remote", "get-url", "origin", cwd=checkout)
        git("remote", "set-url", "origin", str(tmp / "gone.git"), cwd=checkout)
        r = run("black-pi")
        check(r.returncode == 2 and "the checkout ended with exit 2 (git fetch origin failed)" in comments(), "a failed fetch is posted on the issue")
        git("remote", "set-url", "origin", good_origin, cwd=checkout)
        r = run("black-pi", FAKE_ISSUE=issue(("needs-live",)))
        check(r.returncode == 3 and "does not carry both" in comments() and "deploy: fake" not in comments(), "run checks the label again before it deploys")
        r = run("black-pi", FAKE_GH_FAIL="1")
        check(r.returncode == 2 and comments() == "", "run fails (2) without a deploy when GitHub cannot be read, and cannot post either")
        r = subprocess.run([faketime, "2026-12-07 10:00:00", str(act_path), "deploy:host", good], env=env, capture_output=True, text=True)
        check(r.returncode == 0 and "devenv" not in calls() and (tmp / "systemd-run.args").exists(),
              f"coordinator-act deploy:host reaches deploy-approved start, never devenv ({r.stderr.strip()[:160]})")
        r = subprocess.run([str(act_path), "deploy:host", '{"issue":1219}'], env=env, capture_output=True, text=True)
        check(r.returncode == 3, "coordinator-act deploy:host passes deploy-approved's refusal of a short object through")

        audit = state / "coordinator" / "audit.jsonl"
        audit.parent.mkdir()
        opened = {"audit_id": "a1", "phase": "gh", "stage": "outcome", "task": "gh:issue", "repo": "sammasak/nixos-config",
                  "title": "deploy black-pi", "at": "2026-12-07T09:58:01Z", "outcome": "done", "number": 1219,
                  "issue_url": "https://github.com/sammasak/nixos-config/issues/1219", "labels": ["needs-live"]}
        audit.write_text(json.dumps({**opened, "stage": "attempt", "outcome": None}) + "\n" + json.dumps(opened) + "\n")
        order = ("Owner order (chat, 2026-12-07T10:58:00+01:00): deploy black-pi\r\ndeploy-hosts: black-pi\n\n"
                 "-- Coordinator (automated; not the owner)")

        def chat(labels=("needs-live",), **over):
            return issue(labels, **{"approved": None, "body": order, "createdAt": "2026-12-07T09:58:00Z", **over})
        oneshot = json.dumps({"issue": 1219, "host": "black-pi"})
        for d in (deployer, on_deployer):
            r = subprocess.run([faketime, "2026-12-07 10:00:00", str(d), "start", oneshot], env=env, capture_output=True, text=True)
            args = (tmp / "systemd-run.args").read_text().splitlines() if (tmp / "systemd-run.args").exists() else []
            check(r.returncode == 0 and args[-4:] == ["run", "1219", "black-pi", "origin/main"],
                  f"an owner-approved issue without sha is started as run ISSUE HOST origin/main, switch {'on' if d == on_deployer else 'off'} ({r.stderr.strip()[:120]})")
        r = start(oneshot, FAKE_ISSUE=chat())
        check(r.returncode == 3 and "not_switched" in r.stderr and "sam.herdr.coordinatorWakeup.mayDeploy" in r.stderr
              and not (tmp / "systemd-run.args").exists() and comments() == "",
              f"with the switch off a chat-order issue is refused as not_switched, naming the switch ({r.stderr.strip()[:160]})")

        def on_start(inp=oneshot, via=None, **e):
            fresh()
            argv = [str(on_act), "deploy:host", inp] if via == "act" else [str(on_deployer), "start", inp]
            return subprocess.run([faketime, "2026-12-07 10:00:00", *argv], env=dict(env, **{"FAKE_ISSUE": chat(), **e}), capture_output=True, text=True)
        for via in (None, "act"):
            r = on_start(via=via)
            args = (tmp / "systemd-run.args").read_text().splitlines() if (tmp / "systemd-run.args").exists() else []
            check(r.returncode == 0 and args[-5:] == [str(on_deployer.resolve()), "run", "1219", "black-pi", "origin/main"]
                  and "--setenv=COORDINATOR_WAKE=" in args and comments() == "" and "devenv" not in calls(),
                  f"switch on, interactive{' through coordinator-act' if via else ''}: the chat-order issue is started without approved ({r.stderr.strip()[:160]})")
        r = on_start(json.dumps({"issue": 1219, "host": "black-pi", "sha": sha}))
        check(r.returncode == 3 and sha2 in r.stderr and not (tmp / "systemd-run.args").exists() and comments() == "",
              f"a chat-order start naming a sha other than the origin/main head is refused, naming the head ({r.stderr.strip()[:200]})")
        r = on_start(json.dumps({"issue": 1219, "host": "black-pi", "sha": sha2}))
        check(r.returncode == 0 and "unit" in r.stdout, f"a chat-order start may name the origin/main head ({r.stderr.strip()[:200]})")
        for via in (None, "act"):
            r = on_start(via=via, COORDINATOR_WAKE="1")
            check(r.returncode == 3 and "wake-up session" in r.stderr and not (tmp / "systemd-run.args").exists(),
                  f"from the wake unit (COORDINATOR_WAKE=1{', through coordinator-act' if via else ''}) a chat-order issue is refused")
        for why, iss, aud in (("with a hold", chat(("needs-live", "blocked")), None),
                              ("without needs-live", chat(("enhancement",)), None),
                              ("whose host is not on its deploy-hosts: line", chat(body=order.replace("deploy-hosts: black-pi", "deploy-hosts: msi-ms7758")), None),
                              ("edited after it was opened", chat(lastEditedAt="2026-12-07T09:59:00Z"), None),
                              ("opened more than 24 h ago", chat(createdAt="2026-12-06T09:59:00Z"), None),
                              ("someone else wrote", chat(author={"login": "mallory"}), None),
                              ("without the audit line (only its attempt)", chat(), json.dumps({**opened, "stage": "attempt"}) + "\n"),
                              ("the coordinator did not open (its gh:issue was another number)", chat(), json.dumps({**opened, "number": 1218}) + "\n"),
                              ("whose gh:issue did not finish", chat(), json.dumps({**opened, "outcome": "interrupted"}) + "\n"),
                              ("whose gh:issue line did not carry needs-live", chat(), json.dumps({**opened, "labels": []}) + "\n"),
                              ("whose gh:issue line has no labels", chat(), json.dumps({k: v for k, v in opened.items() if k != "labels"}) + "\n"),
                              ("whose order time is 2 h before it was opened", chat(body=order.replace("2026-12-07T10:58:00+01:00", "2026-12-07T07:58:00Z")), None),
                              ("whose order time is 10 min after it was opened", chat(body=order.replace("2026-12-07T10:58:00+01:00", "2026-12-07T10:08:00Z")), None),
                              ("with no audit log", chat(), "")):
            saved = audit.read_text()
            if aud == "":
                audit.unlink()
            elif aud is not None:
                audit.write_text(aud)
            r = on_start(FAKE_ISSUE=iss)
            audit.write_text(saved)
            check(r.returncode == 3 and "refused" in r.stderr and not (tmp / "systemd-run.args").exists() and comments() == "",
                  f"switch on: a chat-order issue {why} is refused, nothing started or posted ({r.stderr.strip()[:160]})")

        for why, iss, want in (("carrying approved too takes the owner route and needs the thumbs-up", chat(("approved", "needs-live")), "thumbs-up"),
                               ("with neither approved nor an order line", chat(body="deploy-hosts: black-pi"), "does not carry both"),
                               ("whose order line has no RFC 3339 time", chat(body=order.replace("2026-12-07T10:58:00+01:00", "today")), "does not carry both"),
                               ("whose order line is quoted, not at the line start", chat(body="> " + order), "does not carry both")):
            r = on_start(FAKE_ISSUE=iss)
            check(r.returncode == 3 and want in r.stderr and not (tmp / "systemd-run.args").exists(),
                  f"switch on: an issue {why} is not a chat order ({r.stderr.strip()[:160]})")

        def on_run(rev="origin/main", **e):
            fresh()
            return subprocess.run([faketime, "2026-12-07 10:00:00", str(on_deployer), "run", "1219", "black-pi", rev],
                                  env=dict(env, **{"FAKE_ISSUE": chat(), **e}), capture_output=True, text=True)
        for f in done.glob("1219-*"):
            f.unlink()
        r = on_run(rev=sha)
        check(r.returncode == 3 and f"is not the origin/main head, which is {sha2}" in comments() and "Authorized by" not in comments(),
              f"run refuses a chat order at a sha other than the origin/main head, naming it, and claims no authorization ({comments()[:200]!r})")
        r = on_run(COORDINATOR_WAKE="1")
        check(r.returncode == 3 and "wake-up session" in comments() and "deploy: fake" not in comments(), "run refuses a chat order under the wake marker too")
        r = on_run()
        c = comments()
        check(r.returncode == 0 and f"Deploy of `black-pi` at `{sha2}`: **ok**" in c and c.count("=====") == 1
              and f"under sam.herdr.coordinatorWakeup.mayDeploy ({decision})" in c and (done / "1219-black-pi").read_text().strip() == sha2
              and git("rev-parse", "HEAD", cwd=checkout) == sha2,
              f"run deploys a chat order at the origin/main head it fetched, names that sha and cites the decision ({r.stderr.strip()[:160]}, {c[:300]!r})")
        r = on_run()
        check(r.returncode == 3 and "deployed under" in comments(), "a second chat-order deploy of the host under the same issue is refused")
        (done / "1219-black-pi").unlink()
        r = run(rev="origin/main")
        check(r.returncode == 0 and f"Deploy of `black-pi` at `{sha}`: **ok**" in comments() and git("rev-parse", "HEAD", cwd=checkout) == sha
              and "mayDeploy" not in comments(),
              f"an owner-approved run without sha deploys main as it stood at the thumbs-up, not the later head ({r.stderr.strip()[:160]})")
        (done / "1219-black-pi").unlink()
        r = run(rev="origin/main", FAKE_ISSUE=issue(("approved",)))
        c = comments()
        check(r.returncode == 3 and "Deploy of `black-pi` refused: " in c and "origin/main`" not in c,
              f"a refusal before the sha is resolved does not claim to be at origin/main ({c[:200]!r})")
        r = run(FAKE_DEPLOY_RC="124")
        c = comments()
        check(r.returncode == 124 and "failed (exit 124, timed out" in c and "whether it activated is unknown" in c and not (done / "1219-black-pi").exists(),
              f"a deploy that exits 124 says it timed out and that whether it activated is unknown ({c[:300]!r})")

main()
