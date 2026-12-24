#!/usr/bin/env python3
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "prove-pr.py"
FAILED: list[str] = []
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def check(name: str, got: object, want: object) -> None:
    if got == want:
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          env=GIT_ENV, capture_output=True, text=True).stdout.strip()


def commit(src: Path, files: dict[str, str], msg: str) -> str:
    for name, text in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_text(text)
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", msg)
    return git(src, "rev-parse", "HEAD")


def remote(tmp: Path, name: str, base: dict[str, str], prs: dict[int, dict[str, str]]) -> tuple[Path, dict[int, str]]:
    """A bare repo with main holding base and refs/pull/N/head for each PR, each one commit on main."""
    src, bare = tmp / f"{name}-src", tmp / f"{name}.git"
    git(tmp, "init", "-q", "-b", "main", str(src))
    main = commit(src, base, "main")
    git(tmp, "init", "-q", "--bare", "-b", "main", str(bare))
    git(src, "push", "-q", str(bare), "main")
    heads = {}
    for n, files in prs.items():
        git(src, "checkout", "-q", "--detach", main)
        heads[n] = commit(src, files, f"pr {n}")
        git(src, "push", "-q", str(bare), f"HEAD:refs/pull/{n}/head")
    return bare, heads


def argv_env(tmp: Path, repo: str, bare: Path, prs: list[int], checks: list[str]) -> tuple[list[str], dict[str, str]]:
    argv = [sys.executable, "-I", str(SCRIPT), "--remote", str(bare), "--workdir", str(tmp / "work"),
            "--lock", str(tmp / "heavy.lock"), *(a for c in checks for a in ("--check", c)), repo, *map(str, prs)]
    return argv, {**GIT_ENV, "HOME": str(tmp / "home"), "PATH": f"{tmp / 'bin'}:{GIT_ENV['PATH']}"}


def prove(tmp: Path, repo: str, bare: Path, prs: list[int], checks: list[str]) -> subprocess.CompletedProcess[str]:
    argv, env = argv_env(tmp, repo, bare, prs, checks)
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         start_new_session=True)
    out, err = wait_group(p, 60)
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def wait_group(p: subprocess.Popen[str], timeout: float) -> tuple[str, str]:
    """Wait for p, and on timeout kill its whole session so no child is left holding a lock."""
    try:
        return p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        return p.communicate()


def refs(bare: Path) -> str:
    return git(bare, "for-each-ref", "--format=%(objectname) %(refname)")


