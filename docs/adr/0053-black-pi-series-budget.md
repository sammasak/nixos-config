# 0053: black-pi's series budget

## Context

black-pi's Prometheus shares an SD card and little memory with Loki.

## Decision

Black-pi keeps its series count near 20k, under a GOMEMLIMIT of 400 MiB: the systemd collector keeps only the failed
unit_state series (five per unit, the rest feed no panel), and GPUs are scraped every 10 s, about 15 series a board,
as their load changes within seconds.

## Consequence

A new high-cardinality family needs its budget stated; a dropped series needs a new panel to come back.
