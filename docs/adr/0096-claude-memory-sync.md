# 0096: Claude's auto-memory pushed hourly from lenovo

## Status

Accepted on 14 December 2026.

## Context

The coordinator's auto-memory (`~/.claude/projects/-home-lukas/memory` on lenovo) is a clone of the private
`sammasak/claude-memory`. Without a push it is lost with lenovo's disk. The files are written by agents, so one
could carry a token pasted into a session.

## Decision

`sam.claude.memorySync.enable` (lenovo only) adds an hourly user timer running `claude-memory-sync`, a
`writeShellApplication` of a dozen git commands: when `git status --porcelain` is non-empty it stages everything,
refuses and unstages when a line the staged diff adds matches a GitHub, ntfy, age, PEM private key or Anthropic key
pattern (logging file names, never the match), else commits `memory: <date>` as sammasak. Whenever the branch is
ahead of its upstream it runs a plain `git push`, so a commit whose push failed goes out on the next run. It never
forces. Restore is a `git clone` (`docs/new-host.md`).

## Consequences

One shell writer, admitted through the glue ratchet's allow rows in #1465 and now held by the glue ratchet at its
merge-base count; it retires when the sync moves into a typed tool or the memory stops being a git repo.
