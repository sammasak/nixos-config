# 0030: A guest's killed user manager restarts

## Context

logind starts a lingering user's manager once per user object (`user_start_service_manager`, systemd 261
`src/login/logind-user.c`) and upstream's `user@.service` has no `Restart=`; its `BindsTo=` runs from the manager to
`user-runtime-dir@`, so a killed manager leaves `/run/user/<uid>` behind. Only a new login session starts it again (its
scope wants `user@<uid>`), and a pool slot has none. The container reload's `switch-to-configuration test` takes that
directory for a live manager, its user activation finds no bus and exits 4, and deploy-rs rolls the host back (#1090:
pool1 and pool4 on acer, killed in the pool's OOM).

## Decision

The guest's `user@` template gets `Restart=on-failure`, `RestartSec=5` and at most 3 starts in 10 minutes, the
container unit's own limit. A stop, logind's included, never restarts it.

## Consequence

A user manager killed in the pool is back within seconds, so the next deploy's reload finds its bus.

The start limit counts the boot's start too: a manager killed a third time within 10 minutes of its first start stays
failed with `start-limit-hit`. A plain start is then refused, nothing restarts it, and every reload of that container
fails (exit 4) until `systemctl -M <name> reset-failed user@<uid>` and `systemctl -M <name> start user@<uid>`.

A manager already dead when this is deployed is not started by it: the deploy's reload of that slot fails until the
manager is started by hand.
