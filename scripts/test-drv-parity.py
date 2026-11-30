#!/usr/bin/env python3
"""scripts/drv_parity.py on a fixture flake with real nix and no nixpkgs: four hosts (one aarch64-linux, whose drvPath
evaluates on x86 and is never built, and one with a dot in its name) in a git repo whose second commit changes one
option of one host. Two refs with one tree exit 0 and evaluate each host once, into the eval record, from which a second
run evaluates no toplevel; the changed host alone is named as differing, on stdout and stderr, with exit 1, as is a host
added or removed; a host that throws fails the run and is named on both, unless --skip leaves it out; a --skip naming no
host, an unknown ref and a ref whose host names do not evaluate fail before any toplevel is evaluated; uncommitted
edits, untracked .nix files, a head behind its base and two refs naming one commit are warned about. Locks: an
evaluation waits for the heavy lock another process holds, heavy is taken before light and light waited for, listing a
recorded tree waits on no heavy job, and neither a heavy lock this process holds nor nixos:qa's NIXOS_QA_LOCKED is
waited on; a TERM or HUP while it waits removes its worktree; a host without the lock files is refused. A ref whose
input has no flake.lock entry gets none written, so its tree is recorded. show prints every host's drvPath; the time is
printed on every exit; no worktree is left behind."""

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
  };
}
"""
ALL = {"alpha", "beta", "pi", "x.y"}
TIME = re.compile(r"^drv-parity: \d+ s in total", re.M)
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


def commit(repo: pathlib.Path, beta: str, extra: str = "{ }") -> None:
    (repo / "flake.nix").write_text(FLAKE.replace('"BETA"', f'"{beta}"').replace("EXTRA", extra))
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", beta],
                   check=True)


@contextlib.contextmanager
def held_by_another(lock: pathlib.Path, seconds: int = 60) -> Iterator[subprocess.Popen]:
    """lock held by another process, not this one's ancestor, for seconds or until the block ends."""
    p = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1]); "
                          "fcntl.flock(f, fcntl.LOCK_EX); print(flush=True); time.sleep(int(sys.argv[2]))", str(lock),
                          str(seconds)], stdout=subprocess.PIPE)
    assert p.stdout
    p.stdout.readline()
    try:
        yield p
    finally:
        p.kill()
        p.wait()


def verdicts(out: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^(\S+)\s+\S+\s+\S+\s+(same|differs|added|removed|failed)$",
                                                        out, re.M)}


