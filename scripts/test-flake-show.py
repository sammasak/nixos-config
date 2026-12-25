"""devenv.nix flakeShow (the push eval's and the flake check's flake show, one nix process per check through
scripts/flake-show-shard.nix) against `nix flake show --json --all-systems` itself, with the real nix, on throwaway
flakes: their JSON must be equal, for odd check names (a space, a quote and `${`, a newline, UTF-8), a system with no
checks beside a second system's, a check that is no derivation, more checks than a batch holds, a check shown alone, no checks output at all. Seeded: a check that fails to evaluate fails both.
The light lane is not taken (WORK_LOCKS_HELD=1): these flakes are tiny, and scripts/test-qa-push.py tests the lane.

Usage: test-flake-show.py FLAKE_SHOW_EXE"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

failed = 0


def check(ok, what):
    global failed
    print(("PASS: " if ok else "FAIL (scripts/test-flake-show.py): ") + what)
    failed += not ok


DRV = 'd = n: derivation { name = "d"; system = "x86_64-linux"; builder = "/bin/sh"; meta.description = n; };'
FLAKES = {
    "odd names, an empty system": '{ "a b" = d "space"; "q\\"\\${x}" = d "quote"; "n\\nl" = d "newline"; "é" = d "utf8"; plain = d "plain"; }',
    "a check that is no derivation": "{ bad = 3; ok = d \"ok\"; }",
    "more checks than one batch holds": "{ " + " ".join(f'c{i} = d "c{i}";' for i in range(11)) + " }",
    "a check shown alone beside a batch": '{ rf-lab-boundary-off = d "alone"; "llm-gateway-asus" = d "alone2"; ok = d "ok"; }',
    "no checks output": None,
    "seeded: a check that throws": '{ boom = throw "boom"; ok = d "ok"; }',
}

exe = sys.argv[1]
env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", WORK_LOCKS_HELD="1")
for what, checks in FLAKES.items():
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        outputs = "packages.x86_64-linux.default = d \"pkg\";"
        if checks is not None:
            outputs += f" checks.x86_64-linux = {checks}; checks.aarch64-linux = {{ pi = d \"pi\"; }}; checks.riscv64-linux = {{ }};"
        (root / "flake.nix").write_text(f"{{ outputs = _: let {DRV} in {{ {outputs} }}; }}\n")
        subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True)
        subprocess.run(["git", "add", "flake.nix"], cwd=root, env=env, check=True)
        plain = subprocess.run(["nix", "flake", "show", "--json", "--all-systems", "--no-write-lock-file"], cwd=root, env=env,
                               capture_output=True, text=True)
        sharded = subprocess.run([exe], cwd=root, env=env, capture_output=True, text=True)
        if what.startswith("seeded"):
            check(plain.returncode != 0 and sharded.returncode != 0
                  and 'nixos-flake-show: the flake show of {"system":"x86_64-linux","names":["boom"]} exited 1' in sharded.stderr,
                  f"{what}: both fail, the sharded one naming it ({plain.returncode}, {sharded.returncode}, {sharded.stderr[-300:]!r})")
            continue
        same = plain.returncode == 0 and sharded.returncode == 0 and json.loads(plain.stdout) == json.loads(sharded.stdout)
        check(same, f"{what}: the sharded JSON equals nix flake show's ({plain.returncode}, {sharded.returncode}, "
                    f"{sharded.stdout[:300]!r}, {sharded.stderr[-300:]!r})")
sys.exit(1 if failed else 0)
