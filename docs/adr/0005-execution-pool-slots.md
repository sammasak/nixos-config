# 0005: Execution pool slots

## Context

The execution pool (homelab.execPool, docs/records/execution-pool-contract.md) runs task text in slots that share
one environments.slice and the host's heavy and light work locks.

## Decision

- Slots pool1..poolN are dev-environment instances with no agent and no prompt, so the core's pool ceiling, reserves,
  reset and retire apply; the core asserts over-reservation. The count changes in a reviewed deploy; a task takes a
  slot and dev-env-reset@<slot> releases it. A host's own forced instances may drop slots. Light slots get a CPUQuota on
  container@<slot> only while declared and not paused: otherwise the unit would have a quota and no ExecStart.
- A slot's reset runs once per task turn, so a drop-in of the shared template's instance lifts systemd's start limit
  (a systemd.services entry would also set its PATH).
- Evaluations take the light lane; compiles and programs that may need more take heavy (pool-merge-check: heavy, then
  light). A caller holding its locks sets WORK_LOCKS_HELD=1. A heavy program in a light slot is refused at once with
  exit 77. A slot waits at most 900 s for the light lock, else fails its turn with rc 75; it does not wait on the
  scheduled gate's scheduled-gate.lock (scripts/test-pool-merge-check.py). nix build's lane evaluates under the
  lock and builds outside it, in the forms it parses; any other form runs whole and unlocked. nix-build is the one
  exception to "compiles take heavy": it runs wholly under the light lock, its build included. Splitting it meant
  re-parsing its argument grammar, and a flag the parser missed went to the wrong half (#1076). `nix-build --dry-run`
  under the lock and then the build would evaluate twice, with the second, unlocked evaluation at the same peak. The
  cost: a slot's nix-build that builds for longer than 900 s holds the light lock past every other holder's wait, so
  the other slots' evaluations fail their turns with rc 75, and so do the host's capped holders (the push hook's
  evaluation). No script in this repository calls nix-build; a slot builds with nix build. devenv's
  evaluation is warmed under the lock and stamped by its warm key.
- CARGO_BUILD_JOBS is one per reserved GiB, about a rustc's peak, so a compile stays in the slot's reserve; `-j`
  overrides it and MemoryMax stays the hard bound. It is set in systemd's DefaultEnvironment, because the runner's
  systemd-run steps get a filtered environment and globalEnvironment sets only declared units' Environment=.
- A slot runs task text, so it gets none of the host user's groups (wheel, kvm, input) and no sudo, whose setuid
  wrapper is host root's in a slot without privateUsers (mkForce over core/users.nix and rootInGuest).
- Each task's fetches use a cache no earlier task planted, each attempt's workspace is throwaway, and the guest
  record spool is the guest user's own, not an attempt's HOME. Only pool-wait is on the guests' PATH. Slots send
  Claude telemetry per worker, for ClaudeCompactionLoop.

## Consequence

A slot's memory is bounded by MemoryMax and its compiles default to its reserve; a task's nix fetch cache and attempt
workspace hold nothing an earlier task planted.
