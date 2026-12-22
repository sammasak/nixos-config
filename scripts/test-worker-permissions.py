"""#145/#149: Herdr-started Claude Code workers start in bypassPermissions without a prompt, in the nspawn workers only
(docs/nspawn-workers.md; the worker "host" below is the guest of a probe instance added to acer at eval time, the committed
config declaring none);
skills#28: including a pane Herdr's session restore relaunches as a bare `claude --resume <id>` (worker hosts' settings
carry permissions.defaultMode = "bypassPermissions", so the launcher adds no flag; before, a restored worker came back in
auto mode);
plain `claude` and the unattended Coordinator (dontAsk) keep their permissions.
#157: a worker switches models when safeguards flag a message instead of stopping at the choice dialog: worker
hosts' settings carry switchModelsOnFlag, and the launcher hands it to any bypass-mode claude, on every host,
without touching settings.json (lenovo's Coordinator keeps the owner's choice). The pinned Claude Code must
still recognise the setting name, or a version bump would silently bring the stall back.
#487: every host's settings carry crossSessionInbound = "accept", and the pinned Claude Code must still recognise
that name, or a version bump would silently hold peer messages again."""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor


FLAG = "--dangerously-skip-permissions"
WORKER, COORDINATOR = "acer-swift/probe", "lenovo"
P = json.loads(pathlib.Path(sys.argv[1]).read_text())


def launched(host, args, herdr=True, home=None):
    """The argv the host's `claude` fish function gives the real claude, captured by a stand-in on PATH; HERDR_ENV
    takes the launcher's native path, as inside a Herdr pane (coord:spawn's `herdr agent start` types into one)."""
    fn = P[host]["fish"]["claude"]
    launcher = re.search(r"/nix/store/[^ ]+/bin/herdr-agent-launcher", fn).group(0)
    with tempfile.TemporaryDirectory() as d:
        fake = pathlib.Path(d, "claude")
        fake.write_text("#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done\n")
        fake.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        env.update({"PATH": f"{d}:{os.environ['PATH']}", "HOME": home or d}, **({"HERDR_ENV": "1"} if herdr else {}))
        run = subprocess.run([launcher, "claude", *args], env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        return run.stdout.splitlines()


def check(condition, message):
    if not condition:
        print(f"FAIL (scripts/{__file__.rsplit('/', 1)[-1]}): {message}")
        sys.exit(1)
    print(f"PASS: {message}")


def trusted_after_activation(host):
    data = P[host]["activation"]
    script = re.search(r"/nix/store/[^ ]+-accept-claude-startup-dialogs", data).group(0)
    with tempfile.TemporaryDirectory() as home:
        state = pathlib.Path(home, ".claude.json")
        state.write_text(json.dumps({"projects": {"/elsewhere": {"hasTrustDialogAccepted": False}}}))
        subprocess.run([script], check=True, env={**os.environ, "HOME": home})
        got = json.loads(state.read_text())
        return home, got


STARTUP_SECONDS = 30
API_LOOPBACK = "http://127.0.0.1:9"


def git_checkout(path):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True, env=env)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                    "-m", "init"], check=True, env=env)


def task_trust(home, task_id, task=None, env_extra=None):
    """Run the guest's worker-task-trust in HOME, as the resume run sheet does after a restore."""
    return subprocess.run([P[WORKER]["taskTrust"], task_id], env={"PATH": os.environ["PATH"], "HOME": str(home), **(env_extra or {})},
                          capture_output=True, text=True, check=False, timeout=30)


MODE_DIALOGS = ("Yes,Iaccept", "setautomode", "automodeon")


def activate(host, home):
    """The host's own accept-claude-startup-dialogs over HOME's ~/.claude.json, as its Home Manager activation runs it."""
    script = re.search(r"/nix/store/[^ ]+-accept-claude-startup-dialogs", P[host]["activation"]).group(0)
    subprocess.run([script], check=True, env={**os.environ, "HOME": str(home)})


