# 0107: nix reads its access token from a sops secret, softly

## Context

nix must fetch private flake inputs, and the token's file is a recipient-rule matter in secrets/.sops.yaml.

## Decision

The token decrypts to /run/secrets/nix_access_token, which nix.conf includes at runtime with a soft include, so nix
does not fail before sops activates on first boot. It lives under secrets/homelab/ for the `homelab/*.yaml` recipient
rule, not because it is a homelab service secret.

## Consequence

Moving the file breaks decryption until the recipient rule moves with it.
