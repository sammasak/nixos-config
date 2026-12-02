# 0085: lenovo lends two pool slots at night

## Context

The owner asked for lenovo to run pool slots like acer and msi, only at night (1 Dec 2026). lenovo is the control
plane: AdGuard (the fleet's DNS), the coordinator's sessions and the deploys; its memory budget had 259M left.

## Decision

`homelab.execPool.claimWindow` (start, end) adds two daily timers, `exec-pool-claims-open` and
`exec-pool-claims-close`. The runner claims while the close timer fires before the open one next (a host booted inside
the window finds it open), and uses the close timer as a power window's off timer: claims stop 900 s before it and the
running attempt is drained 600 s before it, as before msi's poweroff (ADR 0036). No timer stops a unit.

lenovo's worker tree (containers, runners, helpers, the egress proxy) runs in `environments.slice`: MemoryMax 10G,
MemoryHigh 9G, MemorySwapMax 2G, CPUWeight 50, each unit at OOMScoreAdjust 500. The slice does not fit the budget
beside the user slice and the daemon, so `sam.memory.expendable` leaves it out of the sum, and evaluation fails while a
unit in it runs at an OOMScoreAdjust of 0 or less. AdGuard and sshd keep their floors and run at -900.

Each slot runs in its own uids, because lenovo's user is a trusted Nix user holding the deploy key, and its guard also
blocks 100.64.0.0/10, the tailnet lenovo routes.

## Consequence

When the host runs out, the kernel kills a slot's process before a coordinator session, AdGuard or sshd; the worst
case is a killed turn. A daytime reboot claims nothing until 21:00.
