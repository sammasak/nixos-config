# 0056: Alertmanager's file escapes `$`

## Context

Upstream services.prometheus.alertmanager passes the configuration through envsubst.

## Decision

A literal `$` in the configuration is written `$$`.

## Consequence

A template or regex with `$` survives envsubst.
