# 0003: Guests are the boundary for agent permissions

## Context

Workers run Claude unattended. Any Bash deny rule turns CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS off, and
bypassPermissions alone still stops at "Dangerous rm operation", where an unattended worker would wait forever.

## Decision

- The guest is the boundary: its Bash deny rules are mkForce [] and the variable is set. Force pushes still meet
  validate-bash and the pre-push guard, and a no-verify guard refuses a push that skips the gate. The rest is in
  docs/nspawn-workers.md, Permissions.
- Guests run their own claude-code pin (the stable channel), the first to read that variable; an assertion fails
  once the pinned nixpkgs carries it, so the pin is dropped then.

## Consequence

What an agent may do in a guest is set by the container, the egress proxy and the push filter (ADR 0001), not by
Claude's permission rules.
