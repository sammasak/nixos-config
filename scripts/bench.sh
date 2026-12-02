#!/usr/bin/env bash
# Usage:
#   ./scripts/bench.sh parity [BASE]  # fail if any host's toplevel drvPath, deploy
#                                     # node or deploy setting outside nodes moved
#                                     # since BASE, or a host or node was added or
#                                     # removed
set -euo pipefail

cd "$(dirname "$0")/.."

# Attribute names of $2 in flake $1, one per line; evaluates no host config.
attr_names() {
  nix eval --json "$1#$2" --apply builtins.attrNames --option eval-cache false | jq -r '.[]' || {
    echo "parity: listing $2 in $1 failed" >&2
    exit 1
  }
}

# toplevel drvPath of host $2 in flake $1; a failed eval aborts the script.
toplevel_drv() {
  local drv
  drv=$(nix eval --raw "$1#nixosConfigurations.$2.config.system.build.toplevel.drvPath" \
    --option eval-cache false) || {
    echo "parity: evaluating $2 in $1 failed" >&2
    exit 1
  }
  printf '%s\n' "$drv"
}

# deploy node $2 in flake $1 as sorted JSON, each profile path as its drvPath.
node_json() {
  local json
  json=$(nix eval --json "$1#deploy.nodes.$2" --option eval-cache false \
    --apply 'n: n // { profiles = builtins.mapAttrs (_: p: p // { path = p.path.drvPath; }) n.profiles; }' \
    | jq -cS .) || {
    echo "parity: evaluating deploy node $2 in $1 failed" >&2
    exit 1
  }
  printf '%s\n' "$json"
}

# deploy minus nodes (sshUser, magicRollback, ...) in flake $1 as sorted JSON.
deploy_settings() {
  local json
  json=$(nix eval --json "$1#deploy" --option eval-cache false \
    --apply 'd: removeAttrs d [ "nodes" ]' | jq -cS .) || {
    echo "parity: evaluating deploy settings in $1 failed" >&2
    exit 1
  }
  printf '%s\n' "$json"
}

# 0 if line $2 is in the newline-separated list $1.
has() { grep -qxF -- "$2" <<<"$1"; }

# 0 if $3 is in both the base list $1 and the tree list $2, else print why not.
# $4 prefixes the name ("node " for deploy nodes).
on_both() {
  if ! has "$1" "$3"; then
    echo "ADDED  $4$3"
  elif ! has "$2" "$3"; then
    echo "REMOVED  $4$3"
  else
    return 0
  fi
  return 1
}

# BASE (default: merge base with origin/main) is read straight from git, the
# working tree as nix sees it: tracked files with uncommitted edits, no
# untracked files. Hosts and nodes are the union of both sides; one present on
# one side only is ADDED or REMOVED and never evaluated. One evaluation at a
# time keeps peak memory to one host.
cmd_parity() {
  local base rev baseref want got untracked rc=0
  base=${1:-$(git merge-base HEAD origin/main)}
  rev=$(git rev-parse --verify --quiet "$base^{commit}") || {
    echo "parity: '$base' is not a commit" >&2
    exit 1
  }
  if [ "$rev" = "$(git rev-parse HEAD)" ] && [ -z "$(git status --porcelain --untracked-files=no)" ]; then
    echo "HEAD is the base (${rev:0:12}) and no tracked file is modified: nothing to compare."
    return 0
  fi
  echo "Comparing base ${rev:0:12} with the working tree (tracked files incl. uncommitted edits; untracked files are not seen)"
  untracked=$(git ls-files --others --exclude-standard -- '*.nix')
  if [ -n "$untracked" ]; then
    echo "parity: untracked .nix files are invisible to the tree side; git add them first:" >&2
    printf '%s\n' "$untracked" | sed 's/^/    /' >&2
  fi
  baseref="git+file://$PWD?rev=$rev"
  local base_hosts tree_hosts base_nodes tree_nodes hosts names
  base_hosts=$(attr_names "$baseref" nixosConfigurations)
  tree_hosts=$(attr_names . nixosConfigurations)
  base_nodes=$(attr_names "$baseref" deploy.nodes)
  tree_nodes=$(attr_names . deploy.nodes)
  mapfile -t hosts < <(sort -u <<<"$base_hosts"$'\n'"$tree_hosts" | grep .)
  mapfile -t names < <(sort -u <<<"$base_hosts"$'\n'"$tree_hosts"$'\n'"$base_nodes"$'\n'"$tree_nodes" | grep .)
  [ "${#hosts[@]}" -gt 0 ] || { echo "parity: no nixosConfigurations found" >&2; exit 1; }
  for host in "${hosts[@]}"; do
    on_both "$base_hosts" "$tree_hosts" "$host" "" || { rc=1; continue; }
    want=$(toplevel_drv "$baseref" "$host")
    got=$(toplevel_drv . "$host")
    if [ "$want" = "$got" ]; then
      echo "same   $host  $got"
    else
      echo "MOVED  $host"
      echo "    base: $want"
      echo "    tree: $got"
      rc=1
    fi
  done
  for node in "${names[@]}"; do
    if ! has "$base_nodes" "$node" && ! has "$tree_nodes" "$node"; then
      echo "none   node $node  (no deploy node on either side)"
      continue
    fi
    on_both "$base_nodes" "$tree_nodes" "$node" "node " || { rc=1; continue; }
    want=$(node_json "$baseref" "$node")
    got=$(node_json . "$node")
    if [ "$want" = "$got" ]; then
      echo "same   node $node  $(jq -r '.profiles.system.path' <<<"$got")"
    else
      echo "MOVED  node $node"
      echo "    base: $want"
      echo "    tree: $got"
      rc=1
    fi
  done
  want=$(deploy_settings "$baseref")
  got=$(deploy_settings .)
  if [ "$want" = "$got" ]; then
    echo "same   deploy-settings  $got"
  else
    echo "MOVED  deploy-settings"
    echo "    base: $want"
    echo "    tree: $got"
    rc=1
  fi
  if [ "$rc" -ne 0 ]; then
    echo ""
    echo "Parity broken. Comments outside nix strings cannot change a derivation,"
    echo "so an unexpected break means an edit landed inside a string or heredoc."
  fi
  return "$rc"
}

case "${1:-}" in
  parity) cmd_parity "${2:-}" ;;
  *)
    echo "usage: $0 parity [BASE]" >&2
    exit 2
    ;;
esac
