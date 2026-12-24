from __future__ import annotations

import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading

EXE, DOC = sys.argv[1], pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")
GUEST_GITCONFIG = pathlib.Path(sys.argv[3]).read_text(encoding="utf-8")
WORK, REVIEW = (pathlib.Path(sys.argv[4], f).read_text(encoding="utf-8").rstrip("\n") for f in ("work.md", "review.md"))
FISH = shutil.which("fish") or sys.exit("test-worker-start: no fish on PATH")
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
failed: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + ("" if ok else f" ({detail})"))
    if not ok:
        failed.append(name)


def git(*args: str, cwd: pathlib.Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, check=True, capture_output=True,
                          text=True).stdout.strip()


def push(bare: pathlib.Path, branch: str, message: str) -> str:
    with tempfile.TemporaryDirectory() as w:
        git("clone", "-q", "-b", branch, str(bare), w)
        git("commit", "-q", "--allow-empty", "-m", message, cwd=pathlib.Path(w))
        git("push", "-q", "origin", branch, cwd=pathlib.Path(w))
    return git("rev-parse", branch, cwd=bare)


def remote(remotes: pathlib.Path, owner: str, repo: str, branches: tuple[str, ...] = (), head: str = "main") -> pathlib.Path:
    bare = remotes / owner / repo
    git("init", "-q", "--bare", "-b", head, str(bare))
    with tempfile.TemporaryDirectory() as d:
        git("clone", "-q", str(bare), d)
        pathlib.Path(d, "f").write_text("main\n")
        git("symbolic-ref", "HEAD", f"refs/heads/{head}", cwd=pathlib.Path(d))
        git("add", "f", cwd=pathlib.Path(d))
        git("commit", "-q", "-m", head, cwd=pathlib.Path(d))
        git("push", "-q", "origin", head, cwd=pathlib.Path(d))
        for b in branches:
            git("switch", "-q", "-c", b, cwd=pathlib.Path(d))
            git("commit", "-q", "--allow-empty", "-m", b, cwd=pathlib.Path(d))
            git("push", "-q", "origin", b, cwd=pathlib.Path(d))
    return bare


def alone(home: pathlib.Path, args: tuple[str, ...]) -> None:
    args = args[1:] if args[:1] == ("--review",) else args
    if len(args) < 2:
        return
    task, work, shelf = f"{args[0].partition('/')[2]}-{args[1]}", home / "work", home.parent / "shelf"
    shelf.mkdir(exist_ok=True)
    for entry in sorted(work.iterdir()) if work.is_dir() else []:
        if entry.name != task:
            entry.rename(shelf / entry.name)
    if "/" not in task and ((shelf / task).exists() or (shelf / task).is_symlink()):
        (shelf / task).rename(work / task)


def start(home: pathlib.Path, *args: str, reset: bool = True, **extra: str) -> subprocess.CompletedProcess[str]:
    if reset:
        alone(home, args)
    env = {"PATH": str(home.parent / "nogit"), "HOME": str(home), **GIT_ENV, **extra}
    return subprocess.run([EXE, *args], env=env, capture_output=True, text=True, check=False, timeout=120)


def prompt(owner: str, repo: str, n: str, text: str = WORK) -> str:
    return text.replace("<owner>", owner).replace("<repo>", repo).replace("<N>", n)


def trusted(home: pathlib.Path) -> dict[str, object]:
    state = home / ".claude.json"
    return json.loads(state.read_text()) if state.exists() else {}


