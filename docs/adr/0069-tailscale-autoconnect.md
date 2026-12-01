# 0069: Tailscale prefs through upstream tailscaled-set, the auth branch stays our own

## Context

`modules/homelab/tailscale.nix` makes lenovo the tailnet's subnet router. Its `tailscale-autoconnect` unit carried
both the node's preferences (advertise the LAN, accept routes, Tailscale SSH) and the login, as a bash script that
explained itself in comments. The pinned nixpkgs (`fe13242281a67641c0102cdb1087f0ebe586c7df`) offers
`services.tailscale.extraSetFlags` (`tailscaled-set`, `nixos/modules/services/networking/tailscale.nix:237-250`) and
`authKeyFile`/`extraUpFlags` (`tailscaled-autoconnect`, the same file :183-235).

## Decision

- **Preferences: upstream.** `extraSetFlags` holds the three flags; `tailscaled-set` applies them each time
  tailscaled starts. The autoconnect no longer reapplies them on a Running node.
- **Login: ours.** Upstream's autoconnect sends the stored key on any NeedsLogin, NeedsMachineAuth or Stopped,
  which stomps a pending interactive re-auth after node-key expiry (966a667c), and it is a notify unit that fails when
  the key is dead. Ours waits for the backend to settle and keeps the key away when an AuthURL is pending.
  `extraUpFlags` applies only with `authKeyFile`, so it does not serve either.
- **The `tailscale up` repeats `extraSetFlags`.** `tailscale up` refuses to run when it would silently reset a
  preference set before, so the login passes the same list.
- **Operator states exit 0.** A pending re-auth and a rejected key page `sam.fleet.pageUrl` and exit 0: a failed
  wanted unit is started by every switch, and a failure there fails the activation, which the rebuild trigger rolls
  back. The page and the journal carry the signal.
- **`restartIfChanged = false`.** For the same reason a switch does not restart the unit; a change applies at the
  next boot or `systemctl restart tailscale-autoconnect` (restart, not start: RemainAfterExit keeps it active).
- **An enable.** `homelab.tailscale.enable`, set by the homelab-server role; importing the module turns nothing on.

## Consequences

- A switch that adds `tailscaled-set` does not start it; it runs with the next tailscaled start. The preferences on
  a running node are already the ones the old autoconnect set.
- The autoconnect's failure paths are those of 966a667c minus the reapply branch; `scripts/test-tailscale.py` holds
  the flags, the single `tailscale up` and the unset `authKeyFile`.
