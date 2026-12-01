# 0065: Prometheus retention is capped by size

## Context

black-pi's Prometheus shares an SD card with Loki, whose root must keep a 3 GB floor.

## Decision

Retention is 15 days and at most 1500 MB; the 15 day projection is 0.8 to 1.1 GB, so the size cap only bites if the
series count grows.

## Consequence

Past 1500 MB the oldest blocks go before 15 days; the card's floor holds.
