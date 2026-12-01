# 0104: Power timers never catch up

## Context

A host may be off, or booted at an odd hour, when a power edge passes.

## Decision

The wake, poweroff and quiet-edge timers have no catch-up: a weekend boot of the waker must not wake a window host, a
host off at `off` is already where it should be, and night-quiet sets the state from the clock at boot.

## Consequence

Only a real scheduled tick acts; a missed edge is not replayed.
