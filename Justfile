set shell := ["bash", "-euo", "pipefail", "-c"]

# nh selects by nixosConfigurations attribute, and lenovo's attribute is not its
# hostname, so the default cannot just be the hostname. `uname -n` rather than
# `hostname`: the latter arrives via nettools, which nothing here declares.
host := if `uname -n` == "lenovo-21CB001PMX" { "lenovo" } else { `uname -n` }
# The flake-pinned deploy-rs, so the recipes work outside the devenv shell.
deploy-rs := "nix run --inputs-from . deploy-rs --"
# The memory cap for heavy local work on lenovo: 7G, no swap.
memcap := "-p MemoryMax=7G -p MemorySwapMax=0"
# dry-activate's evaluations: a system unit as this user in the nix-daemon's slice, outside user.slice, whose cap the
# sessions share, with the deploy units' caps and lane (modules/homelab/deploy-units.nix)
in-slice := 'flock -w 3600 "${DEPLOY_LANE:-/run/deploy/lane.lock}" sudo systemd-run --quiet --uid="$(id -un)" --slice=system-nixwork.slice --pipe --wait --collect --expand-environment=no -p MemoryMax=6G -p MemorySwapMax=0 -p OOMScoreAdjust=-500 --working-directory="$PWD" --setenv=PATH="$PATH" --setenv=SSH_AUTH_SOCK="${SSH_AUTH_SOCK:-}" --setenv=XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-}" --setenv=NIX_SSHOPTS="${NIX_SSHOPTS:-}" --'

# ── Build & Deploy ────────────────────────────────────────────────────

# --install-bootloader re-runs bootctl install every switch, syncing the ESP's
# systemd-boot binary to the running generation. nh's inline diff is dropped
# here; preview first with `just diff`. --sudo evaluates and builds as the user,
# whose SSH key fetches the private git+ssh inputs; only activation runs as root.
switch HOST=host:
    nixos-rebuild switch --sudo --flake .#{{HOST}} --install-bootloader

# Update one flake input (default: the Claude skills repo); pair with `just switch`
bump input='skills':
    nix flake update {{input}}

# Build this host's configuration without activating it
build HOST=host:
    nh os build . -H {{HOST}}

# Build and print the package diff against the running system
diff HOST=host:
    nh os build . -H {{HOST}} --diff always

# Report-only nix-audit comparison of HOST's running system and its candidate
# (built, not activated). Always exits 0; never call it from switch, deploy or CI.
audit-candidate HOST=host TARGET=(if HOST == host { "local" } else { HOST }):
    scripts/nix-audit-candidate.sh {{HOST}} {{TARGET}}

# Deploy to HOST now, from lenovo (acer main's head, every other host acer's last good sha): start its deploy-HOST.service (modules/homelab/deploy-units.nix)
# and wait for it. The unit is the timer's run: the same conditions, lane, caps, check and record. A host that is down,
# already on that sha, not behind acer's, or behind a failed acer canary is a condition skip (exit 0, the reason in `journalctl -u
# deploy-HOST`); a failed deploy fails the unit, which pages. It never deploys this checkout.
[doc("Deploy main (acer) or acer's last good sha (the others) to HOST now through its deploy-HOST.service, and wait for its result")]
deploy HOST:
    @python3 -I {{quote(justfile_directory() / "scripts/hosts-table.py")}} check {{quote(HOST)}}
    sudo systemctl start --wait deploy-{{HOST}}.service

