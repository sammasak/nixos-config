# 0006: Worker guest configuration

## Context

Guests are headless NixOS containers on a runtime host (modules/workers/default.nix, docs/nspawn-workers.md),
reached over ssh from the host's Herdr.

## Decision

- A guest evaluates on the host's nixpkgs instance, set as `_module.args.pkgs` with mkForce: `nixpkgs.pkgs` would
  refuse core/system.nix's nixpkgs.config and re-instantiate under overlays. A guest-side nixpkgs.overlays is refused
  by an assertion and its nixpkgs.config is ignored.
- Guests run no session server, firewall behind the veth or gpg-agent, and no weekly repo-sweep (it would reclaim
  the agent's clones). SSH keepalives hold a GitHub connection through a pre-push gate's idle minutes, which GitHub
  would drop.
- nativeOtel is off: telemetry goes through the instance's telemetry option to the host's relay, which adds the token
  and keys its rate limit on the stamped header, never the guest's. The relay's path is matched exactly, as Caddy's
  matcher ignores case and merges slashes.
- homelab.execPool.monitoring gives guests black-pi's query endpoints read-only, by path and method; escapes, dot
  segments, doubled slashes and backslashes are refused, as Caddy matches the decoded path and the upstream reads the
  raw one.
- A guest ships only the guest record kinds (metrics/records.json, held equal by scripts/test-guest-records.py): a
  guest never deploys, records deliveries or sweeps the host's trash.
- The guest user is uid 1000 when the host's user declares none (mutableUsers leaves it undeclared and the first
  normal user is allocated 1000), and the resolver is the LAN's, as msi's own resolv.conf can hold only an IPv6 RA
  server.
- Pi goes through the gateway, which holds the provider keys, with the host's project key in the proxy; its settings
  are copies, as Pi rewrites them. For the 32K local model Pi reserves 6144 tokens and keeps 8000 recent ones, not its
  default 20000, which were re-prefilled cold after each of 7 compactions on asus; with these, one was (sammasak/paddock
  asus/ssd-expert-backing, "Pi on the pinned serve").
- The egress proxy binds every address, so an early start is no bind failure; the firewall and remote_ip admit only
  the listener's `from`. It never sees /run/secrets.d and gets its own secret as a credential. LoadCredential copies
  the Claude token at start, so the sops secret restarts the proxy. The restart is keyed on the instances using the
  route, not on the secret's presence, which would read sops.secrets, the option being defined.

## Consequence

A guest takes its nixpkgs and its credentials from the host; it holds no host secret beyond the bound credentials.
