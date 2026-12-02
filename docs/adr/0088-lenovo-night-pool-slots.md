# 0088: lenovo lends two pool slots at night

## Context

The owner asked for lenovo to run pool slots like acer and msi, only at night (1 Dec 2026). lenovo is the control
plane: AdGuard (the fleet's DNS), the coordinator's sessions and the deploys; its memory budget had 259M left.

## Decision

`homelab.execPool.claimWindow` (start, end) adds two daily timers, `exec-pool-claims-open` and
`exec-pool-claims-close`. The runner claims while the close timer fires before the open one next (a host booted inside
the window finds it open), and uses the close timer as a power window's off timer: claims stop 900 s before it and the
running attempt is drained 600 s before it, as before msi's poweroff (ADR 0036). No timer stops a unit.

`services.devEnvironments.pool.expendable = 500` (modules/workers/core.nix) puts lenovo's whole worker tree in
`environments.slice` at OOMScoreAdjust 500: every container of the pool and every service named dev-env-*,
dev-environments-*, exec-pool-*, worker-*, shunt-metrics-guest-* or nav-metrics-guest@, so a helper added later
joins it without a host edit. The slice holds MemoryMax 10G, MemoryHigh 9G, MemorySwapMax 2.5G (the pool's usual
quarter) and CPUWeight 50, and no MemoryLow or MemoryMin, so the kernel reclaims nothing elsewhere to keep the pool's
memory. systemd-oomd kills in the slice at 40 % memory pressure, before it kills in user.slice (the coordinator's
sessions) at 80 %. The slice does not fit the budget beside the user slice and the daemon, so `sam.memory.expendable`
leaves it out of the sum, and evaluation fails while a unit in it runs at an OOMScoreAdjust of 0 or less. AdGuard and
sshd keep their floors and run at -900.

Each slot runs in its own uids, because lenovo's user is a trusted Nix user holding the deploy key, and its guard also
blocks 100.64.0.0/10, the tailnet lenovo routes.

## Consequence

When memory runs short, oomd and then the kernel kill a slot's process before a coordinator session, AdGuard or sshd;
the worst case is a killed turn. Both containers stay up, idle, outside the window; their resident memory is to be
measured after the first deploy. A daytime reboot claims nothing until 21:00.
