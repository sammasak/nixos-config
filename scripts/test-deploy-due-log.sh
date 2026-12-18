#!/usr/bin/env bash
set -uo pipefail
# shellcheck disable=SC2016
expr='let
  c = (builtins.getFlake (toString ./.)).checks.x86_64-linux.deploy-due;
  test = builtins.head (builtins.match ".*(/nix/store/[a-z0-9]+-test-deploy-due.py).*" c.buildCommand);
  seeded = builtins.toFile "seeded-test.py" "print(\"FAIL (seeded): deploy-due-log\")\nraise SystemExit(1)\n";
in c.overrideAttrs (o: { buildCommand = builtins.replaceStrings [ test ] [ "${seeded}" ] o.buildCommand; })'
log=$(nix build --impure --no-link -L --expr "$expr" 2>&1)
rc=$?
fail=0
if [ "$rc" -ne 0 ]; then echo "PASS: the seeded check fails"; else echo "FAIL: the seeded check built green"; fail=1; fi
if grep -q 'FAIL (seeded): deploy-due-log' <<<"$log"; then
  echo "PASS: the FAIL line is in the build log"
else
  echo "FAIL: the FAIL line is missing from the build log"; printf '%s\n' "$log" | tail -20; fail=1
fi
exit "$fail"
