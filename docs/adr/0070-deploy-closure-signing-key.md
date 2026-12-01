# 0070: Deploy closures are signed by lenovo's key

## Context

deploy-rs pushes closures from lenovo as the `deploy` SSH user (modules/core/deploy-target.nix), which is an allowed
but not a trusted Nix user, and workers trust no login user (`sam.trustedNixUser.enable = false`).

## Decision

Every host trusts lenovo's closure-signing key (nixos-config-1) beside nix-community's cachix key; NixOS adds
cache.nixos.org and its key itself. A closure signed by lenovo's key is accepted without trusting the pushing user.

## Consequence

The deploy user and the workers stay untrusted; a pushed closure not signed by a trusted key is refused.
