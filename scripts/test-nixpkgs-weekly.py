"""pkgs/nixpkgs-weekly on a fake nix: a sha that is not 40 hex runs nothing; every evaluation is of github:<repo>/<sha>
with import-from-derivation as nix's default allows (stylix's base16 needs it, as in deploy-rs and the gate), never
turned off; a toplevel that does not build leaves no manifest; a built sha gets a manifest of
each host's drvPath and outPath and the checks' result, one out-link per host, and drops the other shas' roots; a
rerun on a sha with a manifest calls no nix; red flake checks (IFD allowed there too) write no manifest,
so a rerun checks again; window runs inside OnCalendar WAKE to OFF only, by systemd-analyze, and refuses an unparsable
answer; pull evaluates the same way, copies exactly those outPaths from the cache, roots and records them, and a copy
that fails leaves no manifest.
The fake nix answers a toplevel's evaluation only from real `nix eval --json --apply` output of the same expression
(scripts/fixtures/nixpkgs-weekly-toplevel/eval.json, captured with Nix 2.35.6 on acer from the flake.nix beside it),
and fails on any --apply it has no capture of: Nix serializes an attrset with an outPath attribute as that string, which
a hand-written fake returning an object hid.
Run: python3 scripts/test-nixpkgs-weekly.py NIXPKGS_WEEKLY scripts/fixtures/nixpkgs-weekly-toplevel/eval.json"""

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
    real = json.load(open(os.environ["FAKE_EVALS"]))
    if target.endswith("#nixosConfigurations"):
        sys.stdout.write(real["hosts"])
    else:
        host = target.split("#nixosConfigurations.")[1].split(".")[0]
        apply = args[args.index("--apply") + 1]
        got = [c["stdout"] for c in real["captures"] if c["host"] == host and c["apply"] == apply]
        if not got:
            print(f"no real nix eval capture of --apply {apply!r}: capture it (scripts/fixtures/nixpkgs-weekly-toplevel)",
                  file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(got[0])
elif args[0] == "build" and "--out-link" in args:
    link = args[args.index("--out-link") + 1]
    if os.path.islink(link):
        os.remove(link)
    os.symlink("/nix/store/o-" + os.path.basename(link), link)
elif args[0] == "build":
    sys.exit(int(os.environ.get("FAKE_BUILD_RC", "0")))
elif args[0] == "copy":
    sys.exit(int(os.environ.get("FAKE_COPY_RC", "0")))
elif args[:2] == ["flake", "check"]:
    sys.exit(int(os.environ.get("FAKE_CHECK_RC", "0")))
'''
ANALYZE = r'''import os, sys
spec = sys.argv[-1]
at = os.environ["FAKE_OFF" if spec.endswith("21:00") else "FAKE_WAKE"]
print(f"  Original form: {spec}\nNormalized form: {spec}:00\n    Next elapse: Thu {at} CET\n       (in UTC): Thu {at} UTC")
'''


def main():
    exe, evals = sys.argv[1], sys.argv[2]
    real = json.load(open(evals))
    parsed = [(c["host"], json.loads(c["stdout"])) for c in real["captures"]]
    paths = {h: (v["drv"], v["out"]) for h, v in parsed if isinstance(v, dict)}
    check(sorted(paths) == ["black-pi", "msi-ms7758"] and all(d.endswith(".drv") and not o.endswith(".drv")
                                                             for d, o in paths.values()),
          f"the real capture ({real['nix']}) gives each host's drv and out ({paths})")
    check(any(isinstance(v, str) for _, v in parsed) and real["captures"][0]["apply"].count("outPath =") == 1,
          "the trap, as real nix answers it: an attrset with an outPath attribute is serialized as that string, so its "
          "drvPath is lost (msi, 17 Dec: string indices must be integers)")
    with tempfile.TemporaryDirectory() as tmp:
        t = pathlib.Path(tmp)
        bins = t / "bin"
        bins.mkdir()
        (bins / "nix").write_text(f"#!{sys.executable}\n{FAKE}")
        (bins / "nix").chmod(0o755)
        (bins / "systemd-analyze").write_text(f"#!{sys.executable}\n{ANALYZE}")
        (bins / "systemd-analyze").chmod(0o755)
        state, log = t / "state", t / "log"
        state.mkdir()
        (state / OLD).mkdir()
        (state / OLD / "msi-ms7758").symlink_to("/nix/store/o-old")
        (state / "notes").write_text("kept")
        env = {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_LOG": str(log), "FAKE_EVALS": evals}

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
            "hosts": [{"host": h, "drvPath": paths[h][0], "outPath": paths[h][1]} for h in ("black-pi", "msi-ms7758")]},
              f"a built sha: a manifest of every host's drvPath and outPath and the checks' result ({rc}, {err!r})")
        check(len(evals) == 3 and all(f"github:o/r/{SHA}#" in " ".join(c) for c in evals)
              and not any("allow-import-from-derivation" in " ".join(c) for c in evals),
              f"every evaluation is of the immutable github:<repo>/<sha>, IFD left allowed ({evals})")
        builds = [c for c in calls if c[0] == "build" and "--out-link" not in c]
        check(len(builds) == 1 and builds[0][-2:] == [paths["black-pi"][0] + "^*", paths["msi-ms7758"][0] + "^*"],
              f"every toplevel in one nix build, started together ({builds})")
        check(all(os.readlink(state / SHA / h) == f"/nix/store/o-{h}" for h in ("black-pi", "msi-ms7758")),
              "one out-link per host's toplevel: the week's GC roots")
        check(not (state / OLD).exists() and (state / "notes").exists(),
              "the other shas' roots are dropped, nothing else in the state directory")
        check(["flake", "check", "--keep-going", "--print-build-logs", f"github:o/r/{SHA}"] in calls,
              "the flake checks run at the same sha, IFD left allowed")

        rc, err, calls = run(SHA, FAKE_BUILD_RC="1")
        check(rc == 0 and calls == [], f"a rerun on a sha with a manifest calls no nix and repeats its pass ({rc}, {calls})")

        rc, err, calls = run(OLD, FAKE_CHECK_RC="1")
        check(rc == 1 and not (state / OLD / "manifest.json").exists() and (state / OLD / "black-pi").is_symlink()
              and (state / SHA / "manifest.json").exists(),
              f"red checks: no manifest, the roots stay, last week's sha kept, exit 1 ({rc}, {err!r})")
        rc, err, calls = run(OLD)
        check(rc == 0 and any(c[:2] == ["flake", "check"] for c in calls)
              and (state / OLD / "manifest.json").exists() and not (state / SHA).exists(),
              f"a rerun after red checks checks again, and a green one writes the manifest ({rc}, {calls})")

        def window(wake, off):
            r = subprocess.run([exe, "window", "Mon-Fri 08:30", "Mon-Fri 21:00"],
                               env={**env, "FAKE_WAKE": wake, "FAKE_OFF": off}, capture_output=True, text=True)
            return r.returncode, r.stderr
        rc, err = window("2026-12-18 07:30:00", "2026-12-17 20:00:00")
        check(rc == 0 and err == "", f"inside the window (off comes before the next wake): runs ({rc}, {err!r})")
        rc, err = window("2026-12-18 07:30:00", "2026-12-18 20:00:00")
        check(rc == 1 and "outside the power window Mon-Fri 08:30 to Mon-Fri 21:00" in err,
              f"outside the window (the next wake comes first): skipped ({rc}, {err!r})")
        rc, err = window("garbage", "2026-12-17 20:00:00")
        check(rc == 1 and "skipped" in err, f"an unparsable systemd-analyze answer is not a pass ({rc}, {err!r})")

        state = t / "pulled"
        state.mkdir()
        (state / SHA).mkdir()
        cache = ["pull", "--from", "http://192.0.2.1:5000"]
        rc, err, calls = run(OLD, *cache, FAKE_COPY_RC="1")
        check(rc == 1 and not (state / OLD / "manifest.json").exists() and (state / SHA).exists(),
              f"a copy that fails (the cache lacks a path this evaluation names): exit 1, no manifest ({rc}, {err!r})")
        rc, err, calls = run(OLD, *cache)
        pulled = json.loads((state / OLD / "manifest.json").read_text())
        check(rc == 0 and ["copy", "--from", "http://192.0.2.1:5000", paths["black-pi"][1],
                           paths["msi-ms7758"][1]] in calls
              and not any("allow-import-from-derivation" in " ".join(c) for c in calls)
              and not any(c[0] == "build" and "--out-link" not in c for c in calls),
              f"pull evaluates here, IFD allowed, and copies exactly those outPaths, builds nothing "
              f"({rc}, {calls})")
        check(pulled["from"] == "http://192.0.2.1:5000" and [h["outPath"] for h in pulled["hosts"]]
              == [paths["black-pi"][1], paths["msi-ms7758"][1]]
              and all(os.readlink(state / OLD / h) == f"/nix/store/o-{h}" for h in ("black-pi", "msi-ms7758"))
              and not (state / SHA).exists(),
              "pull records the cache and the paths, roots each, drops the other shas' roots")
        rc, err, calls = run(OLD, *cache, FAKE_COPY_RC="1")
        check(rc == 0 and calls == [], f"a rerun of pull on a sha with a manifest calls no nix ({rc}, {calls})")
    finish()


if __name__ == "__main__":
    main()
