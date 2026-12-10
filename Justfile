set shell := ["bash", "-euo", "pipefail", "-c"]

# nh selects by nixosConfigurations attribute, and lenovo's attribute is not its
# hostname, so the default cannot just be the hostname. `uname -n` rather than
# `hostname`: the latter arrives via nettools, which nothing here declares.
host := if `uname -n` == "lenovo-21CB001PMX" { "lenovo" } else { `uname -n` }
# The flake-pinned deploy-rs, so the recipes work outside the devenv shell.
deploy-rs := "nix run --inputs-from . deploy-rs --"
# The memory cap for heavy local work on lenovo: 7G, no swap.
memcap := "-p MemoryMax=7G -p MemorySwapMax=0"
# deploy's, dry-activate's and checks' evaluations: a system unit in the nix-daemon's slice, under 6G, outside
# user.slice, whose cap the sessions share (scripts/nixwork_run.py)
nixwork := "scripts/nixwork_run.py"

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

# Run from lenovo; logs in as `deploy` (key-only, passwordless sudo, so no
# prompt; modules/core/deploy-target.nix). Rollback settings come from the node
# (flake-modules/deploy.nix); the host list is the table in
# flake-modules/hosts.nix, read by scripts/hosts-table.sh, whose check refuses any other name. --skip-checks:
# otherwise deploy-rs runs the full flake check first, building every x86 host
# on lenovo, which runs it out of memory. The scheduled gate runs that check on
# main (modules/homelab/scheduled-gate.nix), but `.#HOST` is the working tree, so the recipe
# refuses a dirty tree or a HEAD not on origin/main (a detached checkout of it
# passes).
# A second deploy of a HOST being deployed is refused at once, recorded
# result=locked: a flock on $XDG_RUNTIME_DIR/deploy-HOST.lock (every checkout of
# this user), held by the recipe and its launcher, so it ends when they die; not by deploy-rs in its nixwork unit,
# so a SIGKILL of the recipe frees the locks while deploy-rs runs on (Ctrl-C stops the unit first).
# Deploys of other hosts run one at a time: two deploy-rs clients and evaluations do not fit in lenovo's memory
# (both were killed, exit 137). A second one waits on $XDG_RUNTIME_DIR/deploy.lock
# from its system checks until the first's deploy-rs returns (the build where the host builds and a pool drain
# included, so behind a Pi's cache miss it gives up), up to DEPLOY_LOCK_WAIT seconds (default 1800),
# recorded result=waited with the wait as seconds, or result=lock-timeout when it gives up. The post-deploy
# check, light ssh, runs outside it.
# Break-glass: DEPLOY_UNGATED=1 just deploy HOST deploys it anyway, with a
# warning. The deploy-rs client and each evaluation run in nixwork, a system unit as this user in the
# nix-daemon's slice and budget: in user.slice the sessions' memory left a 4 GiB evaluation too little and the
# slice's OOM killer ended it. It gets the working directory, PATH, ssh agent and nix variables; its output
# and exit status are deploy-rs's, and Ctrl-C stops it. Every step reads /dev/null, not the terminal: ssh reads its stdin
# eagerly, so a deploy run in the background from a terminal would stop on SIGTTIN. lenovo is a loopback
# self-push. msi: only Mon-Fri ~09:00-21:00. The Pis build their own closure:
# black-pi takes hours on a cache miss, so run it in zellij, or `just prebuild black-pi` on msi first. The check after
# deploy-rs runs whatever deploy-rs returned, and the recipe keeps deploy-rs's
# exit code if it failed: it catches a host left degraded, a unit in a restart
# loop or the host not on the system profile's generation, which deploy-rs's own
# rollback does not judge (a unit that fails after activation reported success;
# scripts/post-deploy-check.sh, tests/post-deploy-check-vm.nix, scripts/test-deploy-recipes.py). It also lists
# condition-skipped units without failing. It rolls nothing back, and a host
# degraded for an unrelated reason fails every deploy until fixed.
# A pool host (one with exec-pool-drain, modules/homelab/exec-pool-runner.nix) is drained once its toplevel is built
# where it builds (system-checks.sh), so a long build keeps no host from claiming: its runners stop
# claiming and park their running session turns, which continue on another host at once or here after the deploy;
# the recipe waits up to 15 minutes for its helpers to end, then deploys anyway, and clears the drain once deploy-rs
# returns, whatever it returned (an exit or Ctrl-C too).
[doc("Push HOST with deploy-rs (magic rollback), skipping the flake check, evaluating in the nix-daemon's slice, then check the host is running it")]
deploy HOST:
    @{{quote(justfile_directory() / "scripts/hosts-table.sh")}} check {{quote(HOST)}}
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then ungated="uncommitted changes"; \
      elif ! git merge-base --is-ancestor HEAD origin/main; then ungated="HEAD is not on origin/main (local ref)"; \
      else ungated=""; fi; \
      if [ -n "$ungated" ] && [ "${DEPLOY_UNGATED:-}" != 1 ]; then \
        echo "deploy: refused, $ungated: no gate checked this tree; commit and merge (then git fetch), or DEPLOY_UNGATED=1 to break glass" >&2; exit 1; fi; \
      [ -z "$ungated" ] || echo "WARNING: DEPLOY_UNGATED: deploying a tree no gate checked ($ungated)" >&2
    exec </dev/null; start=$SECONDS; sha=$(git rev-parse --short HEAD); log=$(mktemp); recorded=0; \
      rec() { recorded=1; pkgs/platform-record/platform_record.py deploy node={{HOST}} result="$1" seconds=$((SECONDS - start)) \
        rolled_back="${2:-0}" units_restarted="${3:-0}" failed_units="${4:-unknown}" sha="$sha"; }; \
      target=""; drained=0; undrain() { [ "$drained" = 1 ] || return 0; drained=0; \
        timeout 60 ssh -o StrictHostKeyChecking=yes "deploy@$target" sudo exec-pool-drain off \
          || echo "deploy: the execution pool drain on {{HOST}} is not cleared: it lapses in 2 h, or run sudo exec-pool-drain off there" >&2; }; \
      trap 'undrain; [ "$recorded" = 1 ] || rec interrupted; rm -f "$log"' EXIT; \
      lock=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/deploy-{{HOST}}.lock; exec {held}<>"$lock"; \
      flock -n "$held" || { holder=$(cat "$lock"); echo "deploy: refused, {{HOST}} is being deployed already (${holder:-holder unknown}); not queued, rerun when it ends" >&2; rec locked; exit 1; }; \
      echo "pid $$, $sha, since $(date +%T)" >"$lock"; \
      shared=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/deploy.lock; exec {all}<>"$shared"; \
      if ! flock -n "$all"; then holder=$(cat "$shared"); bound=${DEPLOY_LOCK_WAIT:-1800}; \
        [[ $bound =~ ^[0-9]+$ ]] || { echo "deploy: DEPLOY_LOCK_WAIT must be whole seconds, not '$bound'" >&2; recorded=1; exit 2; }; \
        echo "deploy: waiting up to ${bound}s for the deploy of ${holder:-holder unknown}: two deploys' caps do not fit in this host's memory" >&2; \
        flock -w "$bound" "$all" || { holder=$(cat "$shared"); echo "deploy: gave up on {{HOST}} after ${bound}s, ${holder:-holder unknown} still deploys; rerun when it ends" >&2; rec lock-timeout; exit 1; }; \
        rec waited; recorded=0; start=$SECONDS; fi; \
      echo "{{HOST}}, pid $$, $sha, since $(date +%T)" >"$shared"; \
      SYSTEM_CHECKS_TOPLEVEL=1 scripts/system-checks.sh {{HOST}} {{nixwork}} || { c=$?; rec checks-failed; exit "$c"; }; \
      target=$(nix eval --raw .#deploy.nodes.{{HOST}}.hostname) || target=""; \
      if [ -n "$target" ] && timeout 60 ssh -o StrictHostKeyChecking=yes "deploy@$target" command -v exec-pool-drain >/dev/null 2>&1; then \
        drained=1; echo "deploy: draining the execution pool on {{HOST}}: no claims, running session turns park, a running one-shot run gets 60 s and then rides the deploy through" >&2; \
        timeout --foreground 1200 ssh -o StrictHostKeyChecking=yes "deploy@$target" 'sudo exec-pool-drain on && exec-pool-drain wait 900 60' \
          || echo "deploy: {{HOST}} still runs a pool attempt after the drain's wait; deploying anyway, its restarted runner adopts it" >&2; fi; \
      rc=0; {{nixwork}} {{deploy-rs}} .#{{HOST}} --skip-checks 2>&1 | tee "$log" || rc=${PIPESTATUS[0]}; \
      exec {all}>&-; undrain; \
      rolled=0; if grep -q 'rolled back to previous generation' "$log"; then rolled=1; echo "deploy: rolled_back=$rolled"; fi; \
      units=$(sed -n 's/.*restarting the following units: //p' "$log" | tr ',' '\n' | grep -c . || true); \
      check=255; \
      if [ -n "$target" ]; then check=0; timeout --foreground 300 ssh -o StrictHostKeyChecking=yes "deploy@$target" \
        'bash -s && [ "$(readlink /run/current-system)" = "$(dirname "$(readlink -f /nix/var/nix/profiles/system/init)")" ]' \
        < scripts/post-deploy-check.sh || check=$?; fi; \
      failed=unknown; if [ "$check" != 124 ] && [ "$check" != 255 ]; then failed=$(timeout 60 ssh -o StrictHostKeyChecking=yes "deploy@$target" \
        'systemctl --failed --no-legend --plain | wc -l' 2>/dev/null) || failed=unknown; fi; \
      case $check in \
        0) result=ok ;; \
        124|255) result=check-unreachable; echo "post-deploy check did not run on {{HOST}} (exit $check): timed out, unreachable, or no hostname" >&2 ;; \
        *) result=check-failed; echo "post-deploy check failed on {{HOST}} (exit $check): degraded, a unit in a restart loop, a home shadowing a NixOS user unit, or not on the profile's generation; nothing was rolled back, see the lines above" >&2 ;; \
      esac; \
      [ "$rc" -eq 0 ] || result=deploy-failed; \
      rec "$result" "$rolled" "$units" "$failed"; \
      [ "$rc" -eq 0 ] || exit "$rc"; exit "$check"

