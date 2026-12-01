# 0078: SSH keeps a GitHub push connection alive

## Context

A pre-push gate runs for minutes with the push connection idle, and GitHub closes it ("closed by remote host").

## Decision

The ssh client config sets keepalives for github.com, ordered with mkOrder 1400: after other modules' plain lines,
which a Host line here would otherwise scope to github.com (a guest's global ServerAliveInterval,
modules/workers/default.nix), and before the catch-all.

## Consequence

Long pre-push gates do not lose their push; modules adding plain ssh lines must not be ordered after this one.
