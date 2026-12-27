#!/usr/bin/env bash
set -euo pipefail
limit_kb=${1:-3500000}
checks=$(nix eval --json .#checks.x86_64-linux --apply 'c: builtins.filter (n: builtins.substring 0 14 n == "artex-rendered") (builtins.attrNames c)' | tr -d '[]"' | tr ',' ' ')
status=0
for c in $checks; do
  kb=$(command time -f %M nix eval --no-eval-cache --raw ".#checks.x86_64-linux.$c.drvPath" 2>&1 >/dev/null | tail -n1)
  if [ "$kb" -gt "$limit_kb" ]; then
    echo "test-artex-rendered-rss: $c evaluates at $kb KiB RSS, over $limit_kb" >&2
    status=1
  else
    echo "test-artex-rendered-rss: $c $kb KiB"
  fi
done
exit $status
