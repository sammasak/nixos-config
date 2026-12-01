# 0040: The queue's schema migrates at start, bounded

## Context

postgresql.service is up before its ensureUsers setup runs, and a switch restarts postgresql-setup with no job on the
target, while migration 0002 grants to the role it creates.

## Decision

exec-pool-migrate runs after and requires both postgresql.target and postgresql-setup, with TimeoutStartSec 60, as a
held lock would otherwise stall the activation that starts it. The metrics unit requires it: a run before the schema
exists would fail, and a failed migrate leaves the textfile to go stale.

## Consequence

A stuck migration fails within a minute and shows as stale queue metrics.