# What `just deploy HOST` would do, without activating it: deploy-rs's
# --dry-activate runs `switch-to-configuration dry-activate` from the store
# path (no profile change, no confirmation wait, so none of magic rollback's
# paths), then the closure diff against the running system. One flag on the
# exact deploy path: same node list, ssh options and build placement; `just
# diff` only sees lenovo. deploy-rs ignores the dry activation's exit status
# ("Completed dry-activate!" proves nothing), so the recipe runs the same
# switch-to-configuration dry-activate once more over ssh, quiet unless it fails,
# and exits non-zero if it does (scripts/test-deploy-recipes.py). Not side effect
# free: the full build runs where a deploy builds (acer on itself, lenovo
# in nix-daemon, black-pi on msi through it), the closure stays on the
# target without a GC root, and root runs the pre-switch checks and the dry
# activation scripts twice, through the same deploy-user sudo as a deploy. Not a
# guarantee: nothing is started, so a unit that would fail is not shown, and
# units an activation script restarts are only partly predicted.
[doc("Show the units a deploy of HOST would stop, restart, reload or start, and its closure diff")]
dry-activate HOST:
    @python3 -I {{quote(justfile_directory() / "scripts/hosts-table.py")}} check {{quote(HOST)}}
    {{in-slice}} {{deploy-rs}} .#{{HOST}} --skip-checks --dry-activate
    exec </dev/null; top=$({{in-slice}} nix eval --raw .#nixosConfigurations.{{HOST}}.config.system.build.toplevel.outPath); \
      target=$(nix eval --raw .#deploy.nodes.{{HOST}}.hostname); \
      rc=0; out=$(ssh -o StrictHostKeyChecking=yes "deploy@$target" sudo "$top/bin/switch-to-configuration" dry-activate 2>&1) || rc=$?; \
      diff=0; ssh -o StrictHostKeyChecking=yes "deploy@$target" nix store diff-closures /run/current-system "$top" || diff=$?; \
      [ "$rc" -eq 0 ] || { printf '%s\n' "$out" >&2; echo "dry-activate: the dry activation of {{HOST}} failed (exit $rc), output above" >&2; exit 1; }; \
      [ "$diff" -eq 0 ] || { echo "dry-activate: the closure diff on {{HOST}} failed (exit $diff)" >&2; exit 1; }

# Boot the runtime-host role in QEMU (tests/runtime-host-role-vm.nix); BREAK=1
# runs the copy with Home Manager's activation broken, which must fail. The plain
# test is also a flake check the gate boots; this recipe is for BREAK=1 and reruns.
# A host-sized build: msi only, not lenovo (memory).
[doc("Build and run the runtime-host role VM test (msi only); BREAK=1 must fail")]
role-vm-test BREAK="":
    [ "$(uname -n)" = msi-ms7758 ] || { echo "role-vm-test: run it on msi-ms7758, not $(uname -n)" >&2; exit 1; }
    nix build -L --no-link .#checks.x86_64-linux.runtime-host-role-vm{{ if BREAK == "" { "" } else { ".broken" } }}

# ── Configuration Verification ────────────────────────────────────────

# QA gates live in devenv.nix as tasks; the git hooks run the same ones. The full gate runs on main only, on acer
# (flake-check.timer); before a merge, `just check-commit SHA NAME...` builds the named checks of a pushed commit.
lint-comments:
    devenv tasks run nixos:lint-comments

check-builder := env("CHECK_BUILDER", "acer-swift")

[doc("Copy the flake's inputs of the pushed commit SHA (40 hex) to CHECK_BUILDER (nix flake archive: its private git+ssh inputs by narHash, the builder has no GitHub key), build checks.x86_64-linux.NAME there and post one check/NAME commit status each")]
[positional-arguments]
check-commit SHA +NAMES:
    #!/usr/bin/env bash
    set -uo pipefail
    sha=$1; shift; rc=0; err=$(mktemp); trap 'rm -f "$err"' EXIT
    [[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "SHA must be a full 40-hex commit" >&2; exit 2; }
    for n in "$@"; do
      [[ $n =~ ^[A-Za-z0-9._-]+$ ]] || { echo "bad check name: $n" >&2; exit 2; }
    done
    if ! NIX_SSHOPTS="-o BatchMode=yes -o ConnectTimeout=5" nix flake archive --to "ssh-ng://deploy@{{check-builder}}" "github:sammasak/nixos-config/$sha" 2>"$err"; then
      cat "$err" >&2
      desc=$(grep -E '^error:' "$err" | tail -n1)
      for n in "$@"; do
        echo "check/$n: error"
        gh api "repos/sammasak/nixos-config/statuses/$sha" -f state=error -f context="check/$n" -f description="flake archive to {{check-builder}}: ${desc:0:110}" --silent
      done
      exit 1
    fi
    for n in "$@"; do
      out=$(ssh -o BatchMode=yes -o ConnectTimeout=5 deploy@{{check-builder}} "d=/var/cache/nix-check; { [ -d \$d ] && [ -O \$d ] && [ ! -L \$d ]; } || { d=/tmp/nix-check-cache; mkdir -m 700 -p \$d && [ -O \$d ] && [ ! -L \$d ]; } && XDG_CACHE_HOME=\$d nix build --no-link --print-out-paths github:sammasak/nixos-config/$sha#checks.x86_64-linux.$n" 2>"$err"); s=$?
      if [ $s -eq 0 ]; then
        state=success; desc=$(basename "$(tail -n1 <<<"$out")")
      else
        cat "$err" >&2
        state=failure; [ $s -eq 255 ] && state=error; rc=1
        desc=$(grep -E '^error:' "$err" | tail -n1); desc=${desc:-$(grep -v '^[[:space:]]*$' "$err" | tail -n1)}
      fi
      echo "check/$n: $state"
      gh api "repos/sammasak/nixos-config/statuses/$sha" -f state=$state -f context="check/$n" -f description="${desc:0:140}" --silent || rc=1
    done
    exit $rc

# ── Metrics ───────────────────────────────────────────────────────────

# One evaluation run in a transient user unit under a 7G memory cap, no swap.
capped := "systemd-run --user --wait --collect --pipe -q " + memcap + " --working-directory=" + quote(justfile_directory()) + " --setenv=HOME=" + quote(env_var("HOME")) + " --setenv=XDG_CACHE_HOME=" + quote(env_var_or_default("XDG_CACHE_HOME", env_var("HOME") + "/.cache"))

# This host's journal only; the scheduled full gate on main (acer's flake-check.timer) does not clear a line.
[doc("List commits pushed from this host without the full gate (result=owed records)")]
qa-owed:
    journalctl --no-pager -o short-iso -t platform-gate -g 'result=owed' || echo "no owed gate in this host's journal"

# scripts/bench.sh parity run from a worktree at HEAD: one host at a time, toplevels, deploy nodes and settings, under
# the heavy-work lock and the 7G cap.
[doc("Compare every host's toplevel (and deploy node) at BASE with HEAD's, one evaluation at a time; same/MOVED/ADDED/REMOVED per host, non-zero if any is not same; docs/flake-wiring.md")]
drv-parity BASE="origin/main" HEAD="HEAD":
    @[ "$(uname -n)" != lenovo-21CB001PMX ] || { echo "drv-parity: run it on acer or a pool slot, not lenovo" >&2; exit 2; }; \
      base=$(git rev-parse --verify {{quote(BASE + "^{commit}")}}) && head=$(git rev-parse --verify {{quote(HEAD + "^{commit}")}}) || exit 2; \
      behind=$(git rev-list --count "$head..$base"); \
      [ "$behind" = 0 ] || echo "drv-parity: HEAD lacks $behind commit(s) of BASE; compare with the merge base, $(git merge-base "$head" "$base")" >&2; \
      tree=$(mktemp -d) || exit 2; \
      git worktree add --quiet --detach "$tree" "$head" || { rmdir "$tree"; exit 2; }; \
      trap 'git worktree remove --force "$tree"' EXIT; \
      flock -o /run/work-locks/heavy-work.lock {{capped}} bash "$tree/scripts/bench.sh" parity "$base"

[doc("Print every host's toplevel drvPath at REF (default HEAD), one evaluation at a time, no toplevel built")]
drv-paths REF="HEAD":
    @[ "$(uname -n)" != lenovo-21CB001PMX ] || { echo "drv-paths: run it on acer or a pool slot, not lenovo" >&2; exit 2; }; \
      ref=$(git rev-parse --verify {{quote(REF + "^{commit}")}}) && tree=$(mktemp -d) || exit 2; \
      git worktree add --quiet --detach "$tree" "$ref" || { rmdir "$tree"; exit 2; }; \
      trap 'git worktree remove --force "$tree"' EXIT; \
      hosts=$(flock -o /run/work-locks/light-work.lock nix eval --raw "$tree#nixosConfigurations" --apply 'c: toString (builtins.attrNames c)') || exit 1; \
      for h in $hosts; do \
        drv=$(flock -o /run/work-locks/heavy-work.lock flock -o /run/work-locks/light-work.lock {{capped}} nix eval --raw "$tree#nixosConfigurations.$h.config.system.build.toplevel.drvPath") || exit 1; \
        echo "$h $drv"; done

# The lock decides, not a process name: the gate runs as nixos-qa (`pgrep 'nixos:qa'` misses it), a `flock -o` job
# under any name. The lock is per physical host, so a guest sees its host's jobs; a holder in another PID namespace
# is busy without a pid. The probe takes the lock non-blocking and drops it at once. Exit 0 busy, 1 free, 2 unknown.
[doc("Is a heavy job running on this host? Reads each heavy-work lane: exit 0 busy (and its holder), 1 free, 2 unknown")]
heavy-busy:
    @busy=0; \
      [ -e /run/work-locks/heavy-work.lock ] || { echo "heavy-busy: no /run/work-locks/heavy-work.lock on this host" >&2; exit 2; }; \
      for lock in /run/work-locks/heavy-work.lock /run/work-locks/heavy-work-[0-9]*.lock; do \
        [ -e "$lock" ] || continue; \
        rc=0; flock -n -E 75 -o "$lock" true || rc=$?; \
        if [ "$rc" -eq 0 ]; then echo "free: nothing holds $lock"; continue; fi; \
        [ "$rc" -eq 75 ] || { echo "heavy-busy: cannot probe $lock (flock exit $rc)" >&2; exit 2; }; \
        busy=1; \
        id=$(stat -c '%Hd %Ld %i' "$lock" | awk '{ printf "%02x:%02x:%s", $1, $2, $3 }'); \
        pids=$(awk -v id="$id" '$2 == "FLOCK" && $6 == id && $5 != 0 { print $5 }' /proc/locks | sort -u | paste -sd,); \
        if [ -z "$pids" ]; then echo "busy: $lock is held, by a pid not visible here (another PID namespace, or its locker exited)"; \
        else echo "busy: $lock is held by pid $pids:"; ps -o pid=,etime=,args= -p "$pids" || true; fi; \
      done; \
      [ "$busy" = 1 ] || exit 1

# The PR-plus-main proof a merge comment pastes (#1863), on a build host, never lenovo: a fresh clone, the PRs merged
# onto origin/main in order, the checks once on the final tree under the heavy-work lock; a conflict exits 8.
# `just prove-pr herman 132 133`, or `just prove-pr nixos-config 1845` (a build, unless already built, of the one check each edited test
# file maps to, then nixos:push-eval, then the rest, stopping at the first failure, an unmapped one named; add `--check 'nix build ...'` for more). `just prove-pr nixos-config --pin 1895` prints a pin bump's
# rule 2 merge comment instead (#1899) and exits non-zero on a false fact.
[positional-arguments]
prove-pr REPO +ARGS:
    @[ "{{host}}" != lenovo ] || { echo "prove-pr: run it on a build host, not lenovo" >&2; exit 2; }
    python3 -I scripts/prove-pr.py "$@"

# Run this after a refactor that is meant to change nothing. Deliberately NOT part
# of `check` or `verify`: a change that legitimately moves the derivation should
# not fail the build gates. Runs under `capped`: needs a user systemd manager and
# does not inherit the caller's environment beyond HOME and XDG_CACHE_HOME (no SSH agent, no NIX_CONFIG). The tree
# side sees tracked files incl. uncommitted edits, not untracked ones. Non-zero if
# any host toplevel or deploy node moved, was added or was removed, or any deploy
# setting outside nodes moved.
# Output, a line each: `same`, `MOVED` (then its base: and tree: values), `ADDED`/`REMOVED` (one side only, not
# evaluated), `none` (no deploy node on either side). It evaluates every host twice: run it in the heavy lane,
# `flock -o /run/work-locks/heavy-work.lock just parity`.
[doc("Compare every host's toplevel, deploy node and deploy settings at BASE (default: merge base with origin/main) with the working tree")]
parity BASE="":
    {{capped}} bash scripts/bench.sh parity {{quote(BASE)}}

# ── Secrets ───────────────────────────────────────────────────────────

# Rotate a login-bound secret (claude, cloudflare, github, tailscale, wifi) from a phone over `ssh -t lenovo`: prints
# and pages the login URL to homelab-owner, reads the new value hidden and sets it with sops; never shows it
rotate-secret NAME:
    python3 -I scripts/rotate-secret.py {{NAME}}

# ── Editor ────────────────────────────────────────────────────────────

# Mirror dotfiles/nvim to the standalone public repo the work machine clones
export-nvim REMOTE="git@github.com:sammasak/nvim-config.git":
    bash scripts/export-nvim.sh {{REMOTE}}
