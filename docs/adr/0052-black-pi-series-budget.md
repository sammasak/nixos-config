# 0052: black-pi's series and storage budget

## Context

black-pi's Prometheus shares an SD card and little memory with Loki.

## Decision

Retention is 15 days, capped at 1500 MB (the projection is 0.8 to 1.1 GB, and the cap keeps the card's 3 GB root
floor). GOMEMLIMIT is 400 MiB for about 20k series. The systemd collector keeps only the failed unit_state series
(five per unit, the rest feed no panel), and GPUs are scraped every 10 s, about 15 series a board, as their load
changes within seconds.

## Consequence

New high-cardinality families need their budget stated; dropped series need a new panel to come back.
