# 0034: Pool runs have no systemd timeout

## Context

A session turn has no bound of its own: the owner may work in its pane for hours. A systemd stop would kill the helper
with the turn's work in the dock and quarantine the slot.

## Decision

exec-pool-exec@ has TimeoutStartSec infinity. The helper bounds every step itself, the park's push included: each
stretch of agent work at most timeoutSecs with no transcript write or running job, four of them with no pause, and
each pause at most idleGraceSecs.

## Consequence

A hung helper is ended by its own bounds or the drain, never by systemd.