# What `just deploy HOST` would do, without activating it: deploy-rs's
# --dry-activate runs `switch-to-configuration dry-activate` from the store
# path (no profile change, no confirmation wait, so none of magic rollback's
# paths), then the closure diff against the running system. One flag on the
# exact deploy path: same node list, ssh options and build placement; `just
# diff` only sees lenovo. deploy-rs ignores the dry activation's exit status
# ("Completed dry-activate!" proves nothing), so the recipe runs the same
# switch-to-configuration dry-activate once more over ssh, quiet unless it fails,
# and exits non-zero if it does (scripts/test-deploy-recipes.py). Not side effect
# free: the full build runs where a deploy builds (acer and the Pis on
# themselves, lenovo in nix-daemon), the closure stays on the
# target without a GC root, and root runs the pre-switch checks and the dry
# activation scripts twice, through the same deploy-user sudo as a deploy. Not a
# guarantee: nothing is started, so a unit that would fail is not shown, and
# units an activation script restarts are only partly predicted.
[doc("Show the units a deploy of HOST would stop, restart, reload or start, and its closure diff")]
dry-activate HOST:
    @{{quote(justfile_directory() / "scripts/hosts-table.sh")}} check {{quote(HOST)}}
    exec </dev/null; SYSTEM_CHECKS_TOPLEVEL=1 scripts/system-checks.sh {{HOST}} {{nixwork}}
    {{nixwork}} {{deploy-rs}} .#{{HOST}} --skip-checks --dry-activate
    exec </dev/null; top=$({{nixwork}} nix eval --raw .#nixosConfigurations.{{HOST}}.config.system.build.toplevel.outPath); \
      target=$(nix eval --raw .#deploy.nodes.{{HOST}}.hostname); \
      rc=0; out=$(ssh -o StrictHostKeyChecking=yes "deploy@$target" sudo "$top/bin/switch-to-configuration" dry-activate 2>&1) || rc=$?; \
      diff=0; ssh -o StrictHostKeyChecking=yes "deploy@$target" nix store diff-closures /run/current-system "$top" || diff=$?; \
      [ "$rc" -eq 0 ] || { printf '%s\n' "$out" >&2; echo "dry-activate: the dry activation of {{HOST}} failed (exit $rc), output above" >&2; exit 1; }; \
      [ "$diff" -eq 0 ] || { echo "dry-activate: the closure diff on {{HOST}} failed (exit $diff)" >&2; exit 1; }

# deploy and dry-activate run this first: a toplevel fetched from a store cache skips its build inputs, so without it
# no line shows that HOST's system.checks ran for this closure. Only the checks are realised, on the build host.
[doc("Realise HOST's system.checks where its deploy builds, and print per check: built, or substituted and the signatures it carries")]
checks HOST:
    @{{quote(justfile_directory() / "scripts/hosts-table.sh")}} check {{quote(HOST)}}
    exec </dev/null; scripts/system-checks.sh {{HOST}} {{nixwork}}

# An aarch64 node (black-pi) builds its own closure on deploy, hours on a cache miss. This builds the node's deploy
# profile (the toplevel and deploy-rs's activation, its patched deploy-rs included) and its system.checks on
# sam.fleet.aarch64Builder (msi-ms7758) instead (aarch64 under binfmt emulation, asserted in
# modules/core/store-upload.nix), under its heavy-work lock,
# substituting from HOST's own substituters, and waits until sam.fleet.storeUploadReceiver's store cache holds every
# output: msi's post-build-hook queues what it builds and store-upload hands it there (modules/core/store-upload.nix).
# HOST substitutes from that cache with its key (sam.fleet storeCacheCaller, modules/core/store-cache.nix), so
# `just deploy HOST` then downloads the closure signed by the receiver and builds nothing; nothing is copied to HOST
# and no key is added to its trust. An output msi already held is not built, so not queued again: one the receiver no
# longer keeps (store-upload's retention) fails the wait, and the deploy builds it on HOST. Run from lenovo. Like
# deploy, it refuses a dirty tree or a HEAD not on origin/main (DEPLOY_UNGATED=1 breaks glass), and its evaluations
# wait for $XDG_RUNTIME_DIR/deploy.lock (two do not fit lenovo's memory), freed for the build. msi is only reached,
# never woken: off or unreachable (outside its Mon-Fri ~08:30-21:00 window) refuses, and so does less than
# PREBUILD_MIN_WINDOW seconds (default 3600) before its scheduled poweroff, which ends a build regardless of the lock;
# `just deploy HOST` builds on HOST as before. The wait is PREBUILD_UPLOAD_WAIT seconds (default 1800). Refuses an
# x86 HOST, and one that does not substitute from the receiver's cache.
[doc("Build aarch64 HOST's deploy closure on msi-ms7758 (heavy lock, never woken) and wait until the upload receiver's store cache serves it")]
prebuild HOST:
    @{{quote(justfile_directory() / "scripts/hosts-table.sh")}} check {{quote(HOST)}}
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then ungated="uncommitted changes"; \
      elif ! git merge-base --is-ancestor HEAD origin/main; then ungated="HEAD is not on origin/main (local ref)"; \
      else ungated=""; fi; \
      if [ -n "$ungated" ] && [ "${DEPLOY_UNGATED:-}" != 1 ]; then \
        echo "prebuild: refused, $ungated: \`just deploy {{HOST}}\` would refuse this tree too; DEPLOY_UNGATED=1 to break glass" >&2; exit 1; fi
    exec </dev/null; \
      shared=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/deploy.lock; exec {all}<>"$shared"; \
      flock -w "${DEPLOY_LOCK_WAIT:-1800}" "$all" || { echo "prebuild: gave up waiting for the deploy of $(cat "$shared")" >&2; exit 1; }; \
      echo "prebuild {{HOST}}, pid $$, since $(date +%T)" >"$shared"; \
      plan=$({{nixwork}} nix eval --json .#nixosConfigurations.{{HOST}}.config --apply \
        'c: { system = c.nixpkgs.hostPlatform.system; subs = c.nix.settings.substituters; checks = map (k: k.drvPath) c.system.checks; receiver = c.sam.fleet.storeUploadReceiver; cache = c.sam.fleet.listeners."store-cache-${c.sam.fleet.storeUploadReceiver}".url; builder = c.sam.fleet.aarch64Builder; }'); \
      profile=$({{nixwork}} nix eval --raw .#deploy.nodes.{{HOST}}.profiles.system.path.drvPath); \
      builder=$(jq -r .builder <<<"$plan"); from=$(nix eval --raw ".#deploy.nodes.$builder.hostname"); \
      exec {all}>&-; \
      [ "$(jq -r .system <<<"$plan")" = aarch64-linux ] || { echo "prebuild: {{HOST}} is $(jq -r .system <<<"$plan"), not aarch64-linux: it builds where its deploy builds" >&2; exit 1; }; \
      receiver=$(jq -r .receiver <<<"$plan"); cache=$(jq -r .cache <<<"$plan"); \
      jq -e --arg c "$cache" '.subs | index($c)' <<<"$plan" >/dev/null || { echo "prebuild: {{HOST}} does not substitute from $receiver's store cache $cache (sam.fleet storeCacheCaller): a prebuild would not reach it" >&2; exit 1; }; \
      sshc=(ssh -o StrictHostKeyChecking=yes -o ConnectTimeout=10); \
      on() { timeout --foreground "$1" "${sshc[@]}" "deploy@$from" "$(printf '%q ' "${@:2}")"; }; \
      on 60 test -e /proc/sys/fs/binfmt_misc/aarch64-linux || { echo "prebuild: $builder is off, unreachable or cannot run aarch64-linux (not woken; its window is Mon-Fri ~08:30-21:00): \`just deploy {{HOST}}\` builds on {{HOST}}" >&2; exit 1; }; \
      off=$(on 60 systemctl show "${builder%%-*}-scheduled-shutdown.timer" -p NextElapseUSecRealtime --value) || off=""; \
      at=""; [ -z "$off" ] || at=$(date -d "$off" +%s 2>/dev/null) || at=""; \
      if [[ $at =~ ^[0-9]+$ ]] && left=$((at - $(date +%s))) && [ "$left" -lt "${PREBUILD_MIN_WINDOW:-3600}" ]; then \
        echo "prebuild: $builder powers off at $off, in $((left / 60)) min, and the poweroff ends a build; \`just deploy {{HOST}}\` builds on {{HOST}}" >&2; exit 1; fi; \
      mapfile -t drvs < <(printf '%s\n' "$profile"; jq -r '.checks[]' <<<"$plan"); \
      export NIX_SSHOPTS="-o StrictHostKeyChecking=yes -o ConnectTimeout=10"; \
      nix copy --derivation --to "ssh-ng://deploy@$from" "${drvs[@]}"; \
      echo "prebuild: building {{HOST}}'s deploy profile and its ${#drvs[@]} drv(s) with the checks on $builder under its heavy-work lock" >&2; \
      built=$(on 86400 flock -o /run/work-locks/heavy-work.lock nix build --no-link --print-out-paths \
        --option substituters "$(jq -r '.subs | join(" ")' <<<"$plan")" "${drvs[@]/%/^*}") \
        || { echo "prebuild: the build on $builder failed (exit $?), or $builder powered off at the end of its window; \`just deploy {{HOST}}\` still builds on {{HOST}}" >&2; exit 1; }; \
      mapfile -t outs <<<"$built"; \
      echo "prebuild: waiting for $builder's store-upload to hand the ${#outs[@]} output(s) to $receiver's cache $cache" >&2; \
      deadline=$(($(date +%s) + ${PREBUILD_UPLOAD_WAIT:-1800})); \
      while :; do missing=(); \
        for o in "${outs[@]}"; do n=${o#/nix/store/}; \
          curl -sf -o /dev/null --connect-timeout 10 --max-time 30 "$cache/${n%%-*}.narinfo" || missing+=("$o"); done; \
        [ ${#missing[@]} -gt 0 ] || break; \
        [ "$(date +%s)" -lt "$deadline" ] || { echo "prebuild: after ${PREBUILD_UPLOAD_WAIT:-1800} s $receiver's cache still lacks ${missing[*]} (msi: journalctl -u store-upload; an output msi held before is not queued again): \`just deploy {{HOST}}\` builds what it lacks on {{HOST}}" >&2; exit 1; }; \
        sleep "${PREBUILD_UPLOAD_POLL:-15}"; done; \
      echo "prebuild: $receiver's cache serves {{HOST}}'s deploy profile $profile; run \`just deploy {{HOST}}\` now" >&2

# Boot the runtime-host role in QEMU (tests/runtime-host-role-vm.nix); BREAK=1
# runs the copy with Home Manager's activation broken, which must fail. The plain
# test is also a flake check the gate boots; this recipe is for BREAK=1 and reruns.
# A host-sized build: msi only, not lenovo (memory).
[doc("Build and run the runtime-host role VM test (msi only); BREAK=1 must fail")]
role-vm-test BREAK="":
    [ "$(uname -n)" = msi-ms7758 ] || { echo "role-vm-test: run it on msi-ms7758, not $(uname -n)" >&2; exit 1; }
    nix build -L --no-link .#checks.x86_64-linux.runtime-host-role-vm{{ if BREAK == "" { "" } else { ".broken" } }}

# ── Configuration Verification ────────────────────────────────────────

# QA gates live in devenv.nix as tasks; the git hooks run the same ones.
verify:
    devenv tasks run nixos:flake-check

lint-comments:
    devenv tasks run nixos:lint-comments

lint-shell:
    devenv tasks run nixos:lint-shell

secrets-verify:
    devenv tasks run nixos:secrets-verify

nvim-check:
    devenv tasks run nixos:nvim-check

check:
    devenv tasks run nixos:qa

check-builder := env("CHECK_BUILDER", "acer-swift")

[doc("Build checks.x86_64-linux.NAME of the pushed commit SHA (40 hex) on CHECK_BUILDER and post one check/NAME commit status each")]
[positional-arguments]
check-commit SHA +NAMES:
    #!/usr/bin/env bash
    set -uo pipefail
    sha=$1; shift; rc=0; err=$(mktemp); trap 'rm -f "$err"' EXIT
    [[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "SHA must be a full 40-hex commit" >&2; exit 2; }
    for n in "$@"; do
      [[ $n =~ ^[A-Za-z0-9._-]+$ ]] || { echo "bad check name: $n" >&2; exit 2; }
    done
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
capped := "systemd-run --user --wait --collect --pipe -q " + memcap + " --working-directory=" + quote(justfile_directory())

# Each check a passing gate deferred to its owning host on HEAD (a full sha), and whether that owner has a built,
# present or expected-fail record for the check's derivation; exits 1 while one waits, 2 when the records cannot say.
# Read-only: the platform records in Loki.
[doc("List HEAD's deferred host checks and whether each owner has run it; non-zero while one waits")]
deferred-checks HEAD:
    python3 scripts/deferred-checks.py {{quote(HEAD)}}

# This host's record spool only; a later full gate on the same commit (scheduled, or `just full-gate`) does not clear
# a line.
[doc("List commits pushed from this host without the full gate (result=owed records)")]
qa-owed:
    grep ' gate .*result=owed' "${XDG_STATE_HOME:-$HOME/.local/state}/platform-records" || echo "no owed gate in this host's spool"

# What a push owes, now, for a risky change before it merges: a worktree at REF's commit, so neither edits nor another
# branch count; nixos:qa waits for this host's heavy-work lock, and a green records REF's tree (scripts/qa-green.sh),
# so pushing that tree runs the lints only. Heavy: one at a time per host.
[doc("Run the full nixos:qa now on a clean worktree at REF (default HEAD), as a push no longer does")]
full-gate REF="HEAD":
    rev=$(git rev-parse --verify {{quote(REF + "^{commit}")}}); \
      tree=$(mktemp -d); \
      trap 'git worktree remove --force "$tree"' EXIT; \
      git worktree add --quiet --detach "$tree" "$rev"; \
      cd "$tree" && devenv tasks run nixos:qa

# A package build is its checks (exec-pool's tests, clippy and rustfmt; a Python package's ruff and mypy), which an
# evaluation does not run, and a host's NixOS assertions (sam.memory's budget among them) run only when its toplevel
# is evaluated, which the push hook's `nix flake show` never does. So, from BRANCH merged with current origin/main
# (a conflict exits 1), this runs the checks BRANCH's changed paths map to (scripts/pool_merge_check.py: docs none,
# rules and dashboards their checks, exec-pool its build and the pool's hosts, anything else every host's toplevel
# drvPath), prints each with its seconds and each skipped, and records them as gate-step records. Nothing is pushed.
# Heavy: each nix process under the heavy-work lock, one at a time, and refused on lenovo. Optional: a pull request
# ships on its own head's narrow check and a clean textual merge, not on this.
[doc("Run the checks BRANCH's changed paths map to, merged with current origin/main, under the heavy lock; not on lenovo")]
pool-merge-check BRANCH:
    @[ "$(uname -n)" != lenovo-21CB001PMX ] || { echo "pool-merge-check: run it on acer, not lenovo" >&2; exit 1; }; \
      python3 scripts/pool_merge_check.py {{quote(BRANCH)}}

[doc("Compare every host's toplevel drvPath at BASE (origin/main) and HEAD; non-zero, naming them, if any differs or fails; ARGS: [BASE [HEAD]] [--skip HOST]...; docs/flake-wiring.md")]
[positional-arguments]
drv-parity *ARGS:
    @[ "$(uname -n)" != lenovo-21CB001PMX ] || { echo "drv-parity: run it on acer or a pool slot, not lenovo" >&2; exit 2; }; \
      python3 scripts/drv_parity.py compare "$@"

[doc("Print every host's toplevel drvPath at REF (HEAD), evaluated, no toplevel built; ARGS: [REF] [--skip HOST]...")]
[positional-arguments]
drv-paths *ARGS:
    @[ "$(uname -n)" != lenovo-21CB001PMX ] || { echo "drv-paths: run it on acer or a pool slot, not lenovo" >&2; exit 2; }; \
      python3 scripts/drv_parity.py show "$@"

# The lock decides, not a process name: the gate runs as nixos-qa (`pgrep 'nixos:qa'` misses it), a `flock -o` job
# under any name. The lock is per physical host, so a guest sees its host's jobs; a holder in another PID namespace
# is busy without a pid. The probe takes the lock non-blocking and drops it at once. Exit 0 busy, 1 free, 2 unknown.
[doc("Is a heavy job running on this host? Reads the heavy-work lock: exit 0 busy (and its holder), 1 free, 2 unknown")]
heavy-busy:
    @lock=/run/work-locks/heavy-work.lock; \
      [ -e "$lock" ] || { echo "heavy-busy: no $lock on this host" >&2; exit 2; }; \
      rc=0; flock -n -E 75 -o "$lock" true || rc=$?; \
      [ "$rc" -ne 0 ] || { echo "free: nothing holds $lock"; exit 1; }; \
      [ "$rc" -eq 75 ] || { echo "heavy-busy: cannot probe $lock (flock exit $rc)" >&2; exit 2; }; \
      id=$(stat -c '%Hd %Ld %i' "$lock" | awk '{ printf "%02x:%02x:%s", $1, $2, $3 }'); \
      pids=$(awk -v id="$id" '$2 == "FLOCK" && $6 == id && $5 != 0 { print $5 }' /proc/locks | sort -u | paste -sd,); \
      if [ -z "$pids" ]; then echo "busy: $lock is held, by a pid not visible here (another PID namespace, or its locker exited)"; \
      else echo "busy: $lock is held by pid $pids:"; ps -o pid=,etime=,args= -p "$pids" || true; fi; \
      exit 0

# Run this after a refactor that is meant to change nothing. Deliberately NOT part
# of `check` or `verify`: a change that legitimately moves the derivation should
# not fail the build gates. Runs under `capped`: needs a user systemd manager and
# does not inherit the caller's environment (no SSH agent, no NIX_CONFIG). The tree
# side sees tracked files incl. uncommitted edits, not untracked ones. Non-zero if
# any host toplevel or deploy node moved, was added or was removed, or any deploy
# setting outside nodes moved.
# Output, a line each: `same`, `MOVED` (then its base: and tree: values), `ADDED`/`REMOVED` (one side only, not
# evaluated), `none` (no deploy node on either side). It evaluates every host twice: run it in the heavy lane,
# `flock -o /run/work-locks/heavy-work.lock just parity`.
[doc("Compare every host's toplevel, deploy node and deploy settings at BASE (default: merge base with origin/main) with the working tree")]
parity BASE="":
    {{capped}} bash scripts/bench.sh parity {{quote(BASE)}}

# ── Editor ────────────────────────────────────────────────────────────

# Mirror dotfiles/nvim to the standalone public repo the work machine clones
export-nvim REMOTE="git@github.com:sammasak/nvim-config.git":
    bash scripts/export-nvim.sh {{REMOTE}}
