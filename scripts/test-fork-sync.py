#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "fork-sync.py"
SHA = "a" * 40

FAKE = """import json, os, sys
args = sys.argv[1:]
method, path = args[2], args[3]
fields = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
with open(os.environ["CALLS"], "a") as f:
    f.write(json.dumps([method, path, fields]) + "\\n")
answers = json.loads(open(os.environ["ANSWERS"]).read())
key = method + " " + path
if key not in answers:
    sys.exit(1)
print(json.dumps(answers[key]))
"""


def check(name: str, got: object, want: object) -> None:
    if got != want:
        print(f"FAIL {name}: got {got!r}, want {want!r}", file=sys.stderr)
        sys.exit(1)
    print(f"PASS {name}")


def run(answers: dict[str, object]) -> tuple[int, str, list[list[object]]]:
    with tempfile.TemporaryDirectory() as d:
        gh = Path(d, "gh")
        gh.write_text(f"#!{sys.executable}\n" + FAKE)
        gh.chmod(0o755)
        Path(d, "answers.json").write_text(json.dumps(answers))
        Path(d, "forks.json").write_text(json.dumps({"open-webui": {"parent": "up/open-webui", "patchBranch": "homelab"}}))
        env = dict(os.environ, CALLS=str(Path(d, "calls")), ANSWERS=str(Path(d, "answers.json")))
        done = subprocess.run(
            [sys.executable, "-I", str(SCRIPT), "--forks", str(Path(d, "forks.json")), "--owner", "me", "--gh", str(gh)],
            capture_output=True, text=True, env=env, check=False)
        calls_file = Path(d, "calls")
        calls = [json.loads(line) for line in calls_file.read_text().splitlines()] if calls_file.exists() else []
        return done.returncode, done.stdout + done.stderr, calls


BASE: dict[str, object] = {
    "GET repos/up/open-webui/releases/latest": {"tag_name": "v0.15.0"},
    "GET repos/up/open-webui/commits/v0.15.0": {"sha": SHA},
}


def compare(status: str) -> dict[str, object]:
    return {f"GET repos/me/open-webui/compare/homelab...{SHA}?per_page=1": {"status": status}}


PULLS = "GET repos/me/open-webui/pulls?state=open&head=me:sync%2Fv0.15.0"
REFS = "GET repos/me/open-webui/git/matching-refs/heads/sync%2Fv0.15.0"
OPENED = {"html_url": "https://github.com/me/open-webui/pull/7"}

rc, out, calls = run(BASE | compare("behind"))
check("up to date: rc", rc, 0)
check("up to date: says so", "homelab holds up/open-webui v0.15.0" in out, True)
check("up to date: writes nothing", [c for c in calls if c[0] != "GET"], [])

rc, out, calls = run(BASE | compare("diverged") | {PULLS: [], REFS: [], "POST repos/me/open-webui/git/refs": {},
                                                    "POST repos/me/open-webui/pulls": OPENED})
check("new release: rc", rc, 0)
writes = [c for c in calls if c[0] == "POST"]
check("new release: branch at the tag", writes[0], ["POST", "repos/me/open-webui/git/refs", ["ref=refs/heads/sync/v0.15.0", f"sha={SHA}"]])
check("new release: PR into the patch branch", writes[1][2][:2], ["base=homelab", "head=sync/v0.15.0"])
check("new release: reports the PR", "opened https://github.com/me/open-webui/pull/7" in out, True)

rc, out, calls = run(BASE | compare("ahead") | {PULLS: [], REFS: [{"ref": "refs/heads/sync/v0.15.0"}],
                                                "POST repos/me/open-webui/pulls": OPENED})
check("branch exists: no second ref", [c[1] for c in calls if c[0] == "POST"], ["repos/me/open-webui/pulls"])

rc, out, calls = run(BASE | compare("ahead") | {PULLS: [OPENED]})
check("PR open: rc", rc, 0)
check("PR open: writes nothing", [c for c in calls if c[0] != "GET"], [])

rc, out, calls = run({"GET repos/up/open-webui/releases/latest": {"name": "no tag"}})
check("bad answer: rc 1", rc, 1)
check("bad answer: names the fork", "open-webui: no tag_name in the answer" in out, True)

rc, out, calls = run({})
check("gh fails: rc 1", rc, 1)
