#!/usr/bin/env python3
"""scripts/drv_parity.py on a fixture flake with real nix and no nixpkgs: four hosts (one aarch64-linux, one with a dot
in its name) and two deploy nodes in a git repo whose later commits change one option of one host, add a failing or a
new host, change a deploy setting, break the flake, or add an input the lock does not pin.

  - Verdicts: two refs with one tree exit 0, each host evaluated once and recorded, so a rerun evaluates no toplevel
    and none is built; the changed host alone is named, on stdout and stderr, exit 1, its node too; so is a host added
    or removed, and a deploy setting moved alone; a head with no deploy output fails, show reads none. Without BASE
    it is the merge base with origin/main, none exits 2.
  - Failures: a host failing two assertions is named with both and its side (base, head, or both when alike), exit 1;
    --skip leaves it out; show exits 1; nix's error keeps a failed IFD build's log once and names a signal kill. A
    head not listing (or not pinning an input) exits 1; a base not listing, a bad ref or --skip, no lock files exit 2.
  - Warnings: uncommitted edits and untracked .nix files with HEAD among the refs (not without), a head behind its
    base, two refs naming one commit.
  - Locks: a heavy lock another process holds is named and waited for, heavy before light; listing a recorded tree
    waits on no heavy job; a heavy lock held by this process, a `flock -o` parent, heavy-lock's HEAVY_LOCK_HELD
    descriptor alone, or NIXOS_QA_LOCKED is not waited on; TERM, HUP and INT while waiting remove the worktree.
  - Output: show prints only `host drvPath` lines on stdout; the time is printed on every exit; no worktree is left."""

import contextlib
import fcntl
import importlib.util
import io
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("drv_parity", HERE / "drv_parity.py")
assert spec and spec.loader
dp = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dp
spec.loader.exec_module(dp)

FLAKE = """{
  outputs = { self }: let
    host = system: version: {
      config.system.build.toplevel = derivation {
        name = "toplevel"; inherit system; builder = "/bin/sh"; args = [ "-c" "echo ${version} > $out" ];
      };
    };
  in {
    nixosConfigurations = {
      alpha = host "x86_64-linux" "ALPHA";
      beta = host "x86_64-linux" "BETA";
      pi = host "aarch64-linux" "PI";
      "x.y" = host "x86_64-linux" "XY";
    } // EXTRA;
    deploy = {
      sshUser = "SSHUSER";
      nodes = builtins.mapAttrs (n: c: { hostname = n; profiles.system.path = c.config.system.build.toplevel; }) {
        inherit (self.nixosConfigurations) alpha beta;
      };
    };
  };
}
"""
ALL = {"alpha", "beta", "pi", "x.y"}
# a host failing two assertions, as a NixOS toplevel throws them
FAILING = '{ asserts = throw "\\nFailed assertions:\\n- first broke\\n- second broke"; }'
TIME = re.compile(r"^drv-parity: \d+ s in total", re.MULTILINE)
HOLD = ("import fcntl, sys, time; f = open(sys.argv[1]); fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); "
        "time.sleep(int(sys.argv[2]))")
# drv_parity.main in a process of its own, on the test's lock files: argv[1] the scripts dir, [2:4] the locks, [4:] args
CHILD = ("import pathlib, sys; sys.path.insert(0, sys.argv[1]); import drv_parity as dp; "
         "dp.LOCK, dp.LIGHT = map(pathlib.Path, sys.argv[2:4]); sys.exit(dp.main(sys.argv[4:]))")
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = dp.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def spawn(*argv: str, wrap: tuple[str, ...] = ()) -> subprocess.Popen[str]:
    return subprocess.Popen([*wrap, sys.executable, "-c", CHILD, str(HERE), str(dp.LOCK), str(dp.LIGHT), *argv],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def until_listed(child: subprocess.Popen[str]) -> str:
    """child's stderr up to its `listed in` line, or to its end if it exits first (never waits forever)."""
    assert child.stderr
    seen = ""
    while "listed in" not in seen:
        line = child.stderr.readline()
        if not line:
            break
        seen += line
    return seen


def commit(repo: pathlib.Path, beta: str, extra: str = "{ }", user: str = "deploy") -> None:
    text = FLAKE.replace('"BETA"', f'"{beta}"').replace("EXTRA", extra).replace("SSHUSER", user)
    (repo / "flake.nix").write_text(text)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", beta],
                   check=True)


