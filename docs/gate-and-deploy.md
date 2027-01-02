# Hooks, gates and deploys

The detail behind CLAUDE.md's command list (Build & Deploy Commands). The scheduled gate's metrics and alerts are in
[shipping.md](shipping.md#the-scheduled-full-gate).

## Checks before a merge

The full gate runs on main only, on acer (below). Before merging a risky change, `just check-commit <40-hex sha>
<check>...` builds the named `checks.x86_64-linux.<check>` of the pushed commit on acer and posts a commit status
each, exiting 1 if any failed; a host's toplevel is `deploy-activate-<host>`. It first copies the commit's flake inputs to the builder with
`nix flake archive --to ssh-ng://deploy@<builder>`: the builder's deploy user has no GitHub key, so a private `git+ssh`
input pinned to a rev no store has yet (paddock after #1724) could not be fetched there. The recipe takes no work lock:
it runs `nix build` over ssh as `deploy`. The check `checks.x86_64-linux.pre-push` (`just check-commit <sha> pre-push`)
runs three of the pre-push hook's steps on the commit's own tree: the format check, `nixos-lint-nix` (statix and
deadnix) and `nixos-lint-shell` (shellcheck). Statix, deadnix and shellcheck come from devenv.lock's nixpkgs, as in the
hook; the formatter is the flake's own, as in `nix fmt`. The hook's other steps, secrets-verify among them, and the
commit-msg rules are not in it (#1754).

## Other commands

- `devenv tasks run nixos:qa` runs every gate: lints, secrets-verify, the probe, then the tests; on asus the slowest
  tests run side by side. Most gates also have their own `nixos:*` task, listed with descriptions in devenv.nix `tasks`.
- `devenv tasks run nixos:workers-eval-test` runs `scripts/test-workers-eval.py`; run it only so (it needs caddy and
  nft on PATH), never as bare python.
- `just check-commit` builds on `CHECK_BUILDER`, the Justfile's `check-builder`, acer-swift unless the caller's
  environment sets it.
- `nix fmt` runs nixfmt over every `.nix` file except the `flake-modules/hosts.nix` table; nixos:qa runs it in CI mode
  (`nixos:fmt-check`).
- One host by hand: `nix build .#nixosConfigurations.<hostname>.config.system.build.toplevel --no-link`. The QEMU
  proof is a package, not a check: `nix build -L .#packages.x86_64-linux.rf-hwsim-dataplane`.
- `just switch [HOST]` (plain nixos-rebuild), `just build [HOST]` and `just diff [HOST]` (nh: the package diff vs the
  running system), and `audit-candidate`, default `HOST` to the machine they run on: the Justfile's `host` variable maps
  lenovo's hostname to its flake attribute. `deploy` and `dry-activate` always need it. `just switch` writes no
  deploy record.
- `just deploy HOST`: the nodes are `flake-modules/hosts.nix`'s entries, and a host with a power window
  (`modules/core/fleet.nix`) deploys only inside it (the deploy units, below). black-pi is aarch64: evaluated but not
  built on x86 hosts (the Pis, below).
- `just dry-activate HOST` builds and copies like a deploy, then prints the units a switch would
  stop/restart/reload/start and the closure diff vs the running system; it activates nothing, and exits non-zero when
  the dry activation fails (it reruns it: deploy-rs ignores the status).
- `just role-vm-test [BREAK=1]` boots the runtime-host role in QEMU (msi only); `BREAK=1` must fail. The VM tests are
  flake checks, so the gate boots them when their inputs change.

## Hooks

The shims in `.githooks/` (core.hooksPath) run prek on the checkout's `.pre-commit-config.yaml`, which entering the
devenv generates (`.envrc` does it on cd); without one, the main checkout's.

- pre-commit: comment-ban, lint-pointers, statix (the tree, `statix.toml`), deadnix (the staged `.nix` files), lint-glue-ratchet, lint-shell,
  deploy-rs-pins.
- commit-msg: subject at most 72 characters; a body needs a `Why:` line.
- pre-push: the no-force guard, one ref with new commits per push, the commit-msg rules on each origin/main..pushed
  commit, and the lints, `nix fmt --ci` and secrets-verify on the pushed commit in a temp worktree: at any hour, in
  seconds, with no nix evaluation of hosts, no build and no work lock. It prints `full QA not run for <sha>, owed to
  the scheduled gate on main` and records `gate … result=owed mode=fast`: never a pass, no green tree; `just qa-owed`
  lists them. The push eval is `nixos:push-eval` (nix flake show, IFD off, and its gate-step record). nixos:qa runs
  `scripts/test-qa-push.py` (the step runner), without Nix.

## The full gate

`flake-check.timer` on acer (`modules/homelab/flake-check.nix`, every 8 h, 05:20, 13:20 and 21:20, so a result lands before the morning deploys and the last weekday ones) gates origin/main when it has
moved, one capped `check-*` unit per check, host and devenv task, mode=scheduled, under the heavy lock, held across units (#2073) until it has been held 10 min, then let go for a second between two units so a waiter runs, and taken again (`--lock-yield`, #2324). asus's and
black-pi's toplevels (`homelab.flakeCheck.inWindowHosts`) build only while msi's builder window is open; outside it one
that would build on acer is recorded `result=deferred` (not red; `green_deferred`, the gate record's `deferred=`). FlakeCheckRed,
FlakeCheckStuck and FlakeCheckTimerSilent report it (docs/shipping.md). For a risky change before merging: `just
check-commit` (above).

- nixos:qa takes a heavy lane itself (`heavy-lane` with a 21600 s wait, `heavyLane` in devenv.nix: the first free of
  `/run/work-locks/heavy-work.lock` and its `heavy-work-<n>.lock` siblings), once: a
  caller that already holds it (a launcher across systemd-run, or `flock` around the task) sets `NIXOS_QA_LOCKED=1`,
  else the task waits on its own lane. Without the lock file it runs unlocked and says so. "Is a heavy job running on this
  host?" is `just heavy-busy` (the lock and its holder; exit 0 busy, 1 free), not pgrep: the gate's process is
  nixos-qa, and a `flock -o` job has any name.
- The manual nixos:qa's gate record carries `head=` and `checkout=clean|dirty` (git status at the start). The flake
  check records every check it builds, an owner's own deploy checks included, as `check=<check> owner=<host> seconds=
  eval_seconds= compiled=<n> fetched=<n> result=built|fetched|present|fail|dry head=<sha> drv=<drv>`, a CUDA check
  deferred to its node as `result=deferred … drv=<drv>`; Shipping's "where a gate's time goes" panels read them.
- The tests read the hosts through one probe evaluation (`scripts/gate-probe.nix`), built once by nixos:qa.

## Gate runner: a host gating a branch it did not write

Fetch the branch (from its bundle when handed one) and add a fresh worktree at it, HEAD checked against the sha handed
over; `devenv shell -- true` in it first, or the hook shims use the main checkout's config.

Movers, two forms. `just parity` without BASE compares with the merge base with origin/main (the commit the branch was
cut from, or main as last merged in); passing a newer origin/main counts main's own commits as movers. The hand-off
form compares, per host, the branch head merged locally with current origin/main against current origin/main, so
main's own commits never show; it is what the gate runner reports. Parity's lines, per host, `node <host>` and
`deploy-settings`: `same`, `MOVED` (base:/tree: below), `ADDED`/`REMOVED`, `none` (no node).

No gate while that host is deployed or switched: a deploy takes no heavy lock, and the green is keyed on
`/run/current-system`, so a switch mid-run leaves its green unrecorded and the next push of that tree gates in full.

`gh` is not signed in on asus-b460m and msi-ms7758: a pane there pushes its branch, opens its PR and comments through
the host's own GitHub site on `127.0.0.1:4102` (`docs/nspawn-workers.md`, the host user's own GitHub site); a review, a
label, a ready mark or a merge is not on that site and needs a host with a login.

## The deploy units

lenovo deploys every other host with one oneshot per host, `deploy-<host>.service`, and its timer
(`modules/homelab/deploy-units.nix`; calendars in `homelab.deployUnits.hosts` on lenovo: every 15 min by day, so
each run takes main as it is, every PR merged since the last good deploy in one batch (#2320); acer at :00 and black-pi at :02 around the clock, the night
included (#2672), msi and asus from 09:10 and 09:05 on their power window's wake days to a last run whose 2 h bound, the lane's wait and the deploy, ends by
power-off (09:10 to 18:55 and 09:05 to 18:50 with a 21:00 power-off; msi also Saturday and Sunday 11:10 to 18:55 after its 11:00 weekend wake, #2676), derived from `sam.fleet.hosts.<h>.power`; at night only acer, black-pi and lenovo deploy, and no reboot timer fires (08:20 to 20:20); one host is deployed and read at a time, its live reading
included: each unit holds `/run/deploy-active/<host>` as its RuntimeDirectory and starts only while `/run/deploy-active` is empty (`ConditionDirectoryNotEmpty=!`), and each is ordered after acer's, lenovo's after every other's, so a deploy fired while one it is ordered after runs waits for it to end and then checks the condition, and one fired while any other runs skips its run, which its next timer run retries; while a host is on duty, `sam.fleet.hosts.<h>.alwaysOnUntilOwnerSays`, those two timers keep their hours and run every day, weekends included). acer's unit deploys origin/main's head, resolved by `git ls-remote` and pinned as `?rev=` (`deploy-due --run`; `?ref=main` came from nix's fetcher cache, up to an hour stale, #1633); every other unit, lenovo's too, deploys acer's last good sha (`deploy-due --follow acer-swift`), so a batch reaches acer first, and only once gh says it is ahead of the host's own, so no host moves back (#2320). Each runs with deploy-rs (`--skip-checks`;
magic rollback; logs in as `deploy`) as lukas in `system-nixwork.slice` (6G, no swap, OOMScoreAdjust -500, 2 h), behind
the deploy lane `/run/deploy/lane.lock`, so two deploys or a deploy and a dry-activate never share the slice's 6G
(#1594). Its conditions skip it, with the reason in `journalctl -u deploy-<host>` and no page: the host or a host it
`needs` does not answer ssh; black-pi asks its builder msi only when its deploy would build (`needsOnlyToBuild`:
`deploy-due --needs` deploys with msi off when lenovo's store already holds black-pi's deploy profile at the due rev,
so nothing builds, light derivations included, #2320; else, unknown included, it needs nix-builder-window active, then
msi answering, so a closed window never contacts msi, except that with the window closed lenovo builds it itself,
aarch64 under binfmt, when the `--run` walk from the same evaluation counts at most 12 derivations to build and none
heavy, #2600, and only then does `--run` give deploy-rs `--option extra-platforms aarch64-linux`, as lenovo's
nix.settings omit it, so msi's busy slots never spill an aarch64 build onto lenovo; each skip logs the counts); the sha it would deploy (main's head, or acer's) is already its recorded sha or not ahead of it, or the scheduled gate
failed on exactly that head (`deploy-due`); acer's own unit is failed (the canary, for every other host). After deploy-rs
it waits for `systemctl is-system-running` on the target and writes the `deploy` record (journal, then
`/var/lib/deploy/<host>.sha`). The record's `heavy_builds` counts, before deploy-rs and in the lane, the derivations of
the host's toplevel that are not `preferLocalBuild` and that neither the building store (the target's with
`remoteBuild`, else lenovo's) nor its substituters, signed by a key it trusts, hold (`unknown` when a query fails); `homelab.deployUnits.refuseHeavyBuilds` (off) refuses a deploy above 0 or unknown; a failed deploy, check or record fails the unit, which pages once
per failure streak (`homelab.failurePages`; its pager's condition `deploy-due --first-failure` is quiet while the
pager has run since the last good deploy's `<host>.sha`, so an hourly acer failing all day pages once, #1876) and is
not restarted. `just deploy HOST` starts the unit now and waits for its result
(`sudo systemctl start --wait deploy-HOST.service`); lenovo, the deployer, has the same unit
with its timer from `homelab.deployUnits.deployerCalendar` (every 15 min around the clock, seven minutes after acer's; its canary holds it only while acer's unit is failed), also run by `just deploy lenovo`, which deploys acer's last good sha over loopback and writes its deploy record
(a `just switch` writes none, so HostBehindMain reads lenovo from its last `just deploy`); no switch restarts a
running deploy unit (`restartIfChanged = false`). `just dry-activate
HOST` runs deploy-rs `--dry-activate` and the toplevel's evaluation in a transient unit in the same slice, under the
same caps and lane.

### The weekly nixpkgs lane

`nixpkgs-weekly-lane.service` on lenovo (`modules/homelab/nixpkgs-weekly-lane.nix`, Mon 11:00, no catch-up, skipped
while msi or acer does not answer ssh) runs as lukas with lukas's own `gh` login: `nixos-config-flake-update` pushes
`lane/nixpkgs-<ISO week>` with only the nixpkgs node moved, then `nixpkgs-weekly@<sha>` on msi and
`nixpkgs-weekly-pull@<sha>` on acer start over the `deploy` login, and the PR opens (or its body is replaced) with a
row per host: drvPath, outPath, acer's cache, kernel and systemd, closure change, predicted mode, and a watchlist
(`pkgs/nixpkgs-weekly-lane`). A failed build or pull still opens the PR, class Review, naming the step, its exit
code and the `journalctl` command to read it (never the output: the repo is public, some inputs are not), and fails
the unit, which pages. The lane builds only a head it validated as one commit on main moving only its lock.

### The wake timers

lenovo's system timers `msi-wake` and `asus-wake` (`modules/core/power-schedule.nix`) are re-armed with
`systemctl daemon-reload` only, never restarted: a restart fires an elapsed `OnCalendar` at once, and on 14 Dec one
woke msi and asus at 07:09, outside their window.

### The Pis

The Pis need more than the other hosts.

- black-pi: `deploy.remoteBuild = false` (#1514 step 18): deploy-rs builds on lenovo, whose nix-daemon sends the
  aarch64 build to msi (`sam.fleet.builder`, binfmt) over ssh-ng, only inside msi's window
  (modules/core/remote-builds.nix); outside it lenovo builds black-pi's deploy itself, under binfmt, only when
  `deploy-due --needs` counts at most 12 derivations and none heavy (#2600), else it skips. The Pi substitutes from acer's and
  lenovo's caches (sam.fleet `storeCacheCaller`).
