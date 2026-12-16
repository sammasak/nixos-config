# 0019: The memory limit is the pool's, not the instance's

## Context

Instances share one environments.slice. An instance MemoryMax killed a build at 6G in a 10G pool with one instance
running.

## Decision

An instance has only its reserve, as MemoryMin and MemoryLow (MemoryLow alone was given up once a neighbour had
nothing to reclaim, taking an idle instance to 59M). No MemoryHigh: a runaway would stall the pool instead of reaching
the limit. Swap is capped at a quarter of the pool: zram is charged to no cgroup, and at half the pool a runaway took
msi into a host-wide OOM. Containers run in environments.slice, with mkForce over the stock machine.slice. Past the
pool the kernel kills the largest process in the slice; the guest runs no oomd.

## Consequence

One runaway is killed, not the host.

## Amendment (2026-12-16, #1195)

Still no MemoryHigh on the pool. On acer the guests, the gate's heavy.slice and the builds together exceeded what the host
services leave, and acer thrashed on zram for about 4 min before a global OOM. The pool and heavy.slice are now
ManagedOOMMemoryPressure=kill: systemd-oomd kills inside them once their pressure holds above 60% for 30 s, which
bounds a stall where a MemoryHigh would have prolonged it. acer's pool has no MemoryLow, so host services win host-wide
reclaim.
