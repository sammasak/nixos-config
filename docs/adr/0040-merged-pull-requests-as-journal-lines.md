# 0040: Merged pull requests are journal lines, not metrics

## Context

The pool dashboard's merged-sessions table needs each session branch's merged pull requests, and their ids must not
become metric labels.

## Decision

A unit writes one journal line per merged pull request, which the dashboard reads from Loki. It runs as an
exec_pool_submit client whose gh login finds the pull requests, and the listing in its state directory makes each pull
request one line. It covers 200 sessions with one gh call each (about 155 s at the median 0.77 s), under a 600 s
timeout.

## Consequence

Ids stay out of metric labels; one stalled gh call can use the whole run.
