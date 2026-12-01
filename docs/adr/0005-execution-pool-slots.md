# 0005: Execution pool slots

## Context

The execution pool (homelab.execPool, docs/records/execution-pool-contract.md) runs task text in slots that share
one environments.slice and the host's heavy and light work locks.

## Decision

- Slots pool1..poolN are dev-environment instances with no agent and no prompt, so the core's pool ceiling, reserves,
  reset and retire apply; the core asserts over-reservation. The count changes in a reviewed deploy; a task takes a
  slot and dev-env-reset@<slot> releases it. A host's own forced instances may drop slots; only a declared, running
  slot gets a reset quota unit.
- A slot's reset runs once per task turn, so a drop-in of the shared template's instance lifts systemd's start limit
  (a systemd.services entry would also set its PATH).
- Evaluations take the light lane; compiles and programs that may need more take heavy (pool-merge-check: heavy, then
  light). A caller holding its locks sets WORK_LOCKS_HELD=1. A heavy program in a light slot is refused at once with
  exit 77. A slot waits for the lock as long as the scheduled gate's TimeoutStartSec (held equal by
  scripts/test-pool-merge-check.py), else fails its turn with rc 75. nix-build is split into nix-instantiate under
  the lock, then a build of those drvs; devenv's evaluation is warmed under the lock and stamped by its warm key.
- Cargo jobs are one per reserved GiB, set through DefaultEnvironment (the runner's systemd-run steps read it, not
  globalEnvironment). A slot gets none of the host user's groups and no sudo (mkForce over core/users.nix).
- Each task's fetches use a cache no earlier task planted, each attempt's workspace is throwaway, and the guest
  record spool is the guest user's own, not an attempt's HOME. Only pool-wait is on the guests' PATH.

## Consequence

A slot cannot outgrow its reserve or starve the host, and a task sees nothing an earlier one left.
