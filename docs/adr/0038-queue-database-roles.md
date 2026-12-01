# 0038: The queue's database roles are always declared

## Context

Migrations grant to the exec_pool_runner role (0004) whether or not remote runners are on.

## Decision

The role is declared with remoteRunners off too, disabled. With remote runners its scram verifier is set from the sops
password by a oneshot after postgresql-setup: psql reads the value from the credential, so it is on no command line,
and the session logs no statement, as a failed ALTER would print it in the server log.

## Consequence

Turning remote runners on needs no migration, and the password never reaches a log.