with tempfile.TemporaryDirectory() as t:
    tmp = Path(t)
    (tmp / "heavy.lock").touch()
    (tmp / "heavy.lock").chmod(0o444)
    (tmp / "bin").mkdir()
    (tmp / "bin" / "devenv").write_text(f"#!/bin/sh\necho \"$*\" >> {tmp / 'devenv-runs'}\n")
    (tmp / "bin" / "devenv").chmod(0o755)
    bare, heads = remote(tmp, "stack", {"base": "x\n"}, {11: {"a": "1\n"}, 12: {"b": "2\n"}, 13: {"c": "3\n"}})
    before = refs(bare)
    runs = tmp / "runs"
    p = prove(tmp, "stack", bare, [11, 12, 13], [f"cat a b c base >> {runs}", "exit 3"])
    out = p.stdout
    check("three PRs stack: a failing check exits 1", p.returncode, 1)
    check("main printed", re.search(r"^main=([0-9a-f]{40})$", out, re.M) is not None, True)
    for n, h in heads.items():
        check(f"#{n} head printed", re.search(rf"^#{n} head={h} merge=[0-9a-f]{{40}} tree=[0-9a-f]{{40}}$", out,
                                              re.M) is not None, True)
    check("the check ran once on the stacked tree", runs.read_text() if runs.exists() else None, "1\n2\n3\nx\n")
    check("each check's rc printed", (f"[cat a b c base >> {runs}] rc=0" in out, "[exit 3] rc=3" in out),
          (True, True))
    check("the clone is deleted", list((tmp / "work").iterdir()), [])
    check("nothing pushed", refs(bare), before)

    bare, _ = remote(tmp, "clash", {"f": "x\n"}, {21: {"f": "a\n"}, 22: {"f": "b\n"}})
    p = prove(tmp, "clash", bare, [21, 22], [f"touch {tmp / 'ran'}"])
    check("a conflicting pair exits 8", p.returncode, 8)
    check("the conflict names the PR", "conflict: #22" in p.stdout + p.stderr, True)
    check("no check runs after a conflict", (tmp / "ran").exists(), False)
    check("the clone is deleted after a conflict", list((tmp / "work").iterdir()), [])

    bare, _ = remote(tmp, "nixos-config", {"scripts/lint_ratchet.py": "import sys\nprint('glue', sys.argv[1:])\n"},
                     {31: {"g": "1\n"}})
    p = prove(tmp, "nixos-config", bare, [31], ["true"])
    check("nixos-config runs the glue ratchet", ("glue ['glue']" in p.stdout, "ratchet rc=0" in p.stdout, p.returncode),
          (True, True, 0))
    check("nixos-config runs push-eval and prints its rc",
          ("[devenv tasks run nixos:push-eval] rc=0" in p.stdout,
           (tmp / "devenv-runs").read_text() if (tmp / "devenv-runs").exists() else None),
          (True, "tasks run nixos:push-eval\n"))
    p = prove(tmp, "nixos-config", bare, [31], [])
    check("nixos-config needs no --check: push-eval is its default", p.returncode, 0)

    bare, _ = remote(tmp, "herman", {"h": "x\n"}, {41: {"i": "1\n"}})
    p = prove(tmp, "herman", bare, [41], [f"echo $CARGO_TARGET_DIR $CARGO_PROFILE_DEV_DEBUG > {tmp / 'env'}"])
    target = (tmp / "env").read_text().split() if (tmp / "env").exists() else []
    check("herman builds in a persistent per-host target dir", (p.returncode, target),
          (0, [str(tmp / "home" / ".cache" / "prove-pr" / "herman-target"), "0"]))

    p = prove(tmp, "../x", bare, [41], ["true"])
    check("a repo name with a path is refused", p.returncode, 2)

    lock, ran = tmp / "heavy.lock", tmp / "ran-under-own-lock"
    argv, env = argv_env(tmp, "herman", bare, [41], [f"touch {ran}"])
    start = time.monotonic()
    outer = subprocess.Popen(["flock", "-o", str(lock), *argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, env=env, start_new_session=True)
    _, err = wait_group(outer, 10)
    check("under its caller's flock it exits 2 at once", (outer.returncode, time.monotonic() - start < 5), (2, True))
    check("the refusal names the lock and the ancestor pid", (str(lock) in err, f"pid {outer.pid}" in err),
          (True, True))
    check("nothing runs or is cloned under its caller's lock", (ran.exists(), list((tmp / "work").iterdir())),
          (False, []))

    held, release = tmp / "held", tmp / "release"
    holder = subprocess.Popen(["flock", str(lock), "sh", "-c",
                               f"touch {held}; while [ ! -e {release} ]; do sleep 0.1; done"], text=True,
                              start_new_session=True)
    deadline = time.monotonic() + 10
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    ran = tmp / "ran-after-release"
    argv, env = argv_env(tmp, "herman", bare, [41], [f"touch {ran}"])
    waiting = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                               start_new_session=True)
    time.sleep(2)
    check("a lock held by an unrelated process is a normal wait", (waiting.poll(), ran.exists()), (None, False))
    release.touch()
    wait_group(holder, 10)
    wait_group(waiting, 60)
    check("the run proceeds once the unrelated holder releases", (waiting.returncode, ran.exists()), (0, True))

sys.exit(1 if FAILED else 0)
