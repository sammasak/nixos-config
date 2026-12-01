# 0055: The Authentik scrape drops the outpost's request histogram

## Context

Authentik's loopback listeners are scraped through the edge's metrics site (edge.nix). The embedded outpost labels its
request histogram with the client's HTTP method, so any client could add series.

## Decision

No panel reads the outpost's metric families (`authentik_outpost_.*`), its request histogram among them, so they are
dropped, and a sample_limit fails a scrape that grows anyway.

## Consequence

A client cannot grow black-pi's series count through Authentik.
