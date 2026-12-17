"""pkgs/nixpkgs-weekly on a fake nix: a sha that is not 40 hex runs nothing; every evaluation is of github:<repo>/<sha>
with import-from-derivation off; a toplevel that does not build leaves no manifest; a built sha gets a manifest of
each host's drvPath and outPath and the checks' result, one out-link per host, and drops the other shas' roots; a
rerun on a sha with a manifest calls no nix and repeats the recorded result. pull evaluates the same way, copies
exactly those outPaths from the cache, roots and records them, and a copy that fails leaves no manifest.
Run: python3 scripts/test-nixpkgs-weekly.py NIXPKGS_WEEKLY"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from gate_probe import check, finish

SHA, OLD = "c" * 40, "d" * 40
FAKE = r'''import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if args[0] == "eval":
    target = [a for a in args if "#" in a][0]
    if target.endswith("#nixosConfigurations"):
        print(json.dumps(["black-pi", "msi-ms7758"]))
    else:
        host = target.split("#nixosConfigurations.")[1].split(".")[0]
        print(json.dumps({"drvPath": f"/nix/store/d-{host}.drv", "outPath": f"/nix/store/o-{host}"}))
elif args[0] == "build" and "--out-link" in args:
    link = args[args.index("--out-link") + 1]
    os.symlink("/nix/store/o-" + os.path.basename(link), link)
elif args[0] == "build":
    sys.exit(int(os.environ.get("FAKE_BUILD_RC", "0")))
elif args[0] == "copy":
    sys.exit(int(os.environ.get("FAKE_COPY_RC", "0")))
elif args[:2] == ["flake", "check"]:
    sys.exit(int(os.environ.get("FAKE_CHECK_RC", "0")))
'''


def main():
    exe = sys.argv[1]
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        bins = t / "bin"
        bins.mkdir()
        (bins / "nix").write_text(f"#!{sys.executable}\n{FAKE}")
        (bins / "nix").chmod(0o755)
        state, log = t / "state", t / "log"
        state.mkdir()
        (state / OLD).mkdir()
        (state / OLD / "msi-ms7758").symlink_to("/nix/store/o-old")
        (state / "notes").write_text("kept")
        env = {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_LOG": str(log)}

        def run(sha, *cmd, **extra):
            log.write_text("")
            r = subprocess.run([exe, *(cmd or ["build"]), sha, "--state", str(state), "--flake-base", "github:o/r"],
                               env={**env, **extra}, capture_output=True, text=True, check=False)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            return r.returncode, r.stderr, calls

        rc, err, calls = run("main")
        check(rc == 2 and "not a full commit sha" in err and calls == [], f"a ref, not a sha: usage error, no nix ({rc})")

        rc, err, calls = run(SHA, FAKE_BUILD_RC="1")
        check(rc == 1 and not (state / SHA / "manifest.json").exists() and (state / OLD).exists(),
              f"a toplevel that does not build: exit 1, no manifest, last week's roots kept ({rc}, {err!r})")

        rc, err, calls = run(SHA)
        manifest = json.loads((state / SHA / "manifest.json").read_text())
        evals = [c for c in calls if c[0] == "eval"]
        check(rc == 0 and manifest == {
            "sha": SHA, "flake": f"github:o/r/{SHA}", "checks": "pass",
            "hosts": [{"host": "black-pi", "drvPath": "/nix/store/d-black-pi.drv", "outPath": "/nix/store/o-black-pi"},
                      {"host": "msi-ms7758", "drvPath": "/nix/store/d-msi-ms7758.drv",
                       "outPath": "/nix/store/o-msi-ms7758"}]},
              f"a built sha: a manifest of every host's drvPath and outPath and the checks' result ({rc}, {err!r})")
        check(len(evals) == 3 and all(f"github:o/r/{SHA}#" in " ".join(c) for c in evals)
              and all("allow-import-from-derivation false" in " ".join(c) for c in evals),
              f"every evaluation is of the immutable github:<repo>/<sha>, with import-from-derivation off ({evals})")
        builds = [c for c in calls if c[0] == "build" and "--out-link" not in c]
        check(len(builds) == 1 and builds[0][-2:] == ["/nix/store/d-black-pi.drv^*", "/nix/store/d-msi-ms7758.drv^*"],
              f"every toplevel in one nix build, started together ({builds})")
        check(all(os.readlink(state / SHA / h) == f"/nix/store/o-{h}" for h in ("black-pi", "msi-ms7758")),
              "one out-link per host's toplevel: the week's GC roots")
        check(not (state / OLD).exists() and (state / "notes").exists(),
              "the other shas' roots are dropped, nothing else in the state directory")
        check(["flake", "check", "--keep-going", "--print-build-logs", f"github:o/r/{SHA}"] in calls,
              "the flake checks run at the same sha")

        rc, err, calls = run(SHA, FAKE_BUILD_RC="1")
        check(rc == 0 and calls == [], f"a rerun on a sha with a manifest calls no nix and repeats its pass ({rc}, {calls})")

        rc, err, calls = run(OLD, FAKE_CHECK_RC="1")
        failed = json.loads((state / OLD / "manifest.json").read_text())
        check(rc == 1 and failed["checks"] == "fail" and (state / OLD / "black-pi").is_symlink(),
              f"red checks: the manifest records them, the roots stay, exit 1 ({rc})")
        rc, err, calls = run(OLD)
        check(rc == 1 and calls == [], f"a rerun on a red sha calls no nix and repeats its failure ({rc}, {calls})")

        state = t / "pulled"
        state.mkdir()
        (state / SHA).mkdir()
        cache = ["pull", "--from", "http://192.0.2.1:5000"]
        rc, err, calls = run(OLD, *cache, FAKE_COPY_RC="1")
        check(rc == 1 and not (state / OLD / "manifest.json").exists() and (state / SHA).exists(),
              f"a copy that fails (the cache lacks a path this evaluation names): exit 1, no manifest ({rc}, {err!r})")
        rc, err, calls = run(OLD, *cache)
        pulled = json.loads((state / OLD / "manifest.json").read_text())
        check(rc == 0 and ["copy", "--from", "http://192.0.2.1:5000", "/nix/store/o-black-pi",
                           "/nix/store/o-msi-ms7758"] in calls
              and all("allow-import-from-derivation false" in " ".join(c) for c in calls if c[0] == "eval")
              and not any(c[0] == "build" and "--out-link" not in c for c in calls),
              f"pull evaluates here with import-from-derivation off and copies exactly those outPaths, builds nothing "
              f"({rc}, {calls})")
        check(pulled["from"] == "http://192.0.2.1:5000" and [h["outPath"] for h in pulled["hosts"]]
              == ["/nix/store/o-black-pi", "/nix/store/o-msi-ms7758"]
              and all(os.readlink(state / OLD / h) == f"/nix/store/o-{h}" for h in ("black-pi", "msi-ms7758"))
              and not (state / SHA).exists(),
              "pull records the cache and the paths, roots each, drops the other shas' roots")
        rc, err, calls = run(OLD, *cache, FAKE_COPY_RC="1")
        check(rc == 0 and calls == [], f"a rerun of pull on a sha with a manifest calls no nix ({rc}, {calls})")
    finish()


if __name__ == "__main__":
    main()
