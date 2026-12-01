# 0055: Prometheus's start waits for /-/ready

## Context

A bad flag or a slow head load restarts Prometheus without anyone seeing it.

## Decision

ExecStartPost polls /-/ready within a probe budget, and TimeoutStartSec covers it.

## Consequence

A Prometheus that cannot come up fails the switch, and so the deploy.
