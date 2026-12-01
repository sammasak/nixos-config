# 0075: Host secrets stay at sops-nix's default paths

## Context

sops-nix repoints the symlink directory to the new generation before it recreates a custom path's symlink inside it.

## Decision

Secrets read during a switch use the default path, which is in the generation before the switch.

## Consequence

A secret is never missing for a moment at a switch; a custom path would be.
