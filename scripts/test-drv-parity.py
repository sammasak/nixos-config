#!/usr/bin/env python3
"""scripts/drv_parity.py on a fixture flake with real nix and no nixpkgs: three hosts (one aarch64-linux, whose drvPath
evaluates on x86 and is never built) in a git repo whose second commit changes one option of one host. Two refs with one
tree exit 0, evaluate each host once and record it in the eval record, whose second run evaluates nothing; the changed
host alone is named as differing, on stdout and stderr, with exit 1, as is a host on one side only; a host that throws
fails the run and is named, unless --skip leaves it out; a --skip naming no host fails; a ref whose host names do not
evaluate fails; show prints every host's drvPath; an unknown ref fails."""

import contextlib
import importlib.util
import io
import os
import pathlib
import re
import subprocess
import sys
import tempfile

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
    } // EXTRA;
  };
}
"""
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


def verdicts(out: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r"^(\S+)\s+\S+\s+\S+\s+(same|differs|added|removed|failed)$",
                                                        out, re.M)}


with tempfile.TemporaryDirectory() as d:
    tmp = pathlib.Path(d)
    repo = tmp / "repo"
    repo.mkdir()
    os.environ["XDG_STATE_HOME"] = str(tmp / "state")
    os.environ.pop("NIXOS_EVAL_RECORD", None)
    dp.LOCK, dp.LIGHT = tmp / "heavy.lock", tmp / "light.lock"
    dp.LOCK.touch()
    dp.LIGHT.touch()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    commit(repo, "BETA")
    subprocess.run(["git", "-C", str(repo), "branch", "base"], check=True)
    os.chdir(repo)

    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 0, f"two refs with one tree exit 0 (rc {rc})")
    check(verdicts(out) == {"alpha": "same", "beta": "same", "pi": "same"}, f"every host same, the aarch64 one too ({out})")
    check(len(re.findall(r"evaluated in", err)) == 3 and "evaluated above: not evaluated again" in err,
          f"one tree is evaluated once, one nix process per host ({err})")
    check(re.search(r"^drv-parity: \d+ s in total \(evaluations: base \d+ s, HEAD 0 s\)$", out, re.M) is not None,
          f"it prints how long it took ({out})")

    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 0 and "evaluated in" not in err and err.count("cached (eval record") == 3,
          f"a tree the eval record holds is not evaluated again ({err})")

    commit(repo, "BETA-CHANGED")
    rc, out, err = run("compare", "base", "HEAD")
    check(rc == 1, f"a one-host change exits 1 (rc {rc})")
    check(verdicts(out) == {"alpha": "same", "beta": "differs", "pi": "same"}, f"only beta differs ({out})")
    named = "drv-parity: hosts that differ:\nbeta\n"
    check(named in out and named in err and "alpha" not in out.split(named)[1] and "\npi" not in err.split(named)[1],
          f"that host alone is named, one per line, on stdout and stderr ({out!r} {err!r})")

    commit(repo, "BETA-CHANGED", '{ broken = throw "seeded"; }')
    rc, out, err = run("compare", "HEAD~1", "HEAD")
    check(rc == 1 and verdicts(out).get("broken") == "failed" and "broken: error: seeded" in err,
          f"a host that does not evaluate fails the run, named with its error ({out} {err})")
    rc, out, err = run("compare", "HEAD~1", "HEAD", "--skip", "broken")
    check(rc == 0 and "skipped by --skip: broken" in out and "broken" not in verdicts(out),
          f"--skip leaves it out, said ({rc} {out} {err})")
    rc, out, err = run("compare", "HEAD~1", "HEAD", "--skip", "nosuch")
    check(rc == 1 and "--skip names no host" in err, f"a --skip naming no host fails ({rc} {err})")

    rc, out, err = run("show", "HEAD", "--skip", "broken")
    check(rc == 0 and set(re.findall(r"^(\w+) /nix/store/\S+\.drv$", out, re.M)) == {"alpha", "beta", "pi"}
          and "skipped by --skip: broken" in out, f"show prints every host's drvPath but a skipped one ({out})")
    commit(repo, "BETA-CHANGED", '{ gamma = host "x86_64-linux" "GAMMA"; }')
    rc, out, err = run("compare", "HEAD~2", "HEAD")
    check(rc == 1 and verdicts(out).get("gamma") == "added" and "hosts that differ:\ngamma\n" in err,
          f"a host on one side only differs, named ({rc} {out} {err})")
    (repo / "flake.nix").write_text("{ outputs = ")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "unparsable"], check=True)
    rc, out, err = run("show", "HEAD")
    check(rc == 1 and "(nixosConfigurations): error:" in err, f"a ref whose hosts do not list fails ({rc} {err})")
    rc, out, err = run("show", "no-such-ref")
    check(rc == 1 and "no-such-ref" in err, f"an unknown ref fails ({rc} {err})")
    worktrees = subprocess.run(["git", "worktree", "list"], capture_output=True, text=True, check=True).stdout
    check(len(worktrees.splitlines()) == 1, f"no worktree is left behind ({worktrees})")

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
