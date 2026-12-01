# 0037: Pool units never restart mid-run

## Context

A restarted runner or attempt unit would run the attempt again or lose it to review.

## Decision

exec-pool-exec@ is not restarted by a switch (the run directory refuses a rerun too) and has no start limit, as it
starts once per task turn and a burst of fast failures would otherwise fail the unit. The runner's runtime directory,
holding the manifest and the cancel marker of a run its helper still runs, is preserved, so a restarted runner takes
the run over. The runner's database password has no restartUnits: a rotation waits for an idle restart.

## Consequence

A switch never reruns an attempt, a restarted runner takes its run over, and a password rotation waits for an idle
restart.
