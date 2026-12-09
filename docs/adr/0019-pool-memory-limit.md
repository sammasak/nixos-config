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

## Amendment (#1316)

With up to 12 concurrent jobs on msi's 10G pool, the pool-wide kill could take any slot. A pool host's container
units now carry MemoryHigh and MemoryMax, derived per running instance (reserve plus an equal share of the unreserved
pool, and a quarter above), so a runaway is throttled and killed inside its own slot. A lone instance's ceiling is the
pool, which keeps the 6G kill above from recurring.
