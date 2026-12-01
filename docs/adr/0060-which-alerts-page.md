# 0060: Not every alert pages

## Context

Some alerts exist for machines or for the alert list, not for the phone.

## Decision

Watchdog pages no one: lenovo's cluster-watchdog reads it from /api/v2/alerts. A rule's notify="none", or
severity="info", keeps it in the alert list and off the phone.

## Consequence

A rule chooses whether it pages by its labels.
