"""Codex's own hooks/list (codex app-server) on a host's rendered files, in a bubblewrap root with the home at its real
path and /etc/codex holding only what the host puts there: a fresh pane opens with no hook trust review only when no hook
is untrusted or modified, and the Bash guard runs only when it is listed. Every hook must be system-managed
(/etc/codex/hooks.json), which needs no trusted_hash, so a deploy that moves a hook's store path changes nothing. Its
argument is the JSON flake-modules/codex-hooks-check.nix writes: the codex and bwrap binaries and each layout's files."""
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading

from gate_probe import check, finish

TIMEOUT = 60
STORE = r"/nix/store/[0-9a-z]{32}-"


def want(home):
    return [
        ("preToolUse", "Bash", STORE + r"codex-validate-bash-hook/bin/codex-validate-bash-hook"),
        ("sessionStart", None, STORE + r"codex-workspace-context-hook/bin/codex-workspace-context-hook"),
        ("sessionStart", None, re.escape(f"bash '{home}/.codex/herdr-agent-state.sh' session")),
        ("userPromptSubmit", None, STORE + r"codex-workspace-context-hook/bin/codex-workspace-context-hook"),
    ]


def hooks_list(spec, layout):
    home = layout["home"]
    with tempfile.TemporaryDirectory() as tmp:
        user, etc = os.path.join(tmp, "home"), os.path.join(tmp, "etc-codex")
        os.makedirs(os.path.join(user, ".codex"))
        os.makedirs(etc)
        os.symlink(layout["config"], os.path.join(user, ".codex", "config.toml"))
        if layout["userHooks"]:
            os.symlink(layout["userHooks"], os.path.join(user, ".codex", "hooks.json"))
        if layout["systemHooks"]:
            os.symlink(layout["systemHooks"], os.path.join(etc, "hooks.json"))
        argv = [spec["bwrap"], "--ro-bind", "/nix", "/nix", "--tmpfs", "/etc", "--ro-bind", etc, "/etc/codex",
                "--bind", user, home, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--clearenv",
                "--setenv", "HOME", home, "--setenv", "CODEX_HOME", f"{home}/.codex", "--", spec["codex"], "app-server"]
        requests = [
            {"id": 1, "method": "initialize",
             "params": {"clientInfo": {"name": "codex-hook-trust", "title": None, "version": "0"}}},
            {"method": "initialized"},
            {"id": 2, "method": "hooks/list", "params": {"cwds": [home]}},
        ]
        with open(os.path.join(tmp, "stderr"), "w+") as err, subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True) as proc:
            lines = queue.Queue()
            threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout] + [lines.put(None)],
                             daemon=True).start()
            proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
            proc.stdin.flush()
            answer = None
            while answer is None:
                try:
                    line = lines.get(timeout=TIMEOUT)
                except queue.Empty:
                    break
                if line is None:
                    break
                message = json.loads(line)
                if message.get("id") == 2:
                    answer = message
            proc.stdin.close()
            try:
                proc.wait(TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.kill()
            if answer is None:
                err.seek(0)
                print(err.read()[-2000:], file=sys.stderr)
                return None
            return (answer.get("result") or {}).get("data", [None])[0]


def main():
    with open(sys.argv[1]) as f:
        spec = json.load(f)
    for name, layout in sorted(spec["layouts"].items()):
        inventory = hooks_list(spec, layout)
        check(inventory is not None, f"{name}: codex app-server answers hooks/list")
        if inventory is None:
            continue
        hooks = inventory.get("hooks", [])
        review = [(h["key"], h["trustStatus"]) for h in hooks if h["trustStatus"] in ("untrusted", "modified")]
        check(not review, f"{name}: no hook needs review, so a fresh pane opens without the trust screen ({review})")
        got = [(h["eventName"], h["matcher"], h["command"]) for h in hooks]
        left = list(got)
        for event, matcher, command in want(layout["home"]):
            hit = next((g for g in left if g[:2] == (event, matcher) and re.fullmatch(command, g[2])), None)
            if hit:
                left.remove(hit)
        check(len(got) == 4 and not left,
              f"{name}: exactly the four hooks: the Bash guard, the workspace context on SessionStart and "
              f"UserPromptSubmit, and Herdr's session state ({got})")
        unmanaged = [h["key"] for h in hooks if not (h["isManaged"] and h["trustStatus"] == "managed"
                                                      and h["source"] == "system" and h["enabled"])]
        check(not unmanaged, f"{name}: every hook is enabled and system-managed from /etc/codex/hooks.json, "
                             f"so no trusted_hash can go stale ({unmanaged})")
        check(not inventory.get("warnings") and not inventory.get("errors"),
              f"{name}: hooks load with no warning or error ({inventory.get('warnings')}, {inventory.get('errors')})")
    finish()


if __name__ == "__main__":
    main()
