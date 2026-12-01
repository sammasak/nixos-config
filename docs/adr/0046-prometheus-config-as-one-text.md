# 0046: Prometheus's whole configuration is one text

## Context

Prometheus runs on black-pi through upstream services.prometheus (modules/homelab/monitoring/prometheus.nix). Its
structured options emit no `otlp` or `storage` section.

## Decision

The configuration goes through configText as one JSON document, so ruleFiles, scrapeConfigs and alertmanagers are not
read. promtool checks it, rule files included, at build.

## Consequence

A bad scrape, rule or section fails the build, not the running Prometheus; an upstream option set beside configText
has no effect.