def refused(name: str, r: subprocess.CompletedProcess[str], home: pathlib.Path, before: str, ok: bool = True) -> None:
    check(f"refuses {name}: non-zero, nothing on stdout, ~/.claude.json byte for byte the same",
          ok and r.returncode != 0 and r.stdout == "" and "Traceback" not in r.stderr
          and (home / ".claude.json").read_text() == before,
          (r.returncode, r.stdout, r.stderr[-200:]))


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        home, remotes = pathlib.Path(d, "home"), pathlib.Path(d, "remotes")
        home.mkdir()
        pathlib.Path(d, "nogit").mkdir()
        config, rewrites = re.subn(r'\[url "http://[0-9.]+:[0-9]+/"\]', f'[url "file://{remotes}/"]', GUEST_GITCONFIG)
        check("the guest's gitconfig rewrites https://github.com/ to its egress proxy",
              rewrites == 1 and re.search(r'insteadOf = "?https://github\.com/"?\n', GUEST_GITCONFIG) is not None,
              GUEST_GITCONFIG)
        pathlib.Path(d, "gitconfig").write_text(config)
        GIT_ENV["GIT_CONFIG_GLOBAL"] = str(pathlib.Path(d, "gitconfig"))
        bare = remote(remotes, "o", "r", ("pool/r-7",))
        remote(remotes, "o2", "r")
        trunk = remote(remotes, "o", "t", head="trunk")
        (home / ".claude.json").write_text(json.dumps({"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True}}}))
        before = (home / ".claude.json").read_text()

        for args, why in ((["o/r"], "one argument"), (["o/r", "3", "x"], "three arguments"), (["o", "3"], "no slash"),
                          (["o/r/x", "3"], "two slashes"), (["o/", "3"], "an empty repo"), (["/r", "3"], "an empty owner"),
                          (["o/.", "3"], "repo ."), (["o/..", "3"], "repo .."), (["o/.r", "3"], "a leading dot"),
                          (["o/-r", "3"], "a leading dash"), (["../r", "3"], "owner .."), ([".o/r", "3"], "an owner's leading dot"),
                          (["o;x/r", "3"], "a semicolon in the owner"), (["o/r", "0"], "issue 0"), (["o/r", "07"], "a leading zero"),
                          (["o/r", "12345678901"], "eleven digits"), (["o/r", "-3"], "a negative issue"),
                          (["o/r", "3 "], "a trailing space"), (["o/r\n", "3"], "a trailing newline"),
                          (["o/r;x", "3"], "a semicolon"), (["o/" + "r" * 101, "3"], "a 101-character repo"),
                          (["o/r..s", "3"], "a branch name git refuses")):
            r = start(home, *args)
            refused(why + ", no ~/work", r, home, before, not (home / "work").exists())

        root = home / "work/r-3/repo"
        r = start(home, "o/r", "3")
        check("clones a missing checkout through the guest's rewrite with no git on PATH, exit 0",
              r.returncode == 0 and (root / ".git").is_dir(), r.stderr[-300:])
        check("stdout is exactly the absolute repo root and a newline", r.stdout == f"{root}\n", repr(r.stdout))
        check("origin stays https://github.com/o/r while git resolves it through the rewrite",
              git("config", "--get", "remote.origin.url", cwd=root) == "https://github.com/o/r"
              and git("remote", "get-url", "origin", cwd=root) == f"file://{remotes}/o/r")
        check("a new branch pool/r-3 starts at origin's HEAD",
              git("rev-parse", "--abbrev-ref", "HEAD", cwd=root) == "pool/r-3"
              and git("rev-parse", "HEAD", cwd=root) == git("rev-parse", "main", cwd=bare))
        upstream = subprocess.run(["git", "rev-parse", "--abbrev-ref", "@{upstream}"], cwd=root, capture_output=True,
                                  text=True, env={**os.environ, **GIT_ENV}, check=False)
        check("a new branch has no upstream (a plain push never targets main)", upstream.returncode != 0, upstream.stdout)
        want = {"theme": "dark", "projects": {"/x": {"hasTrustDialogAccepted": True}, str(root): {"hasTrustDialogAccepted": True}}}
        check("trusts exactly that root and keeps the rest of ~/.claude.json", trusted(home) == want, trusted(home))
        check("leaves no temp file in HOME", sorted(p.name for p in home.iterdir()) == [".claude.json", "work"],
              sorted(p.name for p in home.iterdir()))

        t4 = home / "work/t-4/repo"
        r = start(home, "o/t", "4")
        check("a new branch starts at origin's default branch when it is not main",
              r.returncode == 0 and git("rev-parse", "HEAD", cwd=t4) == git("rev-parse", "trunk", cwd=trunk),
              (r.returncode, r.stderr[-200:]))
        git("switch", "-q", "--detach", cwd=t4)
        git("branch", "-q", "-D", "pool/t-4", cwd=t4)
        git("branch", "trunk2", "trunk", cwd=trunk)
        git("symbolic-ref", "HEAD", "refs/heads/trunk2", cwd=trunk)
        newer_trunk = push(trunk, "trunk2", "newer trunk2")
        r = start(home, "o/t", "4")
        check("a reused checkout starts a new branch at origin's default branch after origin changed it",
              r.returncode == 0 and git("rev-parse", "HEAD", cwd=t4) == newer_trunk, (r.returncode, r.stderr[-200:]))

        alone(home, ("o/r", "3"))
        git("commit", "-q", "--allow-empty", "-m", "local work", cwd=root)
        local = git("rev-parse", "HEAD", cwd=root)
        newer_main = push(bare, "main", "newer main")
        git("switch", "-q", "--detach", cwd=root)
        (root / "f").write_text("uncommitted\n")
        (root / "u").write_text("untracked\n")
        seeded = trusted(home)
        seeded["projects"][str(root)]["allowedTools"] = ["Bash"]
        (home / ".claude.json").write_text(json.dumps(seeded))
        r = start(home, "o/r", "3")
        check("reuses an existing checkout: exit 0, the path, back on pool/r-3 with its local commit",
              r.returncode == 0 and r.stdout == f"{root}\n" and git("rev-parse", "--abbrev-ref", "HEAD", cwd=root) == "pool/r-3"
              and git("rev-parse", "HEAD", cwd=root) == local, (r.returncode, r.stdout, r.stderr[-200:]))
        check("keeps an uncommitted change and an untracked file",
              (root / "f").read_text() == "uncommitted\n" and (root / "u").read_text() == "untracked\n")
        check("fetches origin on a reused checkout", git("rev-parse", "origin/main", cwd=root) == newer_main)
        check("keeps the other keys of the root's project entry", trusted(home)["projects"][str(root)]
              == {"allowedTools": ["Bash"], "hasTrustDialogAccepted": True}, trusted(home))
        second = (home / ".claude.json").read_text()
        r = start(home, "o/r", "3")
        check("a third run leaves ~/.claude.json byte for byte the same",
              r.returncode == 0 and (home / ".claude.json").read_text() == second)

        refused("a checkout whose origin is another repository", start(home, "o2/r", "3"), home, second)
        bare.rename(bare.with_name("r.gone"))
        refused("a reused checkout whose fetch fails", start(home, "o/r", "3"), home, second)
        bare.with_name("r.gone").rename(bare)

        tracked = home / "work/r-7/repo"
        r = start(home, "o/r", "7")
        check("tracks origin's existing pool/r-7 at its head, stdout exactly the path",
              r.returncode == 0 and r.stdout == f"{tracked}\n"
              and git("rev-parse", "HEAD", cwd=tracked) == git("rev-parse", "pool/r-7", cwd=bare)
              and git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=tracked) == "origin/pool/r-7",
              (r.returncode, r.stdout, r.stderr[-200:]))
        check("trusts the second root as well, nothing else",
              set(trusted(home)["projects"]) == {"/x", str(root), str(t4), str(tracked)}, trusted(home))
        ahead = push(bare, "pool/r-7", "pushed elsewhere")
        r = start(home, "o/r", "7")
        check("fast-forwards a reused branch to its upstream",
              r.returncode == 0 and r.stdout == f"{tracked}\n" and git("rev-parse", "HEAD", cwd=tracked) == ahead,
              (r.returncode, r.stderr[-200:]))
        git("commit", "-q", "--allow-empty", "-m", "local on r-7", cwd=tracked)
        diverged = git("rev-parse", "HEAD", cwd=tracked)
        push(bare, "pool/r-7", "pushed elsewhere again")
        state = (home / ".claude.json").read_text()
        r = start(home, "o/r", "7")
        refused("a branch that diverged from its upstream", r, home, state, git("rev-parse", "HEAD", cwd=tracked) == diverged)

        unset = home / "work/r-14/repo"
        start(home, "o/r", "14")
        git("commit", "-q", "--allow-empty", "-m", "slot work", cwd=unset)
        git("push", "-q", "origin", "pool/r-14", cwd=unset)
        moved = push(bare, "pool/r-14", "pushed by another slot")
        r = start(home, "o/r", "14")
        check("fast-forwards a branch pushed without an upstream to origin's head after origin moved",
              r.returncode == 0 and r.stdout == f"{unset}\n" and git("rev-parse", "HEAD", cwd=unset) == moved,
              (r.returncode, r.stderr[-200:]))
        dirty = home / "work/r-13/repo"
        start(home, "o/r", "13")
        git("push", "-q", "origin", "pool/r-13", cwd=dirty)
        git("switch", "-q", "--detach", cwd=dirty)
        git("branch", "-q", "-D", "pool/r-13", cwd=dirty)
        (dirty / "f").write_text("uncommitted\n")
        r = start(home, "o/r", "13")
        check("tracks origin's branch on a dirty reused checkout and keeps the change",
              r.returncode == 0 and git("rev-parse", "--abbrev-ref", "@{upstream}", cwd=dirty) == "origin/pool/r-13"
              and (dirty / "f").read_text() == "uncommitted\n", (r.returncode, r.stderr[-200:]))
        headless = remote(remotes, "o", "h")
        hroot = home / "work/h-5/repo"
        start(home, "o/h", "5")
        git("switch", "-q", "--detach", cwd=hroot)
        git("branch", "-q", "-D", "pool/h-5", cwd=hroot)
        git("symbolic-ref", "HEAD", "refs/heads/gone", cwd=headless)
        state = (home / ".claude.json").read_text()
        r = start(home, "o/h", "5")
        refused("a new branch when origin's default branch cannot be resolved", r, home, state,
                git("rev-parse", "--abbrev-ref", "HEAD", cwd=hroot) == "HEAD")

        (home / "work/r-12").mkdir()
        (home / "work/r-12/repo").symlink_to(pathlib.Path(d, "nowhere"))
        r = start(home, "o/r", "12")
        refused("a repo that is a dangling symlink without trying to clone into it", r, home, state,
                "clone" not in r.stderr and not pathlib.Path(d, "nowhere").exists())
        (home / "work/r-8").mkdir()
        (home / "work/r-8/repo").symlink_to(home.parent / "shelf/r-3/repo")
        (home / "work/r-9/repo").mkdir(parents=True)
        (home / "work/r-10/repo/sub").mkdir(parents=True)
        git("init", "-q", str(home / "work/r-10"))
        for n, why in (("8", "a repo that is a symlink"), ("9", "a repo that is no git checkout"),
                       ("10", "a repo inside another checkout"), ("11", "a remote that does not exist")):
            refused(why, start(home, "o/r" if n != "11" else "o/missing", n), home, state)
        check("a failed clone removes the task dir it made, so the slot's work dir has 0 entries (#1960)",
              sorted(p.name for p in (home / "work").iterdir()) == [], sorted(p.name for p in (home / "work").iterdir()))
        bad_entry = json.loads(state)
        bad_entry["projects"][str(root)] = "yes"
        for text, why in (("[]", "a ~/.claude.json that is not Claude Code's state object"),
                          (state[: len(state) // 2], "a truncated ~/.claude.json"),
                          (json.dumps(bad_entry), "a project entry for the root that is not an object")):
            (home / ".claude.json").write_text(text)
            refused(why, start(home, "o/r", "3"), home, text)
        real = pathlib.Path(d, "real.json")
        real.write_text(state)
        (home / ".claude.json").unlink()
        (home / ".claude.json").symlink_to(real)
        r = start(home, "o/r", "3")
        refused("a ~/.claude.json that is a symlink, neither writing through nor replacing it", r, home, state,
                (home / ".claude.json").is_symlink() and real.read_text() == state)
        (home / ".claude.json").unlink()
        (home / ".claude.json").write_text(state)

        bin_dir = pathlib.Path(d, "bin")
        bin_dir.mkdir()
        log = pathlib.Path(d, "launched")
        (bin_dir / "worker-start").symlink_to(EXE)
        (bin_dir / "machinectl").write_text(
            f"#!{sys.executable} -I\nimport json, os, sys\n"
            f"open({str(log) + '.machine'!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
            f"os.execv({FISH!r}, [{FISH!r}, '--no-config', *sys.argv[5:]])\n")
        for name in ("claude", "pi"):
            (bin_dir / name).write_text(f"#!/bin/sh\nprintf '%s\\n' \"$PWD\" \"$@\" > {log}\n")
        for name in ("machinectl", "claude", "pi"):
            (bin_dir / name).chmod(0o755)

        def run(*args: str, reset: bool = True) -> subprocess.CompletedProcess[str]:
            if reset:
                alone(home, args)
            env = {"PATH": f"{bin_dir}:{pathlib.Path(d, 'nogit')}", "HOME": str(home), **GIT_ENV}
            log.unlink(missing_ok=True)
            return subprocess.run([EXE, *args], cwd=d, env=env, capture_output=True, text=True, check=False, timeout=120)

        def launched() -> list[str] | None:
            return log.read_text().splitlines() if log.exists() else None

        check("the work prompt has the <owner>, <repo> and <N> placeholders worker-start fills",
              all(f"<{k}>" in WORK for k in ("owner", "repo", "N")), WORK[:200])
        fresh = home / "work/r-15/repo"
        r = run("o/r", "15", "--", "claude", "--dangerously-skip-permissions")
        check("with -- CMD, runs CMD from PATH in the repo root with its arguments and, last, the skills' work.md with"
              " <owner>, <repo> and <N> filled, nothing on stdout",
              r.returncode == 0 and r.stdout == "" and launched() == [str(fresh), "--dangerously-skip-permissions",
                                                                       prompt("o", "r", "15")],
              (r.returncode, r.stdout, launched(), r.stderr[-300:]))
        r = run("--review", "o/r", "15", "--", "claude", "--dangerously-skip-permissions")
        check("with --review and -- CMD, runs CMD in the same repo root with the skills' review.md filled, not work.md",
              r.returncode == 0 and r.stdout == "" and REVIEW != WORK
              and launched() == [str(fresh), "--dangerously-skip-permissions", prompt("o", "r", "15", REVIEW)],
              (r.returncode, r.stdout, launched(), r.stderr[-300:]))
        check("with -- CMD on a fresh issue, checks out pool/r-15 and trusts that root before CMD starts",
              git("rev-parse", "--abbrev-ref", "HEAD", cwd=fresh) == "pool/r-15"
              and trusted(home)["projects"].get(str(fresh)) == {"hasTrustDialogAccepted": True}, trusted(home))
        state = (home / ".claude.json").read_text()
        for args, why in ((["o/r", "0", "--", "claude"], "issue 0 with -- CMD"),
                          (["o;x/r", "3", "--", "claude"], "a bad owner with -- CMD"),
                          (["o2/r", "3", "--", "claude"], "a refused checkout with -- CMD"),
                          (["o/r", "3", "--"], "-- without CMD"), (["--review", "o/r", "3"], "--review without CMD"),
                          (["o/r", "3", "--review", "--", "claude"], "--review after the task"), (["o/r", "3", "-x", "claude"], "a third argument not --")):
            r = run(*args)
            refused(why + " and runs no CMD", r, home, state, launched() is None)

        lines = re.findall(r"`(bash -c 'exec -a (claude|pi) machinectl shell lukas@((?:dev|pi)<n>) [^`]*worker-start[^`]*)`", DOC)
        check("the doc has one worker-start launch line for the dev slots and one for the pi slots",
              sorted((h, s) for _, h, s in lines) == [("claude", "dev<n>"), ("pi", "pi<n>")], lines)
        check("no documented launch line takes a typed work prompt", all("<work prompt>" not in line for line, _, _ in lines),
              lines)
        alone(home, ("o/r", "3"))
        for line, harness, slot in lines:
            flags = {"claude": ["--dangerously-skip-permissions"], "pi": ["--model", "homelab/local"]}[harness]
            script = f"exec worker-start $argv[1] $argv[2] -- {harness} {' '.join(flags)}"
            for args, ok in (("o/r 3", True), ("o/r 0", False)):
                log.unlink(missing_ok=True)
                pathlib.Path(f"{log}.machine").unlink(missing_ok=True)
                cmd = line.replace(slot, slot.replace("<n>", "1")).replace("OWNER/REPO N", args).replace(
                    " machinectl ", f" {bin_dir}/machinectl ", 1)
                env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), **GIT_ENV}
                r = subprocess.run([FISH, "--no-config", "-c", cmd], cwd=d, env=env, capture_output=True, text=True,
                                   timeout=120, check=False)
                machine = pathlib.Path(f"{log}.machine")
                argv = json.loads(machine.read_text()) if machine.exists() else None
                check(f"the documented {slot} launch with {args} runs machinectl shell lukas@{slot[:-3]}1 with the guest's"
                      " login fish, the script and the task as arguments",
                      argv == ["shell", f"lukas@{slot[:-3]}1", "/run/current-system/sw/bin/fish", "-l", "-c", script,
                               *args.split()], (argv, r.returncode, r.stderr[-300:]))
                want = [str(root), *flags, prompt("o", "r", "3")] if ok else None
                check(f"the documented {slot} launch with {args} "
                      + ("runs " + harness + " in the repo root with the prompt as its last argument" if ok
                         else "never launches"),
                      launched() == want, (launched(), r.returncode, r.stdout, r.stderr))

        recipe = re.search(r"```fish\n(set -l root \(worker-start .*?)```", DOC, re.S)
        check("the doc keeps a fish resume recipe through worker-start", recipe is not None)
        for args, ok in ((("o/r", "3"), True), (("o/r", "0"), False)):
            log.unlink(missing_ok=True)
            env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home),
                   "REPO": args[0], "N": args[1], "SID": "sid-1", **GIT_ENV}
            text = recipe.group(1).replace("(worker-start ", f"({bin_dir}/worker-start ") if recipe else "false"
            r = subprocess.run([FISH, "--no-config", "-c", text.replace("and claude ", f"and {bin_dir}/claude ")],
                               cwd=d, env=env, capture_output=True, text=True, timeout=120, check=False)
            got = log.read_text().splitlines() if log.exists() else None
            check(f"the resume recipe for {'/'.join(args)} " + ("resumes in the repo root" if ok else "never launches"),
                  got == ([str(root), "--resume", "sid-1"] if ok else None), (got, r.stderr[-300:]))

        state = (home / ".claude.json").read_text()
        for why, go in (("", lambda: start(home, "o/r", "16", reset=False)),
                        (" and runs no CMD", lambda: run("o/r", "16", "--", "claude", reset=False))):
            r = go()
            refused(f"a slot whose work dir holds another task, naming it{why}", r, home, state,
                    "r-3" in r.stderr and not (home / "work/r-16").exists() and launched() is None)
        r = start(home, "o/r", "3", reset=False)
        check("starts the same task again in its own dir beside nothing else", r.returncode == 0 and r.stdout == f"{root}\n",
              (r.returncode, r.stderr[-200:]))

        remote(remotes, "O.-_9", "R" * 100)
        long_root = home / f"work/{'R' * 100}-1234567890/repo"
        r = start(home, "O.-_9/" + "R" * 100, "1234567890")
        check("accepts a 100-character repo, an owner with . - _ and a 10-digit issue, as #1761's POOL_HEAD does",
              r.returncode == 0 and r.stdout == f"{long_root}\n"
              and git("rev-parse", "--abbrev-ref", "HEAD", cwd=long_root) == f"pool/{'R' * 100}-1234567890",
              (r.returncode, r.stdout, r.stderr[-200:]))

        git("update-server-info", cwd=remote(remotes, "o", "flaky"))
        refs: dict[str, int] = {}

        class Proxy(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a: object, **k: object) -> None:
                super().__init__(*a, directory=str(remotes), **k)  # type: ignore[arg-type]

            def do_GET(self) -> None:
                name = self.path.split("/")[2]
                if "/info/refs" in self.path:
                    refs[name] = refs.get(name, 0) + 1
                    if name == "down" or refs[name] == 1:
                        return self.send_error(502)
                return super().do_GET()

            def log_message(self, *a: object) -> None:
                pass

        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        via = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.http://127.0.0.1:{proxy.server_address[1]}/o/.insteadOf",
               "GIT_CONFIG_VALUE_0": "https://github.com/o/"}
        r = start(home, "o/flaky", "5", **via)
        check("retries a clone the proxy answered with a 502 once, then clones, exit 0 (#1960)",
              r.returncode == 0 and r.stdout == f"{home}/work/flaky-5/repo\n" and refs.get("flaky", 0) >= 2
              and pathlib.Path(home, "work/flaky-5/repo/.git").is_dir(), (r.returncode, refs, r.stderr[-300:]))
        state = (home / ".claude.json").read_text()
        r = start(home, "o/down", "6", **via)
        refused("a clone the proxy answers with a 502 twice, after two tries, leaving 0 entries in the work dir (#1960)",
                r, home, state, refs.get("down") == 2 and sorted((home / "work").iterdir()) == [])
        proxy.shutdown()

    print(f"{len(failed)} failed" if failed else "worker-start: all checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
