# 0067: Fields of the user config are declared in the profile

## Context

lib/users.nix supplies `sam.userConfig` (set in flake-modules/nixos-configurations.nix), and the strict profile
rejects unknown fields.

## Decision

Every field lib/users.nix adds is declared in modules/core/system.nix's option.

## Consequence

A new user field fails evaluation until it is declared.