@contextlib.contextmanager
def held_by_another(lock: pathlib.Path, seconds: int = 60) -> Iterator[subprocess.Popen[bytes]]:
    """lock held by another process, not this one's ancestor, for seconds or until the block ends."""
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(lock), str(seconds)], stdout=subprocess.PIPE)
    assert p.stdout
    p.stdout.readline()
    try:
        yield p
    finally:
        p.kill()
        p.wait()


def verdicts(out: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^(\S+)\s+\S+\s+\S+\s+(same|differs|added|removed|failed)$",
                                                        out, re.MULTILINE)}


def no_worktree(tmp: pathlib.Path) -> bool:
    listed = subprocess.run(["git", "worktree", "list"], capture_output=True, text=True, check=True).stdout
    return len(listed.splitlines()) == 1 and not list(tmp.glob("drv-parity-*"))


with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    repo = tmp / "repo"
    repo.mkdir()
    os.environ["XDG_STATE_HOME"] = str(tmp / "state")
    (tmp / "t").mkdir()
    os.environ["TMPDIR"] = tempfile.tempdir = str(tmp / "t")
    for v in ("NIXOS_EVAL_RECORD", "NIXOS_QA_LOCKED", "HEAVY_LOCK_HELD"):
        os.environ.pop(v, None)
    dp.LOCK, dp.LIGHT = tmp / "heavy.lock", tmp / "light.lock"
    dp.LOCK.touch()
    dp.LIGHT.touch()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    commit(repo, "BETA")
    subprocess.run(["git", "-C", str(repo), "branch", "base"], check=True)
    os.chdir(repo)

    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 0 and "lacks" not in err, f"two refs with one tree exit 0, a head holding its base unwarned ({rc})")
    check(verdicts(out) == dict.fromkeys(ALL, "same"), f"every host same, the aarch64 and dotted ones too ({out})")
    check("drv-parity: 3 deploy entries: 3 same, 0 differ, 0 failed\n" in out and "node alpha" in out
          and "node beta" in out and "deploy-settings" in out and "node pi" not in out,
          f"every deploy node and the settings are compared too ({out})")
    check(len(re.findall(r"evaluated in", err)) == 4 and "has the tree of base" in err and "evaluated once" in err,
          f"one tree is evaluated once, one nix process per host ({err})")
    check(re.search(r"^drv-parity: \d+ s in total \(evaluations: base \d+ s\)$", out, re.MULTILINE) is not None,
          f"it prints how long it took, once per tree ({out})")
    drvs = re.findall(r"/nix/store/\S+\.drv", out)
    outs = subprocess.run(["nix-store", "-q", "--outputs", *drvs], capture_output=True, text=True, check=True).stdout
    valid = [o for o in outs.split()
             if subprocess.run(["nix-store", "--check-validity", o], capture_output=True, check=False).returncode == 0]
    check(len(drvs) == 12 and outs.split() and not valid, f"no toplevel is built ({outs} {valid})")

    rc, _, err = run("compare")
    check(rc == 2 and "no merge base of origin/main and 'HEAD'" in err, f"no origin/main and no BASE exits 2 ({err})")
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", "base"], check=True)
    rc, out, err = run("compare")
    base_sha = subprocess.run(["git", "rev-parse", "base"], capture_output=True, text=True, check=True).stdout.strip()
    check(rc == 0 and f"base {base_sha} {base_sha[:12]}" in out,
          f"BASE defaults to the merge base with origin/main ({out})")
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 0 and "evaluated in" not in err and err.count("cached (eval record") == 4,
          f"a tree the eval record holds evaluates no toplevel ({err})")

    commit(repo, "BETA-CHANGED")
    subprocess.run(["git", "branch", "changed"], check=True)
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 1, f"a one-host change exits 1 (rc {rc})")
    check(verdicts(out) == {**dict.fromkeys(ALL, "same"), "beta": "differs"}, f"only beta differs ({out})")
    named = "drv-parity: hosts that differ:\nbeta\n"
    check(named in out and named in err and out.split(named)[1].startswith("drv-parity:")
          and err.split(named)[1] == "drv-parity: deploy entries that differ:\nnode beta\n",
          f"that host alone is named, one per line, on stdout and stderr ({out!r} {err!r})")
    check("drv-parity: deploy entries that differ:\nnode beta\n" in out and "1 differ, 0 failed" in out,
          f"so is its deploy node, whose profile path is that toplevel ({out})")

    (repo / "flake.nix").write_text((repo / "flake.nix").read_text().replace("BETA-CHANGED", "BETA"))
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 1 and "uncommitted edits, which are not compared" in err and verdicts(out)["beta"] == "differs",
          f"an uncommitted edit is warned about and not compared ({err})")
    rc, out, err = run("show", "base")
    check(rc == 0 and "uncommitted" not in err, f"with HEAD not a ref, the checkout is not warned about ({err})")
    subprocess.run(["git", "checkout", "-q", "flake.nix"], check=True)
    rc, out, err = run("compare", "base", "base")
    check(rc == 0 and "base and base are one commit" in err, f"two refs naming one commit are said to be one ({err})")
    (repo / " extra one.nix").write_text("{ }")
    rc, out, err = run("show", "HEAD")
    check("untracked .nix files, which no ref holds and so are not compared:  extra one.nix" in err,
          f"an untracked .nix file is named, every space in its name kept ({err})")
    (repo / " extra one.nix").unlink()
    check(rc == 0 and set(re.findall(r"^(\S+) /nix/store/\S+\.drv$", out, re.MULTILINE)) == ALL
          and len(out.splitlines()) == len(ALL) and TIME.search(err),
          f"show prints only `host drvPath` lines on stdout, its summary and time on stderr ({out})")

    with held_by_another(dp.LOCK):
        start = time.monotonic()
        rc, out, err = run("show", "base")
    check(rc == 0 and err.count("cached (eval record") == 4 and time.monotonic() - start < 30
          and "(after 0 s waiting" in err and f"waiting for {dp.LOCK}" not in err,
          f"listing a recorded tree takes the light lock alone: no wait behind another's heavy one ({err})")

    os.environ["NIXOS_EVAL_RECORD"] = "0"
    with held_by_another(dp.LOCK) as holder:
        child = spawn("show", "base")
        listed = until_listed(child)
        time.sleep(1.5)
        holder.kill()
        out, err = child.communicate(timeout=120)
    err = listed + err
    check(child.returncode == 0 and f"waiting for {dp.LOCK}, held by pid" in err
          and re.search(r"evaluated in \d+ s \(after [1-9]\d* s waiting for the locks\)", err) is not None,
          f"a heavy lock another process holds is named, then waited for ({err})")
    with held_by_another(dp.LIGHT) as holder:
        waits: list[float] = []

        def take() -> None:
            with dp.locks(True, waits):
                pass

        taker = threading.Thread(target=take)
        taker.start()
        time.sleep(1)
        with open(dp.LOCK) as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                heavy_first = False
            except BlockingIOError:
                heavy_first = True
        holder.kill()
        taker.join(timeout=30)
    check(heavy_first and not taker.is_alive() and len(waits) == 2 and waits[1] >= 0.5,
          f"heavy is taken first, then light is waited for while another process holds it ({heavy_first} {waits})")
    with open(dp.LOCK) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        rc, out, err = run("show", "base")
    check(rc == 0 and "held by this process or an ancestor already: only the light lock" in err,
          f"heavy held by this process: not taken again, no wait on itself ({err})")
    child = spawn("show", "base", wrap=("flock", "-o", str(dp.LOCK)))
    out, err = child.communicate(timeout=120)
    check(child.returncode == 0 and "held by this process or an ancestor already" in err
          and f"waiting for {dp.LOCK}" not in err,
          f"heavy held by a `flock -o` parent: not waited on ({err})")
    with held_by_another(dp.LOCK):
        os.environ["NIXOS_QA_LOCKED"] = "1"
        start = time.monotonic()
        rc, out, err = run("show", "base")
        os.environ.pop("NIXOS_QA_LOCKED")
    check(rc == 0 and "only the light lock" in err and time.monotonic() - start < 30,
          f"under nixos:qa's NIXOS_QA_LOCKED=1 the heavy lock its launcher holds is not waited on ({err})")
    with open(dp.LOCK) as inherited:
        fcntl.flock(inherited, fcntl.LOCK_EX)
        lid = dp.heavy_lock.lock_id(os.fstat(inherited.fileno()))
        ancestor, dp.heavy_lock.ancestor = dp.heavy_lock.ancestor, lambda _held: None
        try:
            os.environ["HEAVY_LOCK_HELD"] = lid
            marked = dp.heavy_held()
            os.environ["HEAVY_LOCK_HELD"] = "0:0:0"
            unmarked = dp.heavy_held()
        finally:
            dp.heavy_lock.ancestor = ancestor
            os.environ.pop("HEAVY_LOCK_HELD")
    check(marked and not unmarked, "heavy-lock's HEAVY_LOCK_HELD and the inherited descriptor count alone, as for a "
          f"holder in another PID namespace; another lock's id does not ({marked} {unmarked})")
    for sig, code in ((signal.SIGTERM, 143), (signal.SIGHUP, 129), (signal.SIGINT, 130)):
        with held_by_another(dp.LOCK):
            child = spawn("show", "base")
            listed = until_listed(child)
            time.sleep(1)
            child.send_signal(sig)
            out, err = child.communicate(timeout=60)
        check(child.returncode == code and "listed in" in listed and no_worktree(tmp / "t") and TIME.search(err),
              f"a {sig.name} while waiting on the lock removes the worktree ({child.returncode} {listed}{err})")
    rc, out, err = run("compare", "base", "HEAD", "--skip", "nosuch")
    check(rc == 2 and "--skip names no host" in err and "evaluated in" not in err and "(evaluations: base " in out,
          f"a --skip naming no host exits 2 before any toplevel is evaluated, its time printed ({rc} {err})")
    rc, out, err = run("compare", "base", "no-such-ref")
    check(rc == 2 and "'no-such-ref' is not a commit" in err and "listed in" not in err and TIME.search(out),
          f"an unknown ref exits 2 before any evaluation, its time printed ({rc} {err})")
    rc, out, err = run("show", "")
    check(rc == 2 and "'' is not a commit" in err, f"an empty ref is named as one ({rc} {err})")
    os.environ.pop("NIXOS_EVAL_RECORD")

    commit(repo, "BETA-CHANGED", FAILING)
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    gone = ("drv-parity: hosts that did not evaluate:\nasserts (head): error: Failed assertions:\n    - first broke\n"
            "    - second broke\n")
    check(rc == 1 and verdicts(out).get("asserts") == "failed" and gone in out and gone in err,
          f"a host failing two assertions exits 1, named with both on stdout and stderr ({out} {err})")
    check(re.search(r"FAILED in \d+ s: error: Failed assertions:\n    - first broke\n    - second broke\n", err)
          is not None,
          f"its progress line indents the error's later lines ({err})")
    rc, out, err = run("show", "HEAD")
    check(rc == 1 and "asserts (" not in err and "asserts: error: Failed assertions:" in err,
          f"show exits 1 on a host that does not evaluate, named ({rc} {err})")
    commit(repo, "BETA-CHANGED", FAILING.replace("second", "third"))
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    check(rc == 1 and "asserts (base): error: Failed assertions:\n    - first broke\n    - second broke\n" in err
          and "asserts (head): error: Failed assertions:\n    - first broke\n    - third broke\n" in err,
          f"a host failing on both sides, differently, is named with each side's error ({err})")
    check("drv-parity: 5 host(s): 4 same, 0 differ, 1 failed\n" in out,
          f"the summary counts that host once, as one failed host ({out})")
    rc, out, err = run("compare", "HEAD", "HEAD")
    check(rc == 1 and "asserts (base and head): error:" in err, f"one error on both sides is named once ({err})")
    rc, out, err = run("compare", "HEAD~1", "HEAD", "--skip", "asserts")
    check(rc == 0 and "skipped by --skip: asserts" in out and "asserts" not in verdicts(out),
          f"--skip leaves it out, said ({rc} {out} {err})")

    commit(repo, "BETA-CHANGED", '{ gamma = host "x86_64-linux" "GAMMA"; }')
    rc, out, err = run("compare", "changed", "HEAD")
    check(rc == 1 and verdicts(out).get("gamma") == "added" and "hosts that differ:\ngamma\n" in err,
          f"a host added differs, named ({rc} {out} {err})")
    rc, out, err = run("compare", "HEAD", "changed")
    check(rc == 1 and verdicts(out).get("gamma") == "removed" and "hosts that differ:\ngamma\n" in err
          and "changed lacks 3 commit(s) of HEAD, whose changes show as differences" in err,
          f"a host removed differs, named, and a head behind its base is warned about ({rc} {out} {err})")

    commit(repo, "BETA-CHANGED", '{ gamma = host "x86_64-linux" "GAMMA"; }', user="root")
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    check(rc == 1 and set(verdicts(out).values()) == {"same"}
          and "deploy entries that differ:\ndeploy-settings\n" in err,
          f"a deploy setting outside nodes moved alone exits 1, named ({rc} {out} {err})")

    (repo / "flake.nix").write_text("{ outputs = ")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "unparsable"], check=True)
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    unlisted = "drv-parity: hosts that do not list:\nHEAD "
    check(rc == 1 and unlisted in out and unlisted in err and "listing nixosConfigurations failed: error:" in err
          and "evaluated in" not in err and "same" not in out,
          f"a head whose hosts do not list fails, said on stdout and stderr, no table ({rc} {out} {err})")
    rc, out, err = run("compare", "HEAD", "HEAD~1")
    check(rc == 2 and "HEAD is no base to compare with: listing nixosConfigurations failed" in err
          and "(evaluations: HEAD " in out,
          f"a base whose hosts do not list exits 2 ({rc} {err})")

    shown = subprocess.run(["git", "show", "HEAD~1:flake.nix"], capture_output=True, text=True, check=True).stdout
    (repo / "flake.nix").write_text(re.sub(r"\n    deploy = \{.*?\n    \};", "", shown, flags=re.S))
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "no deploy"], check=True)
    rc, out, err = run("compare", "HEAD~2", "HEAD")
    check(rc == 1 and "listing deploy failed: error:" in err and "hosts that do not list:\nHEAD " in out,
          f"a head with no deploy output fails as one whose hosts do not list ({rc} {out} {err})")
    rc, out, err = run("show", "HEAD")
    check(rc == 0 and "deploy" not in err, f"show reads no deploy output ({rc} {err})")

    dep, unlocked = tmp / "dep", tmp / "unlocked"
    dep.mkdir()
    (dep / "flake.nix").write_text("{ outputs = _: { }; }")
    subprocess.run(["git", "init", "-q", "-b", "main", str(unlocked)], check=True)
    commit(unlocked, "BETA")
    (unlocked / "flake.nix").write_text((unlocked / "flake.nix").read_text().replace(
        "outputs = { self }:", f'inputs.dep.url = "path:{dep}";\n  outputs = {{ self, dep }}:'))
    subprocess.run(["git", "-C", str(unlocked), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "dep"],
                   check=True)
    os.chdir(unlocked)
    rc, out, err = run("show", "HEAD")
    check(rc == 1 and "listing nixosConfigurations failed" in err and "lock file" in err and "evaluated in" not in err,
          f"a ref whose flake.lock does not pin its input fails, its input not resolved now ({rc} {err})")
    os.chdir(repo)

    dp.LIGHT = tmp / "absent.lock"
    rc, out, err = run("show", "base")
    check(rc == 2 and "refused" in err and "cached" not in err, f"a host without the lock files exits 2 ({err})")
    check(no_worktree(tmp / "t"), "no worktree or its directory is left behind")

    def interrupted(*args: str) -> str:
        raise SystemExit(130)

    git, dp.git = dp.git, interrupted
    try:
        with contextlib.ExitStack() as stack, contextlib.redirect_stderr(io.StringIO()) as said:
            dp.worktree(repo, "HEAD", stack)
    except SystemExit:
        pass
    finally:
        dp.git = git
    check(no_worktree(tmp / "t") and "`git worktree prune` clears any entry" in said.getvalue(),
          f"a signal while a worktree is added removes its directory, said ({said.getvalue()})")

