#!/usr/bin/env bash
# The Comment Policy's never-allowed shapes in .nix and .sh, then repo paths that name no tracked file
# (scripts/path-pointers.awk). Comment counts are scripts/lint_ratchet.py's.
# The shapes are a textual grep, so a `#` line inside a `''` string (a waybar CSS block) is judged as a comment.
set -euo pipefail

cd "$(dirname "$0")/.."

fail=0
report() {
  fail=1
  printf '%s\n' "$1" >&2
}

# With arguments, only those files (relative to the repo root), read as Nix: the lint's own fixtures.
if [ "$#" -gt 0 ]; then
  NIXFILES=("$@")
  SHFILES=()
  PYFILES=()
  DOCS=()
else
  mapfile -d '' NIXFILES < <(git ls-files -z '*.nix')
  mapfile -d '' SHFILES < <(git ls-files -z '*.sh')
  mapfile -d '' PYFILES < <(git ls-files -z '*.py')
  mapfile -d '' DOCS < <(git ls-files -z '*.md' ':!docs/records/*')
fi

# One `file:line:text` stream for every comment line. -H because grep drops the
# filename prefix when handed a single file, and the report would lose it.
COMMENTS=$(grep -HnE '^[[:space:]]*#' "${NIXFILES[@]}" "${SHFILES[@]}" || true)

# `See vault: <path>.md` is the policy's sanctioned pointer and its filename
# legitimately carries a date or an incident-report word that the rules below
# ban. Collapse the PATH ONLY, so a pointer cannot launder a dated narrative
# that shares its line.
PROSE=$(printf '%s\n' "$COMMENTS" | sed -E 's#See vault:[[:space:]]*[^[:space:]]*#See vault:#g')

rule() {
  local name=$1 stream=$2 pattern=$3 exempt=${4:-}
  local hits
  hits=$(printf '%s\n' "$stream" | { grep -iE "$pattern" || true; })
  if [ -n "$exempt" ]; then
    hits=$(printf '%s\n' "$hits" | { grep -ivE "$exempt" || true; })
  fi
  while IFS= read -r line; do
    if [ -n "$line" ]; then report "$name: $line"; fi
  done <<<"$hits"
}

rule decision-log "$PROSE" 'DECISION[ :(]'
rule incident-history "$PROSE" 'postmortem|post-mortem'
rule undo-instructions "$PROSE" 'to restore|to revert|re-enable (it|this|by)|revert with'
# `rollback: <bool>` says how to undo a switch, which git log owns; `rollback: docs/x.md` is a pointer and stays
rule rollback-instructions "$PROSE" '\brollback: (false|true)'
# A revisit trigger's date is a consequence, a URL (reported as <url>) or a version (unstable-2026-07-17) a link
# or a pin: as scripts/lint_ratchet.py's history rule, only a standalone date elsewhere is history.
rule bare-date "$(sed -E 's#[a-z][a-z0-9+.-]*://[^[:space:]]*#<url>#g' <<<"$PROSE")" '(^|[^[:alnum:]/._-])[0-9]{4}-[0-9]{2}-[0-9]{2}($|[^[:alnum:]/_-])' 'revisit'
# A trailing `;`, `{`, `[` or `(` is what separates a commented-out binding from
# prose that merely mentions `foo = bar`.
rule commented-out-binding "$COMMENTS" "^[^:]*:[0-9]+:[[:space:]]*#[[:space:]]*[a-zA-Z_][a-zA-Z0-9._'-]*[[:space:]]*=.*[;{[(][[:space:]]*$"

tracked=$(mktemp)
trap 'rm -f "$tracked"' EXIT
git ls-files >"$tracked"
pointers=$(
  {
    grep -HnE '/[A-Za-z0-9_.@+-]+\.[a-z]' "${NIXFILES[@]}" "${DOCS[@]}" || true
    if [ "$#" -eq 0 ]; then grep -HnE '^[[:space:]]*#.*/' "${SHFILES[@]}" "${PYFILES[@]}" || true; fi
  } | gawk -v tracked="$tracked" -v allowed=scripts/path-pointers.allow -f scripts/path-pointers.awk
)
while IFS= read -r line; do
  if [ -n "$line" ]; then report "$line"; fi
done <<<"$pointers"

if [ "$fail" -ne 0 ]; then
  echo "" >&2
  echo "Comment Policy violations above. The policy is in CLAUDE.md; long" >&2
  echo "rationale goes to the knowledge vault and the code keeps one pointer." >&2
  exit 1
fi

echo "comment lint: ${#NIXFILES[@]} .nix + ${#SHFILES[@]} .sh files clean (no forbidden shapes, every path pointer resolves)"
