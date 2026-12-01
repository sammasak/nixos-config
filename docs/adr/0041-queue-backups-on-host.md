# 0041: Queue backups stay on the host

## Context

The queue's nightly dump guards against a bad write or migration.

## Decision

The dump stays on the host, like open-webui's; lenovo pulls only Authentik's dump (authentik-offhost.nix).

## Consequence

A dead disk loses the queue's history.
