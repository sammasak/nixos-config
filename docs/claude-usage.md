# Claude usage: the plan against the four /status figures

The plan #1228 asks for, part of #1195. The baseline is the owner's paste of the /status Usage tab on lenovo,
last 7 days, 2026-12-07; the weekly allowance ran out on Wed 2 Dec at 17:25.

| Figure | /usage key | Now | Target by Mon 21 Dec | Step |
|---|---|---|---|---|
| usage from sessions active 8+ hours | `cron` | 99% | under 30% | 2 |
| usage from subagent-heavy sessions | `subagent_heavy` | 89% | under 50% | 4 |
| usage at more than 150k context | `long_context` | 72% | under 25% | 3 |
| usage from general-purpose subagents | `agents[general-purpose]` | 74% | under 20% | 4 |
| weekly allowance used by Wednesday evening | `seven_day` | 100% on Wed 2 Dec | at most 50%, 85% at the reset | 6 |

The keys are the ones Claude Code 2.1.311 uses for the same rows (next section).

## What can be read without a model call

Checked on an acer slot on 2026-12-07 against the installed `claude-code-2.1.311`; the first bullet was also run.

- **`get_usage` control request.** In stream-json mode Claude Code answers
  `{"type":"control_request","request_id":"r1","request":{"subtype":"get_usage"}}` with the /usage data:
  `rate_limits.five_hour`, `rate_limits.seven_day` and the per-model weekly windows (`utilization` 0-100 and
  `resets_at`), and `behaviors.day` and `behaviors.week`. Each of those has `behaviors[]` (`cache_miss`,
  `long_context`, `subagent_heavy`, `high_parallel`, `cron`, `max_effort`, `workflow`, `always_on_context`,
  `large_tool_results`, each with its `pct`) and `agents[]`, `skills[]`, `plugins[]`, `mcp_servers[]` (name and `pct`).
  The bundle defines `long_context` as a request over 150000 context tokens, and words the `cron`
  recommendation as "some ran 8 hours or more", which is the 8+ hours row. The behaviors come from a scan
  of this machine's transcripts from the last 7 days, the same scan the dialog renders.
  Run on an acer slot:
  `printf '%s\n' '{"type":"control_request","request_id":"r1","request":{"subtype":"get_usage"}}' | claude -p --input-format stream-json --output-format stream-json --verbose`
  returned rc=0 in 1 s with no assistant message or result. That means no model call, but also no data:
  `"subscription_type": null, "rate_limits_available": false, "rate_limits": null, "behaviors": null`. An agent slot
  reaches Anthropic through the host's egress proxy with `CLAUDE_CODE_OAUTH_TOKEN=held-by-the-host` and
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (`modules/workers/default.nix`), so it has no subscription profile.
  This request should work on lenovo's own login. That has not been run yet.
- **Rate-limit response headers.** Every API response carries `anthropic-ratelimit-unified-5h-utilization`,
  `-7d-utilization`, `-5h-reset`, `-7d-reset`, `-status` and `-representative-claim`. Claude Code reads them into
  its limit state, and the status line gets them as `rate_limits.five_hour` and `rate_limits.seven_day`. All slot
  traffic passes the host's Caddy `anthropic` egress site (`modules/workers/default.nix`). That site has no `log`
  directive today, so nothing records the headers.
- **Status line input.** The status line JSON documents `rate_limits.five_hour` and `rate_limits.seven_day`
  (`used_percentage`, `resets_at` in epoch seconds), present for subscribers after the first response. lenovo's
  status line (`modules/programs/cli/claude-code/default.nix`) only shows the model and context. It updates only
  while a session is open, so it can't serve as the capture. It is still useful as a display.
- **Native OTel.** 2.1.311 exports `claude_code.token.usage`, `claude_code.cost.usage`,
  `claude_code.subagent.spawn`, `claude_code.compaction` and others, but no limit or percentage. The token counter
  per week can still give a calibrated estimate, as a cross-check only.
- **Transcripts.** Each assistant line in `~/.claude/projects/*/*.jsonl` has `message.usage` (input, cache-read,
  cache-creation and output tokens) and `isSidechain`. That is enough to recompute the four rows for slot hosts,
  whose `get_usage` scan returns null.
- **Limit messages.** The brief already detects "You have hit your weekly limit, resets ...". That comes after
  the fact. Keep it as the reset-time fallback.

## Steps, in order

**1. Measure.** This comes first, because every other step is judged by it. No model calls.

