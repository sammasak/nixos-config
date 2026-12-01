# 0032: The pool runner holds no host privilege

## Context

The pool runner (modules/homelab/exec-pool-runner.nix, pkgs/exec-pool/src/runner_main.rs) claims tasks for its slot
and must start the slot's attempt and reset units, which run as root.

## Decision

One exec-pool-runner-<slot> per slot runs as the queue's peer role, or as exec_pool_runner over scram against another
host's queue, in a sandbox with no host privilege. A polkit rule lets it start only its slot's exec-pool-exec@ (root,
which runs the task in the guest as its user and holds no queue access) and dev-env-reset@ (which keeps every one of
its refusals), and clear a refused reset's failed state: the slot is quarantined in the queue instead, so the host is
not left degraded. Its MemoryMax of 256M holds a session transcript (up to 32 MiB) at a claim and a park.

## Consequence

A compromised runner can run tasks in its own slot and nothing else on the host.
