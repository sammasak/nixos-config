#!/usr/bin/env bash
set -uo pipefail
limit_kb=${1:-3500000}
cd "$(git rev-parse --show-toplevel)" || exit 2
checks=$(nix eval --json .#checks.x86_64-linux --apply 'c: builtins.filter (n: builtins.substring 0 14 n == "artex-rendered") (builtins.attrNames c)' | tr -d '[]"' | tr ',' ' ')
if [ -z "$checks" ]; then
  echo "test-artex-rendered-rss: no artex-rendered check listed" >&2
  exit 1
fi
status=0
for c in $checks; do
  out=$(timeout 3600 time -f 'rss %M' nix eval --no-eval-cache --raw ".#checks.x86_64-linux.$c.drvPath" 2>&1 >/dev/null)
  rc=$?
  kb=$(sed -n 's/^rss \([0-9][0-9]*\)$/\1/p' <<<"$out" | tail -n1)
  if [ "$rc" -ne 0 ] || [ -z "$kb" ]; then
    echo "test-artex-rendered-rss: $c: eval exit $rc, no reading" >&2
    tail -n5 <<<"$out" >&2
    status=1
  elif [ "$kb" -gt "$limit_kb" ]; then
    echo "test-artex-rendered-rss: $c evaluates at $kb KiB RSS, over $limit_kb" >&2
    status=1
  else
    echo "test-artex-rendered-rss: $c $kb KiB"
  fi
done
exit $status
