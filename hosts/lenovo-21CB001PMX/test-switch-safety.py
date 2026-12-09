"""A switch does not fail on a bad ~/.claude.json: the activation step that pre-accepts Claude's dialogs leaves a
~/.claude.json that is not a JSON object alone instead of failing the switch.

The check's derivation depends on lenovo's activation script, which is run here on throwaway homes; two broken scripts
(one failing every case, one overwriting a bad file) must each be reported."""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Any

OWNER = "hosts/lenovo-21CB001PMX/test-switch-safety.py"
failed = 0
VALID = '{"projects": {"/elsewhere": {}}, "theme": "light"}'
CASES = (("missing", None), ("valid", VALID), ("empty", ""), ("half-written", '{"projects": {'), ("an array", "[]"),
         ("two documents", '{"a": 1}\n{"b": 2}\n'), ("an object jq cannot update", '{"projects": 5}'))


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def problems(script: str) -> list[str]:
    out = []
    for case, content in CASES:
        with tempfile.TemporaryDirectory() as home:
            state = pathlib.Path(home, ".claude.json")
            if content is not None:
                state.write_text(content)
            run = subprocess.run([script], env={**os.environ, "HOME": home}, capture_output=True, text=True)
            after = state.read_text() if state.exists() else ""
            stray = sorted(p.name for p in pathlib.Path(home).iterdir() if p.name != ".claude.json")
            if content in (None, VALID):
                try:
                    got = json.loads(after)
                    kept = content is None or (got["theme"] == "light" and "/elsewhere" in got["projects"])
                    ok = (got.get("bypassPermissionsModeAccepted") is True
                          and got["projects"][home]["hasTrustDialogAccepted"] is True
                          and kept and state.stat().st_mode & 0o777 == 0o600)
                except (ValueError, KeyError, TypeError):
                    ok = False
            else:
                ok = after == content and run.stderr.startswith("accept-claude-startup-dialogs:") and run.stderr.count("\n") == 1
            if run.returncode != 0 or not ok or stray:
                out.append(f"{case}: exit {run.returncode}, ok {ok}, stray {stray}")
    return out


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    found = re.search(r"/nix/store/[^ ]+-accept-claude-startup-dialogs", P["claudeActivation"])
    check(found is not None, "lenovo's activation names the accept-claude-startup-dialogs script")
    if found:
        bad = problems(found.group(0))
        check(bad == [], f"~/.claude.json missing, valid, empty, half-written, an array, two documents or a non-updatable object: the activation exits 0, accepts the dialogs or leaves the file with one warning line, mode 0600, no stray files ({bad})")
    with tempfile.TemporaryDirectory() as d:
        fails = pathlib.Path(d, "fails")
        fails.write_text("#!/bin/sh\nexit 1\n")
        clobbers = pathlib.Path(d, "clobbers")
        clobbers.write_text('#!/bin/sh\necho \'{}\' > "$HOME/.claude.json"\n')
        for p in (fails, clobbers):
            p.chmod(0o755)
        check(problems(str(fails)) != [], "seeded: an activation that fails on a bad file is reported")
        check(problems(str(clobbers)) != [], "seeded: an activation that overwrites a bad file is reported")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
