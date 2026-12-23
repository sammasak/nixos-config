"""worker-start (pkgs/worker-start) against file:// fixture remotes, and the launch lines of docs/nspawn-workers.md.

Usage: test-worker-start.py WORKER_START_EXE DOCS_MD
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

EXE, DOC = sys.argv[1], pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
failed: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + ("" if ok else f" ({detail})"))
    if not ok:
        failed.append(name)


def git(*args: str, cwd: pathlib.Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, check=True, capture_output=True,
                          text=True).stdout.strip()


def remote(remotes: pathlib.Path, owner: str, repo: str, branches: tuple[str, ...] = ()) -> pathlib.Path:
    bare = remotes / owner / repo
    git("init", "-q", "--bare", "-b", "main", str(bare))
    with tempfile.TemporaryDirectory() as d:
        git("clone", "-q", str(bare), d)
        git("commit", "-q", "--allow-empty", "-m", "main", cwd=pathlib.Path(d))
        git("push", "-q", "origin", "main", cwd=pathlib.Path(d))
        for b in branches:
            git("switch", "-q", "-c", b, cwd=pathlib.Path(d))
            git("commit", "-q", "--allow-empty", "-m", b, cwd=pathlib.Path(d))
            git("push", "-q", "origin", b, cwd=pathlib.Path(d))
    return bare


def start(home: pathlib.Path, base: str, *args: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {"PATH": path or os.environ["PATH"], "HOME": str(home), "WORKER_START_BASE_URL": base, **GIT_ENV}
    return subprocess.run([EXE, *args], env=env, capture_output=True, text=True, check=False, timeout=120)


def trusted(home: pathlib.Path) -> dict[str, object]:
    state = home / ".claude.json"
    return json.loads(state.read_text()) if state.exists() else {}


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        home, remotes = pathlib.Path(d, "home"), pathlib.Path(d, "remotes")
        home.mkdir()
        base = f"file://{remotes}"
        bare = remote(remotes, "o", "r", ("pool/r-7",))
        remote(remotes, "o2", "r")
        (home / ".claude.json").write_text(json.dumps({"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True}}}))
        before = (home / ".claude.json").read_text()

        for args, why in ((["o/r"], "one argument"), (["o/r", "3", "x"], "three arguments"), (["o", "3"], "no slash"),
                          (["o/r/x", "3"], "two slashes"), (["o/", "3"], "an empty repo"), (["/r", "3"], "an empty owner"),
                          (["o/.", "3"], "repo ."), (["o/..", "3"], "repo .."), (["o/.r", "3"], "a leading dot"),
                          (["o/-r", "3"], "a leading dash"), (["o/r", "0"], "issue 0"), (["o/r", "07"], "a leading zero"),
                          (["o/r", "12345678901"], "eleven digits"), (["o/r", "-3"], "a negative issue"),
                          (["o/r", "3 "], "a trailing space"), (["o/r\n", "3"], "a trailing newline"),
                          (["o/r;x", "3"], "a semicolon"), (["o/" + "r" * 101, "3"], "a 101-character repo"),
                          (["o/r..s", "3"], "a branch name git refuses")):
            r = start(home, base, *args)
            check(f"refuses {why}: non-zero, nothing on stdout, no ~/work, trust unchanged",
                  r.returncode != 0 and r.stdout == "" and not (home / "work").exists()
                  and (home / ".claude.json").read_text() == before, (r.returncode, r.stdout, r.stderr[-200:]))

        root = home / "work/r-3/repo"
        r = start(home, base, "o/r", "3")
        check("clones a missing checkout, exit 0", r.returncode == 0 and (root / ".git").is_dir(), r.stderr[-300:])
        check("stdout is exactly the absolute repo root and a newline", r.stdout == f"{root}\n", repr(r.stdout))
        check("a new branch pool/r-3 starts at origin/main",
              git("rev-parse", "--abbrev-ref", "HEAD", cwd=root) == "pool/r-3"
              and git("rev-parse", "HEAD", cwd=root) == git("rev-parse", "main", cwd=bare))
        upstream = subprocess.run(["git", "rev-parse", "--abbrev-ref", "@{upstream}"], cwd=root, capture_output=True,
                                  text=True, env={**os.environ, **GIT_ENV}, check=False)
        check("a new branch has no upstream (a plain push never targets main)", upstream.returncode != 0, upstream.stdout)
        want = {"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True}, str(root): {"hasTrustDialogAccepted": True}}}
        check("trusts exactly that root and keeps the rest of ~/.claude.json", trusted(home) == want, trusted(home))
        check("leaves no temp file in HOME", sorted(p.name for p in home.iterdir()) == [".claude.json", "work"],
              sorted(p.name for p in home.iterdir()))
        first = (home / ".claude.json").read_text()

        git("commit", "-q", "--allow-empty", "-m", "local work", cwd=root)
        local = git("rev-parse", "HEAD", cwd=root)
        with tempfile.TemporaryDirectory() as w:
            git("clone", "-q", str(bare), w)
            git("commit", "-q", "--allow-empty", "-m", "newer main", cwd=pathlib.Path(w))
            git("push", "-q", "origin", "main", cwd=pathlib.Path(w))
        git("switch", "-q", "--detach", cwd=root)
        r = start(home, base, "o/r", "3")
        check("reuses an existing checkout: exit 0, the path, back on pool/r-3 with its local commit",
              r.returncode == 0 and r.stdout == f"{root}\n" and git("rev-parse", "--abbrev-ref", "HEAD", cwd=root) == "pool/r-3"
              and git("rev-parse", "HEAD", cwd=root) == local, (r.returncode, r.stdout, r.stderr[-200:]))
        check("fetches origin on a reused checkout",
              git("rev-parse", "origin/main", cwd=root) == git("rev-parse", "main", cwd=bare))
        check("a second run leaves ~/.claude.json byte for byte the same", (home / ".claude.json").read_text() == first)

        r = start(home, base, "o2/r", "3")
        check("refuses a checkout whose origin is another repository, nothing on stdout, trust unchanged",
              r.returncode != 0 and r.stdout == "" and (home / ".claude.json").read_text() == first, (r.returncode, r.stdout))

        tracked = home / "work/r-7/repo"
        r = start(home, base, "o/r", "7")
        check("tracks origin's existing pool/r-7 at its head, stdout exactly the path",
              r.returncode == 0 and r.stdout == f"{tracked}\n"
              and git("rev-parse", "HEAD", cwd=tracked) == git("rev-parse", "pool/r-7", cwd=bare)
              and git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=tracked) == "origin/pool/r-7",
              (r.returncode, r.stdout, r.stderr[-200:]))
        check("trusts the second root as well, nothing else",
              set(trusted(home)["projects"]) == {"/x", str(root), str(tracked)}, trusted(home))

        state = (home / ".claude.json").read_text()
        (home / "work/r-8").mkdir()
        (home / "work/r-8/repo").symlink_to(root)
        (home / "work/r-9/repo").mkdir(parents=True)
        (home / "work/r-10/repo/sub").mkdir(parents=True)
        git("init", "-q", str(home / "work/r-10"))
        for n, why in (("8", "a repo that is a symlink"), ("9", "a repo that is no git checkout"),
                       ("10", "a repo inside another checkout"), ("11", "a remote that does not exist")):
            r = start(home, base, "o/r" if n != "11" else "o/missing", n)
            check(f"refuses {why}: non-zero, nothing on stdout, trust unchanged",
                  r.returncode != 0 and r.stdout == "" and (home / ".claude.json").read_text() == state,
                  (r.returncode, r.stdout, r.stderr[-200:]))
        (home / ".claude.json").write_text("[]")
        r = start(home, base, "o/r", "3")
        check("refuses a ~/.claude.json that is not Claude Code's state object and leaves it alone",
              r.returncode == 1 and r.stdout == "" and (home / ".claude.json").read_text() == "[]", r.stderr[-200:])
        (home / ".claude.json").write_text(state)

        bin_dir = pathlib.Path(d, "bin")
        bin_dir.mkdir()
        log = pathlib.Path(d, "launched")
        (bin_dir / "worker-start").symlink_to(EXE)
        (bin_dir / "machinectl").write_text(f"#!/bin/sh\necho \"$2\" > {log}.machine\nshift 4\nexec fish --no-config \"$@\"\n")
        for name in ("claude", "pi"):
            (bin_dir / name).write_text(f"#!/bin/sh\nprintf '%s\\n' \"$PWD\" \"$@\" > {log}\n")
        for name in ("machinectl", "claude", "pi"):
            (bin_dir / name).chmod(0o755)
        lines = re.findall(r"`(bash -c 'exec -a (claude|pi) machinectl shell lukas@((?:dev|pi)<n>) [^`]*worker-start[^`]*)`", DOC)
        check("the doc has one worker-start launch line for the dev slots and one for the pi slots",
              sorted((h, s) for _, h, s in lines) == [("claude", "dev<n>"), ("pi", "pi<n>")], lines)
        prompt = "Work on o/r#3. Say \"Progress (head <sha>):\", it's $HOME"
        for line, harness, slot in lines:
            for args, ok in (("o/r 3", True), ("o/r 0", False)):
                log.unlink(missing_ok=True)
                cmd = line.replace(slot, slot.replace("<n>", "1")).replace("OWNER/REPO N", args).replace(
                    " machinectl ", f" {bin_dir}/machinectl ", 1)
                cmd = cmd.replace("'<work prompt>'", "'" + prompt.replace("'", "\\'") + "'")
                env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "WORKER_START_BASE_URL": base, **GIT_ENV}
                r = subprocess.run(["fish", "--no-config", "-c", cmd], cwd=d, env=env, capture_output=True, text=True,
                                   timeout=120, check=False)
                got = log.read_text().splitlines() if log.exists() else None
                flags = {"claude": ["--dangerously-skip-permissions"], "pi": ["--model", "homelab/local"]}[harness]
                want = [str(root), *flags, prompt] if ok else None
                check(f"the documented {slot} launch with {args} "
                      + ("runs " + harness + " in the repo root with the prompt as one argument" if ok else "never launches"),
                      got == want, (got, r.returncode, r.stdout, r.stderr))

        recipe = re.search(r"```fish\n(set -l root \(worker-start .*?)```", DOC, re.S)
        check("the doc keeps a fish resume recipe through worker-start", recipe is not None)
        for args, ok in ((("o/r", "3"), True), (("o/r", "0"), False)):
            log.unlink(missing_ok=True)
            env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "WORKER_START_BASE_URL": base,
                   "REPO": args[0], "N": args[1], "SID": "sid-1", **GIT_ENV}
            r = subprocess.run(["fish", "--no-config", "-c", recipe.group(1) if recipe else "false"], cwd=d, env=env,
                               capture_output=True, text=True, timeout=120, check=False)
            got = log.read_text().splitlines() if log.exists() else None
            check(f"the resume recipe for {'/'.join(args)} " + ("resumes in the repo root" if ok else "never launches"),
                  got == ([str(root), "--resume", "sid-1"] if ok else None), (got, r.stderr[-300:]))

        remote(remotes, "O.-_9", "R" * 100)
        long_root = home / f"work/{'R' * 100}-1234567890/repo"
        r = start(home, base, "O.-_9/" + "R" * 100, "1234567890")
        check("accepts a 100-character repo, an owner with . - _ and a 10-digit issue, as #1761's POOL_HEAD does",
              r.returncode == 0 and r.stdout == f"{long_root}\n"
              and git("rev-parse", "--abbrev-ref", "HEAD", cwd=long_root) == f"pool/{'R' * 100}-1234567890",
              (r.returncode, r.stdout, r.stderr[-200:]))

    print(f"{len(failed)} failed" if failed else "worker-start: all checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
