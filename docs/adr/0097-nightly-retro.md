# 0097: A nightly Fable retro on lenovo

## Status

Accepted on 14 December 2026, the owner's request.

## Context

The owner wants a nightly look back over the day, retro style, across logs, metrics, merged work and the
coordinator's checkpoints, with a plan for what to improve during the night. It must cost one Claude run a day,
never wake msi or asus, and never act on what it reads.

## Decision

`sam.claude.nightlyRetro.enable` (lenovo only) adds a user timer at 23:00 (`Persistent = false`: a missed night is
skipped, not caught up) running `claude-nightly-retro`. It first closes the `retro-*` workspaces it recorded on earlier
nights (workspace, pane and label in `$XDG_STATE_HOME/nightly-retro/workspaces`). A recorded workspace is closed
only when `herdr workspace get` still shows its recorded `retro-*` label (an id Herdr reused after a restart is
dropped, never closed) and the agent in its recorded pane is idle, done or gone; one still working or blocked is
kept. A second run on the same day labels its workspace `retro-<MMDD>-<HHMM>`. It then creates a Herdr workspace `retro-<MMDD>` in
`$HOME` (pre-trusted), runs `claude-nightly-retro-agent` there with `herdr pane run`, and renames the detected agent
to the label. Once the agent is registered it starts a transient user unit `claude-nightly-retro-close-<workspace>`
(`systemd-run --no-block`, oneshot): `herdr agent wait <pane> --until done` for up to 12 hours, then, only on that
success, `herdr workspace close <workspace>` as its `ExecStartPost` (#1977); a retro still working, blocked or seen
(idle) is left for the next night's sweep. The agent wrapper reads the long-lived token from `/run/secrets/claude_oauth_token` into
`CLAUDE_CODE_OAUTH_TOKEN` (the interactive login does not work headless; the token never reaches a command line or
pane text) and execs `claude` as `claude` (Herdr detects it by argv[0]) on `claude-fable-5-1` in plan mode with
`--allowedTools=Bash,Read,Grep,Glob,WebFetch,WebSearch,Agent`, on
`modules/programs/cli/claude-code/nightly-retro.md`. Fable chooses what to review in the last 24 hours, never
contacts msi or asus at night, does not call ExitPlanMode, posts the retro and plan to nixos-config#1195 signed as the
retro, and sends a 10-line summary to the coordinator pane between `<<<BEGIN RETRO-DATA>>>` markers, as data.

## Consequences

One run of the owner's Claude allowance a day, no polling. Two shell writers (the launcher and the agent wrapper) held by rows under `scripts/glue-ratchet/`; they
retire when the retro moves into a typed tool or is dropped.