- *lenovo, the account figure and the four rows:* an hourly user timer runs the `get_usage` request above.
  It starts no hooks or plugins, does not set `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, and writes a
  node_exporter textfile:
  - `claude_plan_utilization{window="5h|7d|7d_<model>"}`
  - `claude_plan_resets_at_seconds{window}`
  - `claude_usage_behavior_pct{range="day|week",key}`
  - `claude_usage_agent_pct{range,agent}`
  - `claude_usage_read_ok`

  A failed read writes `claude_usage_read_ok 0` and drops the stale values, so the dashboard shows unknown
  instead of the last good number.

  The two plan windows are written today from the status line's cache instead, by `scripts/usage-reset-pages.py`
  (#2100): `claude_plan_used_ratio{window="five_hour|seven_day"}` (0 to 1), `claude_plan_resets_at_timestamp_seconds`,
  `claude_plan_reading_timestamp_seconds` and `claude_plan_reading_up`; the `get_usage` timer above is not built.
- *Slot hosts, the account figure from live traffic:* add `log` to the `anthropic` egress site. Keep the
  Authorization header out of the log. A small exporter then keeps the last `-7d-utilization`, `-5h-utilization`
  and resets per host. These are the same account numbers seen from the other side, so the two series must agree
  within a few points. A gap means a second account or a parse fault.
- *Slot hosts, the four rows:* a script recomputes `cron`, `long_context`, `subagent_heavy` and the general-purpose
  share from slot transcripts with the bundle's definitions above. It marks the result as derived. lenovo's
  `get_usage` rows are the reference to calibrate it against.
- *Pace:* elapsed = the share of the 7-day window gone since `resets_at` minus 7 days, and
  pace = `claude_plan_utilization{window="7d"}` minus elapsed. The Work dashboard (#1226) gets one row per account:
  weekly %, 5-hour %, reset time and the pace line. Alert `ClaudeWeeklyAheadOfPace` fires at pace over +10 points
  for 1 h. A second alert fires when the weekly figure would leave under 15% at the reset at the current
  24-hour rate.
- Codex and the Pi gateway get the same row from their own counters (#1205, llm-gateway). That is out of scope here.

**2. End day-long sessions (the 99%, `cron`).** The coordinator runs as ticks: the wake timer starts a fresh
session, it reads the board, acts and exits. The interactive coordinator session restarts at each work block and
at 150k context. State lives on GitHub and the board, never in a transcript. Monitors stay deterministic, the
rule since 2 Dec. Owner: skills#222, skills#221.

**3. Keep context small (the 72%, `long_context`).** A session that passes 150k context ends its turn with a
hand-over comment and continues fresh from its branch. Act tasks print one short line (skills#222 item 7). The
brief drops stale handoffs (skills#221). Turn on `sam.claude.bulkReader` with its spill hook for every agent slot. Auto-compaction at 300000 was tried and rejected (#626, PR 875), so the route is restart, not
compaction.

**4. Make subagents cheap (the 89% and 74%, `subagent_heavy` and general-purpose).** Use named subagent types
with a fixed cheaper model instead of general-purpose. `reviewer-cheap` does the one-question review for changes
that aren't high-risk. `reader` runs on haiku or sonnet. Only the orchestrated review of high-risk paths uses the
main model, with a stated number of subagents. Review prompts name the type. Owner: skills. Step 1's
`claude_usage_agent_pct{agent="general-purpose"}` shows whether it moved.

**5. Move work off Claude.** Checks and builds run on the msi lane with no model (#1208, PR 1217). Scoped
implementation goes to the asus Pi lane (#1209 to #1214). Heavier implementation is shared with Codex (#1205).
Dashboards and watchers stay deterministic (#1226).

**6. Enforce the budget.** Pool admission reads the pace from step 1. The number of sessions allowed now is shown
on the board, and a start beyond it queues instead of running. Until step 1 delivers that number, at most three
Claude sessions run at once.

## Today

- Restart the coordinator session. It is hours old and over the context line.
- Review turns name a cheaper model for reviews that aren't high-risk.
- Start no new sessions until the running ones park.

## Check

On Mon 14 Dec and Mon 21 Dec, read the /status Usage tab on lenovo and post the five figures on #1228 against the
targets. Once step 1 is live, post its series for the same day too. A figure that did not move gets its step
reopened. A step-1 series that disagrees with /status by more than 5 points is a step-1 fault, and /status wins.
