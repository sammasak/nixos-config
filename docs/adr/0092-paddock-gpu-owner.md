# 0092: One owner of asus's GPU at a time

## Status

Accepted on 11 December 2026.

## Context

asus has one RTX 3070, and paddock.service (modules/homelab/paddock.nix) holds it while it serves. On 11 December an
experiment runner took the card while paddock.service restarted. Each start failed on the busy GPU, and with
`RestartSec = 30`, `StartLimitBurst = 3` and `StartLimitIntervalSec = 600` the unit hit its start limit and stayed
failed. Paddock was down from 08:45 to 08:49.

## Decision

- **Paddock rides out a short contention.** `RestartSec = 90` and `StartLimitBurst = 5` within
  `StartLimitIntervalSec = 600` give five starts spread over about six minutes. A four-minute hold no longer
  leaves the unit failed. A missing model or a failed bind still ends as failed after those five starts, not as
  a restart loop. Staging and the shard sha256 check run once in the oneshot `paddock-verify.service`
  (`RemainAfterExit`, required by and ordered before `paddock.service`), so a restart does not re-hash and keeps
  this spacing; a failed check leaves Paddock stopped on a failed dependency, which starts no retry.
- **An experiment takes the card through systemd, not around it.** It runs as a transient unit that conflicts
  with Paddock:

  ```sh
  sudo systemd-run --uid=lukas --same-dir --wait --pty --collect \
    -p Conflicts=paddock.service -p After=paddock.service \
    -p 'ExecStopPost=-+/run/current-system/sw/bin/systemctl start --no-block paddock.service' \
    -- <command>
  ```

  `Conflicts=` with `After=` stops Paddock (SIGTERM drains the request in flight) before the command starts.
  `ExecStopPost=` starts Paddock again when the command exits, however it ends. The `+` runs that one command as
  root: under `--uid=lukas` polkit refuses a non-interactive `systemctl start`, and Paddock would stay down. The `-`
  makes a non-zero exit of that command not fail the experiment unit. It hides any refusal, a refused start during
  a poweroff included, so check that Paddock is active after an experiment. `--collect` unloads the unit even when
  the command failed, so the next run can reuse its name. Starting Paddock while the experiment runs stops the
  experiment, so the card has one owner either way. Paddock is down for exactly the experiment's runtime, and acer's
  gateway sees it unhealthy for that time.

## Alternatives

- **A declared unit (a template or a lease service) in the module.** Rejected: systemd-run already declares the
  same dependencies at the call, with no new unit, option or script.
- **A larger start burst alone.** Rejected: an experiment longer than the retry span still fails Paddock, and
  the two processes would fight over VRAM in the meantime.
