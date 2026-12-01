# 0038: The queue refuses repositories a slot cannot push to

## Context

A task for a repository no slot can push to would fail only at its end.

## Decision

The queue host writes its repository list to /etc/exec-pool/repos, and `exec-pool submit` and `start` refuse any
repository not on it. Every slot host's list must hold at least the queue's.

## Consequence

A misrouted task is refused at submit; a slot host with a shorter list fails that task's push.
