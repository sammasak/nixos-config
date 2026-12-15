# 0093: Alert triage, step 1: a Herdr pane per critical page, verdict logged only

## Status

Superseded on 15 December 2026: alert triage was deleted (#1514, Fable decision 3: 3 triages in 14 days, none changed an outcome); pages reach the owner by Alertmanager's ntfy routing alone. The rest is the decision as it was taken, kept as history.

Accepted on 11 December 2026, the owner's design, first slice. The verdict is acted on since
0094-alert-triage-forwarding.md.

## Context

A page on `homelab-alerts` reaches the phone and nobody else. The owner wants an agent to look at each new
critical page first and say whether to ignore it or hand it to the coordinator or to the owner. That agent must
never act on the page's text, and a burst of pages must not open a burst of agents.

## Decision

On the ntfy host only (lenovo, asserted), `sam.herdr.alertTriage.enable` runs a user unit,
`ntfy subscribe --from-config`. It listens on `homelab-alerts` with `if: {priority: high,urgent}` (ntfy 2.30
client filters) and never on `homelab-urgent` or `homelab-watchdog`. For each message, ntfy runs a typed Python
driver, `modules/programs/cli/herdr/alert_triage.py`, which:

- Keeps only the known publisher shapes: Alertmanager's `[CRITICAL] <alertname>`, a failure page's untitled
  `<unit> failed on <host>`, and the workers' `Environment host`. It drops `[RESOLVED]`, other topics and
  anything below high.
- Under a flock, drops a topic and title seen in the last 4 h, and holds to 3 triages an hour, 10 a day and 2
  open panes.
- Opens a Herdr tab (`tab create --no-focus`) in a fixed, empty working directory
  (`~/.local/state/alert-triage/workdir`; a non-empty one is refused) and starts, in it, `claude --model sonnet
  --setting-sources project --strict-mcp-config --tools Read --allowedTools 'Read(./**)' --disallowedTools
  'Read(~/.ssh/**),Read(~/.config/sops/**),Read(//run/secrets/**),Read(~/.claude/**),Bash,Write,Edit,WebFetch'
  --permission-mode dontAsk`. It prompts the agent with the untrusted-data prefix, the contract (`triage.md`) and
  the alert JSON cut to 2 KB, with any "verdict" in it defused. It waits up to 15 min.
- Logs the last `VERDICT: ignore|coordinator|owner <summary>` line to the unit's journal and closes the tab. On
  a timeout or no verdict, it sends Escape and leaves the pane open. If herdr or claude is down, it logs one line.

The triage model is tool-less on purpose. The page body comes from anyone who can reach ntfy on the LAN or
the tailnet. A session that inherited `~/.claude/settings.json` would let that text steer Bash, Write and gh as
lukas. So the session loads no user settings, hooks, plugins or MCP servers, has Read as its only built-in tool,
and runs in dontAsk, so anything not allowed is denied without a prompt. The incident-investigator agent is not
used: its method is Bash. The verdict is a judgement of the alert text alone. A later slice may let the driver,
not the model, attach a fixed read, such as `systemctl --failed` for the named host. On the first run, the driver
accepts Claude Code's workspace-trust dialog for that one directory, and only when the dialog names it.

Panes left open by a timeout count against the cap of 2. A page dropped for that logs `panes stuck` and
increments `alert_triage_stuck_drops_total`, exported with `alert_triage_open_panes` to node-exporter's
textfile directory `/var/lib/alert-triage-metrics`.

Nothing is forwarded in this slice. ntfy runs commands one at a time, so a second page waits behind a triage in
progress. `checks.alert-triage` asserts the topic, the filter and lenovo-only. It also dry-runs the driver
(`ALERT_TRIAGE_DRY_RUN=1` prints the herdr commands) over sample pages.

## Consequences

- The driver is new Python glue, allowed in `scripts/glue-ratchet.allow` at its line count, to retire when this
  triage is dropped or its logic moves into a typed tool.
- The verdict is read from the pane's screen, so a Claude Code UI change can hide it. That shows up as "no
  VERDICT line, pane left open", not as a wrong verdict.
