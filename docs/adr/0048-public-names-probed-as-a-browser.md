# 0048: Public names are probed as a browser reaches them

## Context

A service can be up on its host and still broken for a user behind Caddy on acer, and Authentik's Postgres has no
exporter.

## Decision

The blackbox exporter probes each public name over HTTPS through Caddy, expecting what a browser gets: forward auth
redirects to Authentik, the LLM ingress serves /v1 alone behind a project key, and Alloy's OTLP receiver refuses a
request without a bearer token. A dead Postgres shows as AppDown on auth.

## Consequence

Probe failures mean a user-visible failure; a service's internal state needs its own exporter.
