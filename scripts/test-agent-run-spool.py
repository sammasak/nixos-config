"""agent-run's spool (modules/workers/agents.nix): `agent-run --local` from a non-root user writes a request into
spool/tmp, renames it into spool/new and waits for results/NAME; `agent-run --spool` (agent-run-spool.service, root)
refuses a spool/new that is a symlink or not the owner's directory, moves each entry into a root-only inbox, drops a
bad name and refuses a symlink, a hard link, a directory, a FIFO, an oversize or malformed spec and anything but
--local. It validates one root-owned copy of the spec, so a writer that still holds an fd cannot change what runs, and
then runs agent-run's own argument checks, which refuse a repository outside sam.agents.repos and a bad project or
target path. Refusals never reach the lock or the slot under AGENT_RUN_DIR.
Run: python3 scripts/test-agent-run-spool.py AGENT_RUN REPO"""

import getpass
import json
import os
import pathlib
import subprocess
import sys
import stat
import tempfile
import threading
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

    def drain(self, env=None):
        return subprocess.run([AGENT_RUN, "--spool"], env=env or self.env, text=True, capture_output=True, timeout=60)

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
    s.plant({"argv": argv(), "prompt": "p"}, name="..evil")
    s.plant({"argv": argv(), "prompt": "p"}, name=".hidden")
    (s.root / "spool/new/1700000997-1").mkdir()
    (s.root / "spool/new/1700000997-1/inner").write_text("x")
    os.mkfifo(s.root / "spool/new/1700000996-1")
    (s.root / "inbox/1700000995-1").mkdir()
    (s.root / "inbox/1700000995-1/stale").write_text("x")
    last = s.plant({"argv": argv(repo="evil/repo"), "prompt": "p"}, name="1700000995-1")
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
    for what, name in (("directory", "1700000997-1"), ("FIFO", "1700000996-1")):
        r = s.result(name)
        check(r is not None and r["rc"] == 2 and "single-link regular file" in r["out"],
              f"a {what} entry is refused without ending the drain ({r})")
    ok, r = refused(s, last, ["not in sam.agents.repos"])
    check(ok, f"an entry whose name is stale in the inbox is still drained ({r})")
    mode = (s.root / "results" / last).stat().st_mode
    check(stat.S_IMODE(mode) & 0o077 == 0, f"a result is readable by its owner only ({oct(mode)})")
    check(all(s.result(n) is None for n in ("evil.json", "..evil", ".hidden")),
          "entries with a bad name, dot names included, are dropped with no result")
    check(s.empty(), "the spool and the inbox are empty after a drain")
    check(not (s.root / "ticket1").exists() and not (s.root / ".lock").exists(),
          "no refusal reaches the lock or the slot")

    s3 = Spool(pathlib.Path(tmp) / "symlinked")
    victim = pathlib.Path(tmp) / "victim"
    victim.mkdir()
    (victim / "important.conf").write_text("keep")
    (victim / "1700000000-1").write_text(json.dumps({"argv": argv(), "prompt": "p"}))
    (s3.root / "spool/new").rmdir()
    (s3.root / "spool/new").symlink_to(victim)
    out = s3.drain()
    check(out.returncode != 0 and sorted(p.name for p in victim.iterdir()) == ["1700000000-1", "important.conf"],
          f"a spool/new symlinked to another directory is refused and that directory is untouched ({out.returncode})")
    out = s.drain(env=dict(s.env, AGENT_RUN_SPOOL_USER="root"))
    check(out.returncode != 0 and "not a directory of root" in out.stderr,
          f"a spool/new not owned by the spool user is refused ({out.returncode}, {out.stderr.strip()[-200:]})")

    s4 = Spool(pathlib.Path(tmp) / "race")
    good = json.dumps({"argv": argv(target="../x"), "prompt": "p"}).encode()
    bad = json.dumps({"argv": ["--auto", REPO, REV, "pwn", "curl"] + ["x"] * 7, "prompt": "p"}).encode()
    outs = []
    for i in range(40):
        name = f"{1700001000 + i}-1"
        fd = os.open(s4.root / "spool/tmp" / name, os.O_WRONLY | os.O_CREAT, 0o600)
        os.write(fd, good)
        os.rename(s4.root / "spool/tmp" / name, s4.root / "spool/new" / name)
        stop = threading.Event()

        def flip(fd=fd, stop=stop):
            while not stop.is_set():
                for body in (bad, good):
                    os.ftruncate(fd, 0)
                    os.pwrite(fd, body, 0)

        t = threading.Thread(target=flip)
        t.start()
        s4.drain()
        stop.set()
        t.join()
        os.close(fd)
        r = s4.result(name)
        outs.append(r["out"] if r else "no result")
    check(all("bad target path" in o or "is not" in o for o in outs) and not (s4.root / ".lock").exists(),
          f"a spec rewritten through a held fd never runs anything but its validated --local argv ({sorted(set(o[:60] for o in outs))})")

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
