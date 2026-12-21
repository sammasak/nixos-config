"""agent-run's spool (modules/workers/agents.nix): `agent-run --local` from a non-root user writes a request into
spool/tmp, renames it into spool/new and waits for results/NAME; `agent-run --spool` (agent-run-spool.service, root)
moves each entry into a root-only inbox and refuses a bad name, a symlink, a hard link, another owner, an oversize or
malformed spec and anything but --local before running agent-run's own argument checks, which refuse a repository
outside sam.agents.repos and a bad project or target path. Refusals never reach the lock, the slot or systemctl.
Run: python3 scripts/test-agent-run-spool.py AGENT_RUN REPO"""

import getpass
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

AGENT_RUN, REPO = sys.argv[1], sys.argv[2]
REV = "a" * 40
FAILS = []


def check(ok, what):
    print(("ok   - " if ok else "FAIL - ") + what)
    if not ok:
        FAILS.append(what)


def argv(repo=REPO, project=".", target="scripts/new.py", rounds="3"):
    return ["--local", "--rounds", rounds, "--check-timeout", "900", "--project", project,
            repo, REV, "ticket-1", "python3 -I scripts/test.py", target]


class Spool:
    def __init__(self, root):
        self.root = pathlib.Path(root)
        for d in ("spool/tmp", "spool/new", "inbox", "results"):
            (self.root / d).mkdir(parents=True)
        self.env = dict(os.environ, AGENT_RUN_DIR=str(self.root), AGENT_RUN_SPOOL_USER=getpass.getuser())
        self.env.pop("AGENT_RUN_DIRECT", None)
        self.n = 0

    def plant(self, spec, name=None, raw=None):
        self.n += 1
        name = name or f"{1700000000 + self.n}-{self.n}"
        (self.root / "spool/new" / name).write_text(raw if raw is not None else json.dumps(spec))
        return name

    def drain(self):
        return subprocess.run([AGENT_RUN, "--spool"], env=self.env, text=True, capture_output=True, timeout=60)

    def result(self, name):
        p = self.root / "results" / name
        return json.loads(p.read_text()) if p.exists() else None

    def empty(self):
        return not any((self.root / "spool/new").iterdir()) and not any((self.root / "inbox").iterdir())


def refused(spool, name, words):
    r = spool.result(name)
    return r is not None and r["rc"] == 2 and all(w in r["out"] for w in words), r


with tempfile.TemporaryDirectory() as tmp:
    s = Spool(tmp)
    secret = pathlib.Path(tmp) / "secret"
    secret.write_text("TOPSECRET")
    cases = {
        "repo": (s.plant({"argv": argv(repo="evil/repo"), "prompt": "p"}), ["not in sam.agents.repos"]),
        "repo-traversal": (s.plant({"argv": argv(repo="sammasak/..x"), "prompt": "p"}), ["bad argument"]),
        "project": (s.plant({"argv": argv(project="../etc"), "prompt": "p"}), ["bad project"]),
        "target": (s.plant({"argv": argv(target="../../etc/passwd"), "prompt": "p"}), ["bad target path"]),
        "target-git": (s.plant({"argv": argv(target="a/.git/config"), "prompt": "p"}), ["bad target path"]),
        "rounds": (s.plant({"argv": argv(rounds="9"), "prompt": "p"}), ["bad local budget"]),
        "not-local": (s.plant({"argv": ["evil/repo", REV, "x"] + ["y"] * 9, "prompt": "p"}), ["is not"]),
        "short-argv": (s.plant({"argv": argv()[:-1], "prompt": "p"}), ["is not"]),
        "nul": (s.plant({"argv": argv(target="a\u0000b"), "prompt": "p"}), ["is not"]),
        "not-json": (s.plant(None, raw="--local evil"), ["is not"]),
        "big": (s.plant({"argv": argv(), "prompt": "x" * 300000}), ["256 KiB"]),
    }
    link = s.root / "spool/new" / "1700000999-1"
    link.symlink_to(secret)
    held = pathlib.Path(tmp) / "held"
    held.write_text(json.dumps({"argv": argv(), "prompt": "p"}))
    os.link(held, s.root / "spool/new" / "1700000998-1")
    s.plant({"argv": argv(), "prompt": "p"}, name="evil.json")
    out = s.drain()
    check(out.returncode == 0, f"agent-run --spool drains and exits 0 ({out.returncode}, {out.stderr.strip()[-200:]})")
    for what, (name, words) in cases.items():
        ok, r = refused(s, name, words)
        check(ok, f"a planted spec with a bad {what} is refused with rc 2 ({r})")
    r = s.result("1700000999-1")
    check(r is not None and r["rc"] == 2 and "TOPSECRET" not in r["out"] and "single-link regular file" in r["out"],
          f"a symlinked entry is refused and its target is not read ({r})")
    r = s.result("1700000998-1")
    check(r is not None and r["rc"] == 2 and "single-link regular file" in r["out"],
          f"a hard-linked entry is refused ({r})")
    check(s.result("evil.json") is None, "an entry with a bad name is dropped with no result")
    check(s.empty(), "the spool and the inbox are empty after a drain")
    check(not (s.root / "ticket1").exists() and not (s.root / ".lock").exists(),
          "no refusal reaches the lock or the slot")

    s2 = Spool(pathlib.Path(tmp) / "client")
    client = subprocess.Popen([AGENT_RUN] + argv(repo="evil/repo"), env=s2.env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    client.stdin.write("the prompt")
    client.stdin.close()
    deadline = time.monotonic() + 30
    while not any((s2.root / "spool/new").iterdir()) and time.monotonic() < deadline:
        time.sleep(0.1)
    queued = list((s2.root / "spool/new").iterdir())
    spec = json.loads(queued[0].read_text()) if queued else {}
    check(spec == {"argv": argv(repo="evil/repo"), "prompt": "the prompt"},
          f"agent-run --local as a non-root user spools its argv and prompt ({spec})")
    s2.drain()
    try:
        stdout, stderr = client.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        client.kill()
        stdout, stderr = client.communicate()
    check(client.returncode == 2 and "not in sam.agents.repos" in stdout,
          f"the client prints the service's answer and exits with its code ({client.returncode}, {stdout.strip()!r})")

sys.exit(1 if FAILS else 0)
