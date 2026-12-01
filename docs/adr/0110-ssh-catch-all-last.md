# 0110: The ssh catch-all comes after per-host exceptions

## Context

ssh keeps the first value it reads for an option, and every client must check host keys strictly.

## Decision

The fleet's `Host *` block (StrictHostKeyChecking yes, UpdateHostKeys no) is added with mkAfter, so a per-host
exception another module adds to extraConfig stays ahead of it. The whole of extraConfig precedes nixpkgs' generated
"Host *", and a user's own config precedes both.

## Consequence

A module can override the fleet's ssh defaults for a host by adding its block; a user's config overrides everything.
