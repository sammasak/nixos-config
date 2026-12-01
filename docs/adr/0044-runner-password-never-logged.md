# 0044: The runner role's password reaches no command line or log

## Context

With remote runners, the exec_pool_runner role logs in by scram with a password from sops, and PostgreSQL logs a
failed statement with its text.

## Decision

A oneshot after postgresql-setup sets the role's scram verifier from the sops password: psql reads the value from the
unit's credential, so it is on no command line, and the session logs no statement, as a failed ALTER would print the
password in the server log.

## Consequence

Setting or rotating the password leaves no copy outside the credential; a failed setting shows only as the unit's
failure.
