# 0069: Deploy closures are signed by lenovo's key

## Context

deploy-rs pushes closures from lenovo as the `lukas` SSH user, and acer trusts only `root` (`trusted-users = [ "root"
]`).

## Decision

Every host trusts lenovo's closure-signing key (nixos-config-1) beside nix-community's cachix key; NixOS adds
cache.nixos.org and its key itself. A closure signed by lenovo's key is accepted without trusting the pushing user.

## Consequence

Workers stay untrusted users; a pushed closure not signed by a trusted key is refused.
