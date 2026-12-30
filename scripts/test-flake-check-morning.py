"""pkgs/flake-check's morning mode (#2514) on fake git and nix: a check whose drvPath has a pass row in passes.tsv is
reused and not built, a failed row is no pass, a changed drvPath builds again; each build appends its row (drvPath,
check, result, sha, seconds) with --max-jobs; the one line names built, reused and the result; a failed evaluation is
result=fail with nothing built; a failed ls-remote, clone or fetch is result=unknown and exit 1; no build takes the heavy lock when everything is reused;
with no pass in the table nothing is evaluated or built and the line is result=unknown reason=no-baseline (#2546); --seed
records a pass for each check whose outputs are valid in the store and builds nothing.
Run: python3 scripts/test-flake-check-morning.py FLAKE_CHECK"""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

HEAD = "c" * 40
UNKNOWN = "gate=morning sha=unknown built=0 reused=0 result=unknown"
FAKE = r'''import json, os, pathlib, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps([name, *args]) + "\n")
if name == "git":
    if args[0] == os.environ.get("FAKE_GIT_FAIL"):
        sys.exit(128)
    if args[0] == "ls-remote":
        print(os.environ["FAKE_HEAD"] + "\trefs/heads/main")
    elif args[0] == "clone":
        pathlib.Path(args[-1], ".git").mkdir(parents=True)
    elif args[:2] == ["worktree", "add"]:
        pathlib.Path(args[-2]).mkdir(parents=True)
    elif args[:2] == ["worktree", "remove"]:
        pathlib.Path(args[-1]).rmdir()
if name == "nix":
    if args[0] == "eval":
        if os.environ.get("FAKE_EVAL_FAIL"):
            sys.exit(1)
        print(os.environ["FAKE_DRVS"])
    if args[0] == "build":
        sys.exit(1 if "bad" in args[-1] else 0)
if name == "nix-store":
    if args[:2] == ["--query", "--outputs"]:
        print(args[2].removesuffix(".drv") + "-out")
    if args[0] == "--check-validity":
        sys.exit(0 if all(any(v in a for v in os.environ.get("FAKE_VALID", "").split(",") if v)
                          for a in args[1:]) else 1)
'''


def load(path):
    loader = importlib.machinery.SourceFileLoader("flake_check", path)
    spec = importlib.util.spec_from_loader("flake_check", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["flake_check"] = mod
    loader.exec_module(mod)
    return mod


def morning(fc, t, drvs, *extra, state="state", **env):
    bin_ = t / "bin"
    bin_.mkdir(exist_ok=True)
    for n in ("git", "nix", "nix-store"):
        (bin_ / n).write_text(f"#!{sys.executable}\n{FAKE}")
        (bin_ / n).chmod(0o755)
    log = t / "log"
    log.write_text("")
    p = subprocess.run([sys.executable, fc, "morning", "--repo", "r", "--state", str(t / state), *extra],
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FAKE_LOG": str(log),
                            "FAKE_HEAD": HEAD, "FAKE_DRVS": json.dumps(drvs), **env},
                       capture_output=True, text=True)
    builds = [c for c in map(json.loads, log.read_text().splitlines()) if c[:2] == ["nix", "build"]]
    return p, builds


