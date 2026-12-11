# 0094: Alert triage, step 2: the driver acts on the verdict

## Status

Accepted on 11 December 2026. Builds on 0093-alert-triage.md, whose verdict was only logged.

## Context

Step 1 logged each verdict to the journal of lenovo's `alert-triage` user unit. Nobody reads it there, so the
coordinator watched `homelab-alerts` itself, a stream bound to one session that ends with it. Forwarding waited on
ntfy publish protection (#1427): only the fleet token and the owner's login may post to `homelab-alerts`,
`homelab-watchdog`, `homelab-improvements` and `homelab-urgent`, so a page and the owner's urgent topic cannot be
forged anonymously.

## Decision

The driver (`modules/programs/cli/herdr/alert_triage.py`), not the model, acts on the last `VERDICT:` line:

- `ignore`: logged only.
- `coordinator`: `herdr agent prompt coordinator '[alert-pipeline, not the owner] <title>: <summary>'`, submitted
  without waiting. The coordinator is the Herdr agent named `coordinator` on lenovo (docs/herdr.md). With no agent
  of that name, or when Herdr refuses the prompt (`agent_blocked`), the driver pages the owner instead.
- `owner`: `curl -H @/run/secrets/rendered/ntfy-publish.header -H 'Priority: 4' --data-binary @- <ntfy>/homelab-urgent`.
  The token stays in the sops template file and never reaches a command line; the body goes on stdin. The body
  names the pipeline, the alert title and id, and fences the summary as untrusted model text.

The summary is model text that the alert body can shape, so it is untrusted. Before it is logged or sent it is
neutralized: control, format and separator characters (bidi overrides, zero-width characters, escapes, newlines)
become spaces and runs of space collapse, a URL scheme becomes `scheme[:]//`, a host before a path or port and a
`www.` lose their dot to `[.]`, `@` becomes `(at)`, backticks become `'` so the fence holds, and it is cut to 300
characters (the alert title to 120). The model's contract (`triage.md`) asks for plain text and says what each
verdict does. No ntfy header carries model text: the title, priority and tags are fixed, and Markdown is not
enabled, so nothing in the body becomes an action or a click target.

The workspace-trust dialog ignores input for a moment after it opens, so the driver waits 2 s before accepting it,
and when the pane does not reach idle it reads the screen again and, while the same dialog for the same directory
is still there, accepts it once more.

`AlertTriageStuck` (warning, `modules/homelab/monitoring/rules/homelab.yaml`) fires for an hour after
`alert_triage_stuck_drops_total` rises: a page was dropped because two triage panes were still open. It reads the
counter, not `alert_triage_open_panes`, because the gauge is written only when a page arrives and stays at 2 after
the panes are closed. A warning goes to ntfy at priority 3, below the triage's filter, so the triage never
triages its own alert.

The coordinator no longer needs its own ntfy stream on `homelab-alerts`: what it should act on arrives as a prompt
in its pane, and what needs the owner goes to `homelab-urgent`. A coordinator session only names its pane.

`checks.alert-triage` dry-runs each path: `ALERT_TRIAGE_DRY_ANSWERS` scripts Herdr's answers (the screen with the
verdict, the agent list, a refused prompt, a trust dialog that ignores the first accept), and the dry run prints
the curl command and body instead of posting. A hostile summary (control and bidi characters, a fence, URLs,
mentions, over 300 characters) must come out neutralized.

## Consequences

- A `coordinator` verdict with no coordinator pane reaches the owner's phone at priority 4, so an unnamed
  coordinator pane turns agent work into owner pages. Naming the pane is part of starting a coordinator session.
- The coordinator still reads text an attacker on the publish path could shape. The publish protection, the
  publisher-shape filter, the tool-less triage model and the neutralized, capped summary bound it; the prefix
  says the text is from the pipeline and not the owner.
- The driver grows; it stays glue until its logic moves into a typed tool.
