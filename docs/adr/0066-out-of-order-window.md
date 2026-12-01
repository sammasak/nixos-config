# 0066: Late samples within a minute are kept

## Context

A pushed request replayed after a retry lands behind newer samples of the same series.

## Decision

storage.tsdb.out_of_order_time_window is 1 minute, so a replayed in-flight request younger than that is kept.

## Consequence

Retries never drop data younger than a minute; older out-of-order samples are refused.