IFD = """building '/nix/store/aaa-dep.drv'...
error: Cannot build '/nix/store/aaa-dep.drv'.
       Reason: builder failed with exit code 3.
       Last 1 log lines:
       > dep log
       For full logs, run:
         nix log /nix/store/aaa-dep.drv
error:
       \u2026 while calling the 'import' builtin

       error: Cannot build '/nix/store/bbb-ifd.drv'.
       Reason: 1 dependency failed.
"""
said = dp.nix_error(IFD, 1)
check(said.startswith("error: Cannot build '/nix/store/aaa-dep.drv'.") and "> dep log" in said
      and "nix log /nix/store/aaa-dep.drv" in said and said.endswith("Reason: 1 dependency failed.")
      and "while calling" not in said,
      f"nix 2.34's IFD whose dependency fails: that build's earlier error is kept with its log, the trace not ({said})")
said = dp.nix_error("error: Cannot build 'a'.\n> a log\nerror:\n  error: Cannot build 'a'.\n  > a log\n", 1)
check(said == "error: Cannot build 'a'.\n> a log", f"a build failing as the last error is said once ({said!r})")
said = dp.nix_error("error: Cannot build 'a'.\n> a log\nbuilding 'b'...\nwarning: w\nerror:\n"
                    "  error: Cannot build 'b'.\n", 1)
check(said == "error: Cannot build 'a'.\n> a log\nerror: Cannot build 'b'.",
      f"progress and warning lines after a failed build are dropped ({said!r})")
said = dp.nix_error("error: Cannot build 'a'.\n> a log\nerror: Cannot build 'a'.\n> a log\nerror:\n  error: b\n", 1)
check(said == "error: Cannot build 'a'.\n> a log\nerror: b",
      f"a failed build said twice by nix is said once ({said!r})")
said = dp.nix_error("error: Cannot build 'a'.\n> a log\nerror:\n  error: Cannot build 'a'.\n", 1)
check(said == "error: Cannot build 'a'.\n> a log\nerror: Cannot build 'a'.",
      f"a failed build's log is kept when the last error repeats only its first line ({said!r})")
said = dp.nix_error("warning: ignoring untrusted flake configuration setting 'x'.\nPass --accept-flake-config\n", -9)
check(said == "Pass --accept-flake-config (killed by signal 9)", f"a nix killed before any error names it ({said!r})")
said = dp.nix_error("error: Cannot build 'x'.\n> log\n", -9)
check(said == "error: Cannot build 'x'.\n> log\n(killed by signal 9)",
      f"a nix killed after an error names it ({said!r})")

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