def main():
    fc = sys.argv[1]
    mod = load(fc)
    with tempfile.TemporaryDirectory() as d:
        t = pathlib.Path(d)
        table = t / "passes.tsv"
        check(mod.passes(table) == set(), "no table yet: no passes")
        table.write_text("/d/a.drv\ta\tpass\ts\t3\n/d/b.drv\tb\tfail\ts\t4\nshort\trow\n")
        check(mod.passes(table) == {"/d/a.drv"}, "only pass rows count, a fail row and a short row do not")
        check(mod.changed({"a": "/d/a.drv", "b": "/d/b.drv", "c": "/d/c.drv"}, {"/d/a.drv"}) == ["b", "c"],
              "a check whose drvPath passed is reused, the others build")
        check(mod.changed({"a": "/d/a2.drv"}, {"/d/a.drv"}) == ["a"], "a changed drvPath builds again")

        (t / "state").mkdir()
        drvs = {"one": "/nix/store/1-one.drv", "two": "/nix/store/2-two.drv"}
        p, builds = morning(fc, t, drvs, "--max-jobs", "2")
        calls = [json.loads(c)[0] for c in (t / "log").read_text().splitlines()]
        check(p.returncode == 0 and p.stdout.splitlines()[-1:]
              == [f"gate=morning sha={HEAD} built=0 reused=0 result=unknown reason=no-baseline"]
              and "nix" not in calls and not (t / "state" / "passes.tsv").exists(),
              f"an empty table evaluates and builds nothing: {p.stdout!r} {calls}")

        p, builds = morning(fc, t, drvs, "--seed", FAKE_VALID="one")
        rows = [r.split("\t") for r in (t / "state" / "passes.tsv").read_text().splitlines()]
        check(p.returncode == 0 and f"gate=morning sha={HEAD} built=0 reused=1 result=unknown reason=seeded" in p.stdout
              and not builds and rows == [[drvs["one"], "one", "pass", HEAD, "0"]],
              f"--seed records only the check whose outputs are valid and builds nothing: {p.stdout!r} {rows} {builds}")

        p, builds = morning(fc, t, drvs, "--max-jobs", "2")
        check(p.returncode == 0 and f"gate=morning sha={HEAD} built=1 reused=1 result=pass" in p.stdout,
              f"the seeded check is reused, the other builds: {p.stdout!r} {p.stderr[-300:]!r}")
        check(len(builds) == 1 and builds[0][2:5] == ["--no-link", "--max-jobs", "2"],
              f"each build has --max-jobs 2: {builds}")
        rows = [r.split("\t") for r in (t / "state" / "passes.tsv").read_text().splitlines()]
        check([r[:4] for r in rows] == [[drvs["one"], "one", "pass", HEAD], [drvs["two"], "two", "pass", HEAD]]
              and all(r[4].isdigit() for r in rows), f"each build appends drvPath, check, result, sha, seconds: {rows}")

        lock = t / "heavy.lock"
        lock.write_text("")
        drvs["bad"] = "/nix/store/3-bad.drv"
        p, builds = morning(fc, t, drvs, "--lock", str(lock))
        check("built=1 reused=2 result=fail" in p.stdout and [b[-1] for b in builds] == ["/nix/store/3-bad.drv^*"],
              f"a second run builds only the new check, and its failure is red: {p.stdout!r} {builds}")
        p, builds = morning(fc, t, drvs)
        check("built=1 reused=2 result=fail" in p.stdout, "a failed row is no pass: that check builds again")

        del drvs["bad"]
        p, builds = morning(fc, t, drvs, "--lock", str(t / "absent.lock"))
        check(p.returncode == 0 and "built=0 reused=2 result=pass" in p.stdout and not builds,
              f"everything reused: nothing built and no heavy lock opened: {p.stdout!r} {p.stderr[-300:]!r}")

        p, builds = morning(fc, t, drvs, FAKE_EVAL_FAIL="1")
        check(p.returncode == 0 and f"gate=morning sha={HEAD} built=0 reused=0 result=fail" in p.stdout
              and not builds, "a failed evaluation is red with nothing built")

        for step, state in (("ls-remote", "state"), ("clone", "fresh"), ("fetch", "state")):
            p, builds = morning(fc, t, drvs, state=state, FAKE_GIT_FAIL=step)
            check(p.returncode != 0 and p.stdout.splitlines()[-1:] == [UNKNOWN] and not builds,
                  f"a failed {step} prints the unknown line and exits non-zero: {p.returncode} {p.stdout!r}")
    finish()


if __name__ == "__main__":
    main()
