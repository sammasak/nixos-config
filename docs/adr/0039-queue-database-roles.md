# 0039: The queue's database roles are always declared

## Context

Migrations grant to the exec_pool_runner role (0004) whether or not remote runners are on.

## Decision

The exec_pool_runner role is declared with remoteRunners off too, disabled, so every migration's grant finds it.

## Consequence

Turning remote runners on needs no migration.
