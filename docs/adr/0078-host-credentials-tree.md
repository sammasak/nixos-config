# 0078: Operator credentials are per machine, apart from homelab secrets

Superseded 2026-12-16 by nixos-config#1514 step 11: `sam.hostSecrets` and `homelab.secrets` are gone; each consumer declares the secret it reads, and `modules/core/sops.nix` sets the age identity on every host with a secret. The rest is the decision as it was taken, kept as history.

## Context

Some credentials belong to the operator's machines whatever their homelab role (modules/core/sops.nix), while service
secrets (Cloudflare, Tailscale) belong to homelab roles (the homelab sops module, deleted in step 11).

## Decision

`sam.hostSecrets` holds the per-machine credentials on the hosts that enable it, not naked-pi. The Claude OAuth token
is declared here, read by the devTools fish init, the coordinator wake-up and the workers' egress proxy, whose own
restartUnits would otherwise leave it without its sopsFile. The Pi project key for acer's llm-gateway is here too:
Pi's `homelab` provider reads it at request time and it holds no provider key, so every pi host may hold it.

## Consequence

A machine credential does not depend on a homelab role; one homelab module cannot declare it alone.
