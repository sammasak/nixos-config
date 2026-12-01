# 0051: The blackbox exporter logs at warn

## Context

At info the exporter logs every redirect each probe follows, Authentik's login URLs included, into the journal and so
Loki.

## Decision

Both loggers are at warn: --log.level is the exporter's own, and --log.prober is the per-probe one (and
/probe?debug=true's trail). A failed probe still logs at error.

## Consequence

Loki holds probe failures, not every probe's trail.
