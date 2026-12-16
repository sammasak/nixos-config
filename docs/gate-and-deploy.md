# Hooks, gates and deploys

The detail behind CLAUDE.md's command list (Build & Deploy Commands). The scheduled gate's metrics and alerts are in
[shipping.md](shipping.md#the-scheduled-full-gate).

## nixos:flake-check

What `nix flake check --all-systems` checks, one output per nix process (a node's two deploy checks share one; a
host's toplevel is evaluated inside its deploy-activate check). It evaluates every output and builds every x86 check,
the QEMU tests included; it, and so `just verify`, refuses on lenovo, which must not boot them. A check that would
compile against CUDA off its own node is deferred to that node's gate and listed. It evaluates the Pis (= `just verify`).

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
  lists them. The push eval is `nixos:push-eval` (nix flake show, IFD off, its gate-step record and eval record,
  `scripts/eval_record.py`). nixos:qa runs `scripts/test-qa-push.py` (the step runner and the eval record), without
  Nix.

## The full gate

`flake-check.timer` on acer (`modules/homelab/flake-check.nix`, three times a day) gates origin/main when it has
moved, one capped `check-*` unit per check, host and devenv task, mode=scheduled, under the heavy lock; FlakeCheckRed,
FlakeCheckStuck and FlakeCheckTimerSilent report it (docs/shipping.md). For a risky change before merging: `just full-gate [REF]` (a clean worktree at REF,
nixos:qa).

- A manual nixos:qa that passes on a clean checkout, unchanged through the run, records its tree
  (`scripts/qa-green.sh`, in the common git dir's nixos-qa-green); with any change no commit holds, it records nothing.
  Tracked files only: what .gitignore hides is not compared.
- nixos:qa takes `/run/work-locks/heavy-work.lock` itself (`flock -w 21600`, `heavyLane` in devenv.nix), once: a
  caller that already holds it (a launcher across systemd-run, or `flock` around the task) sets `NIXOS_QA_LOCKED=1`,
  else the task waits on its own lane. Without the lock file it runs unlocked and says so. "Is a heavy job running on this
  host?" is `just heavy-busy` (the lock and its holder; exit 0 busy, 1 free), not pgrep: the gate's process is
  nixos-qa, and a `flock -o` job has any name.
- A check deferred to its own host is printed as `nixos-qa: deferred-checks head=<sha> checkout=clean|dirty
  <owner>:<check>…` and in the gate record (`head=`, `checkout=`, `deferred_checks=`). The flake check records every
  check it builds, an owner's own deploy checks included, as `check=<check> owner=<host> seconds= eval_seconds=
  compiled=<n> fetched=<n> result=built|fetched|present|fail|dry head=<sha> drv=<drv>`, the deferral as
  `result=deferred … drv=<drv>`; Shipping's "where a gate's time goes" panels read them. `just deferred-checks <full
  sha>` lists them and exits 1 while one still waits for its owner; merge on 0.
- The tests read the hosts through one probe evaluation (`scripts/gate-probe.nix`), built once by nixos:qa.

## Gate runner: a host gating a branch it did not write

Fetch the branch (from its bundle when handed one) and add a fresh worktree at it, HEAD checked against the sha handed
over; `devenv shell -- true` in it first, or the hook shims use the main checkout's config.

Movers, two forms. `just parity` without BASE compares with the merge base with origin/main (the commit the branch was
cut from, or main as last merged in); passing a newer origin/main counts main's own commits as movers. The hand-off
form compares, per host, the branch head merged locally with current origin/main against current origin/main, so
main's own commits never show; it is what the gate runner reports. Parity's lines, per host, `node <host>` and
`deploy-settings`: `same`, `MOVED` (base:/tree: below), `ADDED`/`REMOVED`, `none` (no node).

No gate while that host is deployed or switched: `just deploy` takes no heavy lock, and the green is keyed on
`/run/current-system`, so a switch mid-run leaves its green unrecorded and the next push of that tree gates in full.

`gh` is not signed in on asus-b460m and msi-ms7758 (no `sam.workers.ghHostsFile` there): git pushes over SSH work,
`gh` (PRs, comments, reviews) fails; leave the PR text in a file for a host with a login to post.

## just deploy

`just deploy HOST` pushes from lenovo with deploy-rs (magic rollback; logs in as `deploy`, no password), with
`--skip-checks`. The deploy-rs client and the evaluations run as a system unit in the nix-daemon's slice (6G, no swap;
`scripts/nixwork_run.py` through deploy@127.0.0.1's sudo), outside user.slice. The scheduled gate runs the flake check
on main; a dirty tree or a HEAD not on origin/main is refused (`DEPLOY_UNGATED=1` breaks glass).

Then, whatever deploy-rs returned, it checks the target (`scripts/post-deploy-check.sh`: running, no unit in a restart
loop, condition-skipped units listed; `/run/current-system` = the system profile's generation; no home shadowing a
NixOS user unit, per the activation's `/run/shadowed-user-units`) and exits non-zero if any fails: a host left
degraded, looping, off that generation or with a shadowed user unit. deploy-rs rolls back a failed activation itself, and one that outlasts its node's `activationTimeout` (180 s, `deploy.activationTimeout` in
`flake-modules/hosts.nix`; asus 600 s, since an arm switch or rollback re-hashes a ~20 GB model in `paddock-verify`). A failed check rolls nothing back, and a host degraded for an unrelated, pre-existing reason
fails every deploy: read `systemctl --failed` on the target.

Every user of lenovo's `system-nixwork.slice` (6G) other than nix-daemon's own builds takes the deploy lane first:
`scripts/nixwork_run.py`, and so every `just deploy` and `just dry-activate` evaluation, holds an exclusive flock on
`/run/deploy/lane.lock` (`hosts/lenovo-21CB001PMX/configuration.nix`, root 0644: a flock needs only a read-only
descriptor, so lukas and root both take it) for as long as its unit runs, waits up to an hour for it, and says so
(`nixwork: waiting for the deploy lane (pid …)`). Two evaluations never share the slice's 6G (#1594: a deploy
OOM-killed at 4.4G beside a reviewer's evaluation). Without the file (a host that does not declare it) it runs
unlocked and says so. nix-daemon's builds in the slice do not take it.

A deploy of a HOST already being deployed is refused at once (`result=locked`, naming the holder); one of another host
waits while one runs deploy-rs (a Pi's build on a cache miss included), up to `DEPLOY_LOCK_WAIT` s
(default 1800; `result=waited`, or `result=lock-timeout`).

### The daily deploy

lenovo's user timer daily-deploy (once a day at 08:50, after the 08:30 weekday wake of msi and asus, option `homelab.dailyDeploy.calendar`,
`modules/homelab/daily-deploy.nix`, `pkgs/daily-deploy`; off with `homelab.dailyDeploy.enable = false`) deploys
origin/main's current head by sha, no green full gate required (owner, 9 Dec: a merged head is deployed at once, the
scheduled gate is only a backstop); nothing only when the scheduled gate's last run failed on exactly that head.

It runs `just deploy` to acer-swift, msi-ms7758, asus-b460m, black-pi in that order from its own checkout (black-pi
builds on lenovo, whose nix-daemon sends the aarch64 build to `sam.fleet.builder`, msi: it is skipped when msi is down
or powers off within the hour, and its deploy ends 5 min before msi's power-off), stopping at the first failure,
rollback or failed check. A down or current host is
skipped, msi and asus never after 20:30, lenovo never. After each it checks failed units; a deploy past its bound gets
SIGTERM to its process group, which stops its nixwork unit (`journalctl --user -u daily-deploy`).

Any system switch on lenovo re-enables the daily-deploy timer (a NixOS-declared user timer,
`modules/homelab/daily-deploy.nix`). With its one 08:50 run, a GPU window on msi or asus that opens later that day no
longer collides with it; only a window open across 08:50 still stops it (`systemctl --user stop daily-deploy.timer`).
Every other PR is deployed by hand with its live check.

### The wake timers

lenovo's system timers `msi-wake` and `asus-wake` (`modules/core/power-schedule.nix`) are re-armed with
`systemctl daemon-reload` only, never restarted: a restart fires an elapsed `OnCalendar` at once, and on 14 Dec one
woke msi and asus at 07:09, outside their window.

### The Pis

CLAUDE.md's deploy block has one line per host; the Pis need more.

- black-pi: `deploy.remoteBuild = false` (#1514 step 18): deploy-rs builds on lenovo, whose nix-daemon sends the
  aarch64 build to msi (`sam.fleet.builder`, binfmt) over ssh-ng, only inside msi's window
  (modules/core/remote-builds.nix); outside it black-pi's deploy cannot build. The Pi substitutes from acer's and
  lenovo's caches (sam.fleet `storeCacheCaller`).
