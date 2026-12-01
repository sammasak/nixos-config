# 0036: Runners drain before a poweroff or a deploy

## Context

Hosts with a power window power off on a timer (power-schedule.nix), and a deploy restarts units under the runners.

## Decision

drainSecs before the poweroff the runner stops the running attempt: a session turn parks and pushes its work, a
one-shot run goes back to the queue; drainSecs covers the step's 60 s stop, the park's push and the reset. A claim
must only start its run ahead of the drain (claimSecs is drainSecs plus 300 s). The deploy recipe runs
`exec-pool-drain on [SECS]`, which writes the request every runner reads beside its runtime directory, held until
`off` or SECS pass, and `wait SECS [ONE_SHOT_SECS]`, which returns once no slot's helper runs except a one-shot run
past ONE_SHOT_SECS (it cannot park and rides the deploy through), or exits 1 at SECS, naming what it waits on every
half minute. Its first sleep covers a claim taken just before the request.

## Consequence

A poweroff or deploy never kills a turn's unpushed work; a long one-shot run may survive a deploy.
