"""A failing deploy-due check shows its FAIL lines in the build log (#1673): the check is built with its test swapped
for one that prints a FAIL line and exits 1, and the build must fail with that line in its -L log.
Run from the repository root: python3 -I scripts/test_deploy_due_log.py"""

import os
import subprocess
import sys

LINE = "FAIL (seeded): deploy-due-log"
EXPR = r"""let
  c = (builtins.getFlake (toString ./.)).checks.x86_64-linux.deploy-due;
  test = builtins.head (builtins.match ".*(/nix/store/[a-z0-9]+-test-deploy-due.py).*" c.buildCommand);
  seeded = builtins.toFile "seeded-test.py" "print(\"%s\")\nraise SystemExit(1)\n";
in c.overrideAttrs (o: { buildCommand = builtins.replaceStrings [ test ] [ "${seeded}" ] o.buildCommand; })""" % LINE

build = subprocess.run(
    ["nix", "build", "--impure", "--no-link", "-L", "--expr", EXPR],
    capture_output=True,
    text=True,
    env={**os.environ, "GC_MAXIMUM_HEAP_SIZE": "3000M"},
)
log = build.stdout + build.stderr
fails = 0
if build.returncode != 0:
    print("PASS: the seeded check fails")
else:
    print("FAIL: the seeded check built green")
    fails += 1
if LINE in log:
    print("PASS: the FAIL line is in the build log")
else:
    print("FAIL: the FAIL line is missing from the build log")
    print("\n".join(log.splitlines()[-20:]))
    fails += 1
sys.exit(1 if fails else 0)