def startup_screen(host, extra=(), flag=True, trusted="work", cwd="work", git=False, prepare=None, activated=False):
    """What `coord:spawn`'s argv shows at startup under the host's rendered settings.json and its pinned Claude Code,
    in a throwaway HOME prepared like a provisioned host (onboarding done, cwd trusted, a dummy API key approved).

    Claude Code 2.1.300 calls its API base URL before it draws the first screen (offline that call waits about 18 s;
    the non-essential-traffic switches do not skip it). So the check runs Claude Code in its own network namespace
    (`unshare --map-current-user -n`: loopback only, the uid stays the caller's, as bypass mode requires) with
    ANTHROPIC_BASE_URL on a closed loopback port: the call fails at once and the dummy key never leaves the host."""
    files, claude = P[host]["home-files"], P[host]["finalPackage"]
    key = "sk-ant-api03-hermetic-startup-check-00000000"
    with tempfile.TemporaryDirectory() as home:
        work = pathlib.Path(home, cwd); work.mkdir(parents=True)
        pathlib.Path(home, trusted).mkdir(parents=True, exist_ok=True)
        pathlib.Path(home, ".claude").mkdir()
        pathlib.Path(home, ".claude/settings.json").write_text(pathlib.Path(files, ".claude/settings.json").read_text())
        pathlib.Path(home, ".claude.json").write_text(json.dumps({
            "hasCompletedOnboarding": True, "projects": {str(pathlib.Path(home, trusted)): {"hasTrustDialogAccepted": True}},
            "customApiKeyResponses": {"approved": [key[-20:]], "rejected": []}}))
        if activated:
            activate(host, pathlib.Path(home))
        if git:
            git_checkout(work)
        if prepare:
            prepare(pathlib.Path(home))
        argv = " ".join([f"{claude}/bin/claude", *extra, *([FLAG] if flag else []), "--model", "claude-opus-5-5"])
        env = {"HOME": home, "PATH": os.environ["PATH"], "SHELL": os.environ.get("SHELL", "/bin/sh"), "TERM": "xterm-256color", "ANTHROPIC_API_KEY": key,
               "ANTHROPIC_BASE_URL": API_LOOPBACK}
        run = subprocess.run(["unshare", "--map-current-user", "-n", "timeout", str(STARTUP_SECONDS), "script", "-qfec", argv, "/dev/null"],
                             cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        out = run.stdout
        netns_ok = not run.stderr.startswith("unshare:")
        check(netns_ok, f"{host}: the startup check runs in its own network namespace (no network)"
              + ("" if netns_ok else f": {run.stderr.strip()[:160]}; unprivileged user namespaces are required"))
    # the TUI places words with cursor moves, so the comparison is on the text with every space removed
    return re.sub(r"\s+", "", re.sub(r"\x1b\][^\x07]*\x07|\x1b\[[0-9;?>]*[A-Za-z]", "", out))


def main():
    for host, worker in ((WORKER, True), (COORDINATOR, False)):
        settings = P[host]["settings"]
        check(settings.get("crossSessionInbound") == "accept",
              f"{host}: settings deliver peer messages from sessions in another permission mode")
        mode = settings.get("permissions", {}).get("defaultMode")
        check((mode == "bypassPermissions") == worker, f"{host}: settings start every claude in bypassPermissions on a worker host only ({mode})")
        if worker:
            check(settings.get("skipDangerousModePermissionPrompt") is True, f"{host}: settings skip the bypass acknowledgment dialog")
            check(settings.get("switchModelsOnFlag") is True, f"{host}: settings switch models when safeguards flag a message (#157)")
        else:
            check("skipDangerousModePermissionPrompt" not in settings, f"{host}: settings keep the bypass acknowledgment dialog")
            check("switchModelsOnFlag" not in settings, f"{host}: settings leave the safeguards model-switch choice to the owner")
        fish = P[host]["fish"]
        check(FLAG not in fish["claude"], f"{host}: plain claude (interactive) gets no bypass flag")
        check("claude-worker" not in fish, f"{host}: no claude-worker function (a worker host's settings already start bypass)")

    launcher = pathlib.Path("modules/programs/cli/herdr/agent-launcher.sh").read_text()
    check("skipDangerous" not in launcher, "the launcher never skips the acknowledgment dialog itself (settings do)")
    for args in (["--resume", "2438c230-e5ab-4232-9869-9115883906ec"], [], ["--model", "claude-opus-5-5"]):
        got = launched(WORKER, args)
        check(got == args,
              f"{WORKER}: inside a Herdr pane `claude {' '.join(args)}` (a session restore's argv) is unchanged: the settings start it in bypass (got {got})")
    for args in (["--permission-mode", "plan"], ["--permission-mode=default"], ["-p", "hi"], ["--version"]):
        got = launched(WORKER, args)
        check(got == args, f"{WORKER}: `claude {' '.join(args)}` names its own mode or is non-interactive: unchanged (got {got})")
    got = launched(WORKER, ["--resume", "x"], herdr=False)
    check(got == ["--resume", "x"], f"{WORKER}: outside a Herdr pane (SSH, a plain shell) claude is unchanged (got {got})")
    for args in (["--resume", "87ad883f-5df1-4946-94d8-4714fae05c49"], []):
        got = launched(COORDINATOR, args)
        check(got == args, f"{COORDINATOR}: a restored or bare claude in a Herdr pane keeps the owner's mode (got {got})")
    for host in (WORKER, COORDINATOR):
        worker_args, plain_args = launched(host, [FLAG, "--model", "claude-opus-5-5"]), launched(host, ["--model", "claude-opus-5-5"])
        if host == COORDINATOR:
            check(plain_args == ["--model", "claude-opus-5-5"], f"{host}: the launcher passes a non-bypass claude through unchanged ({plain_args})")
        check(worker_args[:1] == ["--settings"] and worker_args[2:] == [FLAG, "--model", "claude-opus-5-5"]
              and json.loads(pathlib.Path(worker_args[1]).read_text()) == {"switchModelsOnFlag": True, "skipDangerousModePermissionPrompt": True},
              f"{host}: a bypass-mode claude (coord:spawn's argv) gets --settings switchModelsOnFlag and the skipped acknowledgment from the launcher")
    # a Herdr restore keeps the mode the session's transcript last recorded, on every host
    sid = "5c783685-567d-4e43-8a42-8a6f1dac2283"
    for mode, want_flag in (("bypassPermissions", True), ("default", False), ("auto", False)):
        with tempfile.TemporaryDirectory() as home:
            proj = pathlib.Path(home, ".claude/projects/-home-lukas-x"); proj.mkdir(parents=True)
            proj.joinpath(f"{sid}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (
                {"type": "permission-mode", "permissionMode": "bypassPermissions" if mode != "bypassPermissions" else "default", "sessionId": sid},
                {"type": "user", "permissionMode": mode, "sessionId": sid},
                {"type": "permission-mode", "permissionMode": mode, "sessionId": sid})))
            for host in (COORDINATOR, "msi-ms7758"):
                got = launched(host, ["--resume", sid], home=home)
                want = ["--settings", got[1], FLAG, "--resume", sid] if want_flag else ["--resume", sid]
                check(got == want, f"{host}: a restored session last in {mode} comes back {'in' if want_flag else 'without'} bypass (got {got})")
            got = launched(COORDINATOR, ["--resume", sid], herdr=False, home=home)
            check(got == ["--resume", sid], f"{COORDINATOR}: outside a Herdr pane a resume is unchanged (got {got})")

    # #157 only works if the pinned Claude Code still reads switchModelsOnFlag: a version bump that drops or renames it
    # would leave every check above green while workers silently stall at the safeguards dialog again. Grep the binary.
    wrapped = pathlib.Path(P[WORKER]["package"])
    found = subprocess.run(["grep", "-rqa", "switchModelsOnFlag", str(wrapped)]).returncode == 0
    check(found, f"the pinned Claude Code ({wrapped.name}) recognises switchModelsOnFlag; if this fails a Claude Code "
                 "upgrade dropped or renamed the setting and #157 workers will stop at the model-switch dialog again")
    found = subprocess.run(["grep", "-rqa", "crossSessionInbound", str(wrapped)]).returncode == 0
    check(found, f"the pinned Claude Code ({wrapped.name}) recognises crossSessionInbound; if this fails a Claude Code "
                 "upgrade dropped or renamed the setting and peer messages across permission modes are held again")

    with tempfile.TemporaryDirectory() as d:
        home = pathlib.Path(d)
        repo = home / "work/t2/repo"
        repo.mkdir(parents=True)
        git_checkout(repo)
        (home / "work/t2/task.json").write_text(json.dumps({"id": "t2"}))
        (home / "work/t3").mkdir()
        (home / "work/t3/task.json").write_text(json.dumps({"id": "t3"}))
        (home / "work/t3/repo").symlink_to(repo)
        (home / "work/t4/repo").mkdir(parents=True)
        (home / "work/t4/task.json").write_text(json.dumps({"id": "t4"}))
        (home / "work/t6/repo/.git").mkdir(parents=True)
        (home / "work/t6/task.json").write_text(json.dumps({"id": "t6"}))
        (home / "work/t5").mkdir()
        (home / "work/t5/task.json").write_text(json.dumps({"id": "other"}))
        state = home / ".claude.json"
        for task_id, why in (("t3", "a repo that is a symlink"), ("t4", "a repo that is no git checkout"),
                             ("t5", "a task.json naming another task"), ("t6", "a repo whose .git is an empty directory"), ("t9", "no task.json"), ("..", "an id that is a path")):
            state.write_text('{"projects": {}}')
            r = task_trust(home, task_id)
            check(r.returncode != 0 and json.loads(state.read_text()) == {"projects": {}},
                  f"worker-task-trust refuses {why} and trusts nothing ({r.returncode}: {r.stderr.strip()[:120]})")
        state.write_text("[]")
        r = task_trust(home, "t2")
        check(r.returncode == 1 and state.read_text() == "[]",
              f"worker-task-trust leaves a ~/.claude.json that is not Claude Code's state object alone ({r.stderr.strip()[:120]})")
        state.write_text(json.dumps({"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True}}}))
        r = task_trust(home, "t2")
        got = json.loads(state.read_text())
        check(r.returncode == 0 and got == {"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True},
                                                                       str(repo): {"hasTrustDialogAccepted": True}}}
              and sorted(p.name for p in home.iterdir()) == [".claude.json", "work"],
              f"worker-task-trust adds the root's trust and keeps the rest of ~/.claude.json, leaving no temp file ({got})")

    doc = pathlib.Path("docs/nspawn-workers.md").read_text()
    recipe = re.search(r"```fish\n(set -l root \(worker-task-trust .*?)```", doc, re.S).group(1)
    with tempfile.TemporaryDirectory() as d:
        home, bin_dir = pathlib.Path(d, "home"), pathlib.Path(d, "bin")
        bin_dir.mkdir()
        repo = home / "work/t7/repo"
        repo.mkdir(parents=True)
        git_checkout(repo)
        (home / "work/t7/task.json").write_text(json.dumps({"id": "t7"}))
        (home / "work/t8/repo").mkdir(parents=True)
        (home / "work/t8/task.json").write_text(json.dumps({"id": "t8"}))
        (home / ".claude.json").write_text('{"projects": {}}')
        log = pathlib.Path(d, "launched")
        (bin_dir / "claude").write_text(f"#!/bin/sh\nprintf '%s %s\\n' \"$PWD\" \"$*\" >> {log}\n")
        (bin_dir / "claude").chmod(0o755)
        (bin_dir / "worker-task-trust").symlink_to(P[WORKER]["taskTrust"])
        for task_id, launches in (("t9", None), ("t8", None), ("t7", f"{repo} --resume sid-{'t7'}")):
            log.unlink(missing_ok=True)
            r = subprocess.run(["fish", "--no-config", "-c", recipe], cwd=home, capture_output=True, text=True, timeout=60,
                               env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "ID": task_id,
                                    "SID": f"sid-{task_id}"})
            got = log.read_text().strip() if log.exists() else None
            check(got == launches and (r.returncode == 0) == (launches is not None),
                  f"the documented fish resume recipe for {task_id} {'launches claude in the repo root' if launches else 'refuses and never launches claude'}"
                  f" (rc {r.returncode}, launched {got!r})")

    home, got = trusted_after_activation(WORKER)
    want = {home, *(f"/home/lukas/{d}" for d in ("claude-code-skills", "knowledge", "nixos-config", ".cache/wt", "work")), "/tmp"}
    trusted = {d for d, p in got["projects"].items() if p.get("hasTrustDialogAccepted")}
    check(trusted == want, f"{WORKER}: activation trusts $HOME and the declared dirs only (got {sorted(trusted)})")
    check(got.get("hasSeenAutoDefaultNudge") is True, f"{WORKER}: activation dismisses the auto-mode default nudge")
    home, got = trusted_after_activation(COORDINATOR)
    trusted = {d for d, p in got["projects"].items() if p.get("hasTrustDialogAccepted")}
    want = {home, *P[COORDINATOR]["trustedDirs"]}
    check(trusted == want and "/home/lukas/.cache/wt" in want, f"{COORDINATOR}: activation trusts $HOME and its declared dirs only (got {sorted(trusted)})")

    # #149: the coord:spawn argv against each host's rendered settings, the setting itself under test
    # the worker runs the argv the launcher hands the real claude, --settings included (#157): it must still start
    worker_extra = launched(WORKER, [FLAG])[:2]
    # skills#28: the bare argv a Herdr restore types, through the worker's launcher, must also land in bypassPermissions
    # the three startups wait out their timeout, so they run side by side
    trusted_roots = []

    def restored(home):
        (home / "work/t1/task.json").write_text(json.dumps({"schema": 1, "id": "t1", "state": "running"}))
        r = task_trust(home, "t1")
        trusted_roots.append((r.returncode, r.stdout.strip(), str(home / "work/t1/repo"), r.stderr.strip()))

    with ThreadPoolExecutor() as pool:
        worker_screen, coordinator_screen, restored_screen, moved_screen, untrusted_screen, parent_screen = (f.result() for f in [
            pool.submit(startup_screen, WORKER, worker_extra), pool.submit(startup_screen, COORDINATOR),
            pool.submit(startup_screen, WORKER, launched(WORKER, []), flag=False),
            pool.submit(startup_screen, WORKER, launched(WORKER, []), flag=False, trusted="elsewhere", cwd="work/t1/repo",
                        git=True, prepare=restored, activated=True),
            pool.submit(startup_screen, WORKER, launched(WORKER, []), flag=False, trusted="elsewhere", cwd="work/t1/repo",
                        git=True, activated=True),
            pool.submit(startup_screen, WORKER, launched(WORKER, []), flag=False, cwd="work/t1/repo", git=True,
                        activated=True)])
    check("trustthisfolder" in untrusted_screen,
          f"{WORKER}: a git checkout under no trusted dir stops at the folder-trust dialog (this check sees it): {untrusted_screen[-160:]}")
    check("trustthisfolder" in parent_screen,
          f"{WORKER}: a git checkout in ~/work/<id>/repo with only ~/work trusted still stops at the folder-trust dialog, so the"
          f" resume must trust the exact root: {parent_screen[-160:]}")
    check(trusted_roots and trusted_roots[0][0] == 0 and trusted_roots[0][1] == trusted_roots[0][2],
          f"{WORKER}: worker-task-trust t1 after the restore trusts and prints the task's repo root ({trusted_roots})")
    check("trustthisfolder" not in moved_screen and not any(d in moved_screen for d in MODE_DIALOGS)
          and "bypasspermissionson" in moved_screen,
          f"{WORKER}: `claude` in the restored git checkout ~/work/t1/repo, after worker-task-trust t1 and with nothing else"
          f" trusted beyond the guest's activation state, reaches its prompt in bypassPermissions with no trust dialog and no mode"
          f" dialog ({', '.join(MODE_DIALOGS)}) (#1688 R2): {moved_screen[-160:]}")
    print(f"{WORKER} restored-pane screen: {restored_screen[-160:]}")
    check("bypasspermissionson" in restored_screen and "Yes,Iaccept" not in restored_screen and "automodeon" not in restored_screen,
          f"{WORKER}: a bare `claude` in a Herdr pane (a session restore) reaches its prompt in bypassPermissions, no dialog, not auto mode")
    for host, screen in ((WORKER, worker_screen), (COORDINATOR, coordinator_screen)):
        check("bypasspermissionson" in screen or "Yes,Iaccept" in screen,
              f"{host}: Claude Code drew its first screen within {STARTUP_SECONDS} s with no network (if not: its startup now waits "
              f"on something other than the API base URL {API_LOOPBACK}, i.e. a network call this offline check cannot answer)")
    print(f"{WORKER} screen: {worker_screen[-160:]}")
    print(f"{COORDINATOR} screen: {coordinator_screen[-240:]}")
    check("BypassPermissionsmode" not in worker_screen and "Yes,Iaccept" not in worker_screen
          and "bypasspermissionson" in worker_screen,
          f"{WORKER}: `claude {FLAG}` (coord:spawn's argv) reaches its prompt in bypassPermissions, no acceptance dialog")
    check("BypassPermissionsmode" in coordinator_screen and "Yes,Iaccept" in coordinator_screen,
          f"{COORDINATOR}: the same argv still stops at the acceptance dialog (the setting is what skips it, worker hosts only)")


if __name__ == "__main__":
    main()