with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    repo = tmp / "repo"
    repo.mkdir()
    os.environ["XDG_STATE_HOME"] = str(tmp / "state")
    (tmp / "t").mkdir()
    tempfile.tempdir = str(tmp / "t")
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
    check(len(re.findall(r"evaluated in", err)) == 4 and "has the tree of base" in err and "evaluated once" in err,
          f"one tree is evaluated once, one nix process per host ({err})")
    check(re.search(r"^drv-parity: \d+ s in total \(evaluations: base \d+ s\)$", out, re.M) is not None,
          f"it prints how long it took, once per tree ({out})")

    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 0 and "evaluated in" not in err and err.count("cached (eval record") == 4,
          f"a tree the eval record holds evaluates no toplevel ({err})")

    commit(repo, "BETA-CHANGED")
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 1, f"a one-host change exits 1 (rc {rc})")
    check(verdicts(out) == {**dict.fromkeys(ALL, "same"), "beta": "differs"}, f"only beta differs ({out})")
    named = "drv-parity: hosts that differ:\nbeta\n"
    check(named in out and named in err and out.split(named)[1].startswith("drv-parity:")
          and err.split(named)[1] == "",
          f"that host alone is named, one per line, on stdout and stderr ({out!r} {err!r})")

    (repo / "flake.nix").write_text((repo / "flake.nix").read_text().replace("BETA-CHANGED", "BETA"))
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 1 and "uncommitted edits, which are not compared" in err and verdicts(out)["beta"] == "differs",
          f"an uncommitted edit is warned about and not compared ({err})")
    subprocess.run(["git", "checkout", "-q", "flake.nix"], check=True)

    rc, out, err = run("compare", "base", "base")
    check(rc == 0 and "base and base are one commit" in err, f"two refs naming one commit are said to be one ({err})")
    (repo / "extra.nix").write_text("{ }")
    rc, out, err = run("show", "base")
    check("untracked .nix files, which no ref holds and so are not compared: extra.nix" in err,
          f"an untracked .nix file is named ({err})")
    (repo / "extra.nix").unlink()

    with held_by_another(dp.LOCK):
        start = time.monotonic()
        rc, out, err = run("show", "base")
    check(rc == 0 and err.count("cached (eval record") == 4 and time.monotonic() - start < 30
          and "listed in 0 s (after 0 s waiting" in err,
          f"listing a recorded tree takes the light lock alone: no wait behind another's heavy one ({err})")

    os.environ["NIXOS_EVAL_RECORD"] = "0"
    with held_by_another(dp.LOCK, 3):
        rc, out, err = run("show", "base")
    check(rc == 0 and re.search(r"evaluated in \d+ s \(after [1-9]\d* s waiting for the locks\)", err) is not None,
          f"an evaluation waits for the heavy lock another process holds ({err})")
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
    check(heavy_first and not taker.is_alive() and len(waits) == 2 and waits[1] >= 0.9,
          f"heavy is taken first, then light is waited for while another process holds it ({heavy_first} {waits})")
    with open(dp.LOCK) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        rc, out, err = run("show", "base")
    check(rc == 0 and "held by this process or an ancestor already: only the light lock" in err,
          f"heavy held by this process: not taken again, no wait on itself ({err})")
    with held_by_another(dp.LOCK):
        os.environ["NIXOS_QA_LOCKED"] = "1"
        start = time.monotonic()
        rc, out, err = run("show", "base")
        os.environ.pop("NIXOS_QA_LOCKED")
    check(rc == 0 and "only the light lock" in err and time.monotonic() - start < 30,
          f"under nixos:qa's NIXOS_QA_LOCKED=1 the heavy lock its launcher holds is not waited on ({err})")
    for sig, code in ((signal.SIGTERM, 143), (signal.SIGHUP, 129)):
        with held_by_another(dp.LOCK):
            child = subprocess.Popen([sys.executable, "-c", "import pathlib, sys; sys.path.insert(0, sys.argv[1]); "
                                      "import drv_parity as dp; dp.LOCK, dp.LIGHT = map(pathlib.Path, sys.argv[2:4]); "
                                      "sys.exit(dp.main(['show', 'base']))", str(HERE), str(dp.LOCK), str(dp.LIGHT)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     env=os.environ | {"TMPDIR": str(tmp / "t")})
            assert child.stderr
            while "listed in" not in child.stderr.readline():
                pass
            time.sleep(1)
            child.send_signal(sig)
            out, err = child.communicate(timeout=60)
        worktrees = subprocess.run(["git", "worktree", "list"], capture_output=True, text=True, check=True).stdout
        check(child.returncode == code and len(worktrees.splitlines()) == 1
              and not list((tmp / "t").glob("drv-parity-*")) and TIME.search(out),
              f"a {sig.name} while waiting on the lock removes the worktree ({child.returncode} {worktrees} {err})")
    rc, out, err = run("compare", "base", "HEAD", "--skip", "nosuch")
    check(rc == 1 and "--skip names no host" in err and "evaluated in" not in err and TIME.search(out),
          f"a --skip naming no host fails before any toplevel is evaluated, its time printed ({rc} {err})")
    rc, out, err = run("compare", "base", "no-such-ref")
    check(rc == 1 and "no-such-ref" in err and "evaluated in" not in err and TIME.search(out),
          f"an unknown ref fails before any evaluation, its time printed ({rc} {err})")
    os.environ.pop("NIXOS_EVAL_RECORD")

    commit(repo, "BETA-CHANGED", '{ broken = throw "seeded"; }')
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    gone = "drv-parity: hosts that did not evaluate:\nbroken: error: seeded\n"
    check(rc == 1 and verdicts(out).get("broken") == "failed" and gone in out and gone in err,
          f"a host that does not evaluate fails the run, named with its error on stdout and stderr ({out} {err})")
    rc, out, err = run("compare", "HEAD~1", "HEAD", "--skip", "broken")
    check(rc == 0 and "skipped by --skip: broken" in out and "broken" not in verdicts(out),
          f"--skip leaves it out, said ({rc} {out} {err})")
    rc, out, err = run("show", "HEAD", "--skip", "broken")
    check(rc == 0 and set(re.findall(r"^(\S+) /nix/store/\S+\.drv$", out, re.M)) == ALL
          and "skipped by --skip: broken" in out, f"show prints every host's drvPath but a skipped one ({out})")

    commit(repo, "BETA-CHANGED", '{ gamma = host "x86_64-linux" "GAMMA"; }')
    rc, out, err = run("compare", "HEAD~2", "HEAD")
    check(rc == 1 and verdicts(out).get("gamma") == "added" and "hosts that differ:\ngamma\n" in err,
          f"a host added differs, named ({rc} {out} {err})")
    rc, out, err = run("compare", "HEAD", "HEAD~2")
    check(rc == 1 and verdicts(out).get("gamma") == "removed" and "hosts that differ:\ngamma\n" in err
          and "HEAD~2 lacks 2 commit(s) of HEAD, whose changes show as differences" in err,
          f"a host removed differs, named, and a head behind its base is warned about ({rc} {out} {err})")

    (repo / "flake.nix").write_text("{ outputs = ")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "unparsable"], check=True)
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    check(rc == 1 and "HEAD: listing nixosConfigurations failed: error:" in err and "evaluated in" not in err
          and "same" not in out, f"a ref whose hosts do not list fails, no table ({rc} {out} {err})")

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
    again = run("show", "HEAD")
    check(rc == 0 and "evaluated in" in err and "not recorded" not in err and again[0] == 0
          and again[2].count("cached (eval record") == 4,
          f"a ref with no flake.lock for its input writes none: its tree is recorded ({err} {again[2]})")
    os.chdir(repo)

    dp.LIGHT = tmp / "absent.lock"
    rc, out, err = run("show", "base")
    check(rc == 1 and "refused" in err and "cached" not in err, f"a host without the lock files is refused ({err})")

    worktrees = subprocess.run(["git", "worktree", "list"], capture_output=True, text=True, check=True).stdout
    check(len(worktrees.splitlines()) == 1, f"no worktree is left behind ({worktrees})")
    check(not list((tmp / "t").glob("drv-parity-*")), "no worktree directory is left behind")

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
