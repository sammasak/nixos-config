# 0006: Worker guest configuration

## Context

Guests are headless NixOS containers on a runtime host (modules/workers/default.nix, docs/nspawn-workers.md),
reached over ssh from the host's Herdr.

## Decision

- A guest evaluates on the host's nixpkgs instance: a guest-side nixpkgs.overlays is refused by an assertion and its
  nixpkgs.config is ignored.
- No session server, firewall behind the veth or gpg-agent, and no weekly repo-sweep (it would reclaim the agent's
  clones). SSH keepalives hold a GitHub connection through a pre-push gate's idle minutes, which GitHub drops.
- nativeOtel is off: telemetry goes through the instance's telemetry option to the host's relay, which adds the token
  and keys its rate limit on the stamped header, never the guest's. The relay's path is matched exactly, as Caddy's
  matcher ignores case and merges slashes.
- Read-only monitoring for homelab.execPool.monitoring: black-pi's query endpoints by path and method only; escapes,
  dot segments, doubled slashes and backslashes are refused because Caddy matches the decoded path and the upstream
  reads the raw one.
- A guest ships only the guest record kinds (metrics/records.json, held equal by scripts/test-guest-records.py): a
  guest never deploys, records deliveries or sweeps the host's trash.
- The guest user is uid 1000 explicitly (mutableUsers leaves the host's uid undeclared), and the resolver is the
  LAN's, as msi's own resolv.conf can hold only an IPv6 RA server.
- Pi goes through the gateway, which holds the provider keys, with the host's project key in the proxy; its
  settings are copies, as Pi rewrites them. For the 32K local model Pi keeps 8000 recent tokens, not
  its default 20000, which were re-prefilled cold after each compaction on asus.
- The egress proxy binds every address, so an early start is no bind failure; the firewall and remote_ip admit only
  the listener's `from`. It never sees /run/secrets.d and gets its own secret as a credential.

## Consequence

A guest is configured by the host's flake alone and holds no host secret beyond the bound credentials.
