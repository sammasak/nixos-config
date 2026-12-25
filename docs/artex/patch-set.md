# ARTEX assessment patch set

For nixos-config#2041, ADR 0099, slice 1b. Nothing here is written yet. The four patches are kept in this repo
beside the package and applied by its `patches`. Line numbers are in sammasak/ARTEX at `ab40834`; Norma lines are
from the git tag of `v0.4.11` and are re-read in the module the build vendors before any test is trusted.

The build is the assessment build. No patch is switched by a setting, a flag or a database row.

## Patch 1: tools

**Files.** A new file in `agent/`; the five session creations (`agent/worker.go:648`, `agent/capture.go:29`,
`agent/mainagent.go:195`, `agent/chat.go:222`, `agent/provider.go:649`); `agent/assembly.go:61-87`;
`server/assembly.go:71-105`.

**Intent.**

- `AugmentTools` no longer calls the augmentation hook: no skill, no MCP connection, no host tool, no custom tool
  is looked up or connected while tools are assembled.
- Every session is created by one function. It builds the tool list from the table below, by implementation, not
  by filtering what was assembled. It returns an empty list, never a nil one. It clears web search, skills, plan,
  memory, ask-user and deferred tools in the options and turns background tasks off.
- The same function installs the first pre-tool-use hook, which blocks any call whose tool name is not in the
  role's row.
- A source check fails the build when `agentcore.NewSession` or `agentcore.Run` appears in any other file.

**Tools by role.** Anything not named is absent.

| Role | Tools |
|---|---|
| worker | `WebFetch` (patch 4's), `Read`, `LS`, `TodoWrite`, `record_fact`, `report_finding`, `list_findings` |
| worker, continued | `list_facts`, `node_detail`, `graph_overview`, `list_assets` |
| planner | `graph_overview`, `list_findings`, `list_facts`, `node_detail`, `expand_digest`, `list_goals` |
| planner, continued | `get_worker_output`, `get_worker_trace`, `search_all_worker_traces`, `add_intent` |
| planner, continued | `prove_goal`, `report_finding`, `list_assets`, `Read`, `LS`, `Glob`, `Grep`, `TodoWrite` |
| goal decomposer | `set_goals`, `set_constraints`; it runs once on the operator's task text |
| main agent, chat, triggered, custom, reporter, connection test | none |

Only the worker can reach a target. Not given to any role: Bash and the shell tools, `Monitor` and the task
tools, `Write`, `Edit`, `MultiEdit`, web search, skills, MCP and custom tools, `ask_operator`, tool and skill
creation, task spawning; the scope tools `insert_assets`, `add_company_scope`, `add_task_scope`; the credential
tools `save_task_credential`, `list_task_credentials`; the steering and termination tools `add_hint`,
`steer_work`, `kill_work`, `goal_met`; and the ingest tools.

**Tests.**

- For each role, a synthetic model asks for every tool not in its row, and for a deferred tool through the
  library's executor: nothing runs, and no child process exists.
- The same with the tools table unreadable, with every tool filtered out, and for the final planner round.
- The final callable registry of a session, read back from the library, equals the role's row.
- With an enabled MCP server row and a visible skill seeded: no connection attempt and no subprocess.

## Patch 2: quiet start and routes

**Files.** `server/server.go:283-360` (start), the route table in `server/server.go`, `server/task_archives.go`.

**Intent.**

- At start: no scheduler, no notifier, no MCP discovery, no archive recovery. Every non-terminal task found is set
  paused, queued ones included, and no loop or deadline coordinator starts for it.
- The API serves a positive list of routes. Every other route answers 404, registered or not.

| Phase | Routes served |
|---|---|
| always | `GET /api/health`, `GET /api/ready`, `GET /api/auth/status`, `POST /api/auth/login` |
| before the run's task exists | `GET` and `PUT /api/settings`, `GET` and `POST /api/llm/profiles` |
| before, continued | `POST /api/llm/profiles/active`, `PUT /api/agents/{key}/prompt` |
| before, continued | `GET` and `PUT /api/target-gate/exemptions`, `POST /api/tasks` |
| after the task exists | `GET /api/tasks`, `GET /api/tasks/{id}`, `GET /api/settings`, the finding read routes |
| after, continued | `POST /api/tasks/{id}/control` with `pause` only |

- Not served in any phase, among others: the custom tool test, MCP management, notification and search tests,
  model discovery and test, the ScopeSentry sync, side questions, chat, workspace file routes, traffic replay,
  password change and first-time setup. The embedded web UI is not served.
- One task per server lifetime: a second `POST /api/tasks` answers 404.

**Tests.**

- Every registered route not in the table answers 404 with a valid session, and no outbound connection or child
  process follows.
- A database seeded with running, queued and timed-out tasks, a trigger and an enabled MCP row: after start, no
  model call, no subprocess, all tasks paused.
- After the task exists, each settings, profile, prompt and exemption write answers 404.

## Patch 3: no setup token

**Files.** `server/auth.go:324-359,412-461`.

**Intent.** No setup token is generated or logged. When no password is stored, the hash is read from a file named
by the environment (a systemd credential); without the file, login fails. `POST /api/auth/init` is not served.

**Tests.** An empty database and a captured log: no token appears. Login works with the credential's password
and fails without the file. A session signed with another run's key is rejected.

## Patch 4: fetch, manifest and evidence

**Files.** A new file in `agent/` for the fetch tool and the manifest; `agent/webfetch.go` (the library's fetch is
no longer added); `agent/tools.go:1413-1492` (`report_finding`); one migration for the exchange table.

**Intent.**

- The manifest is a file named by the environment, read once at start: tuples (scheme, name, address, port), the
  totals, the fetch end and the model endpoint. Missing or invalid: every fetch is refused.
- The fetch tool keeps the name `WebFetch` and its two parameters. It refuses, before any connection: a scheme
  other than http or https, a URL with credentials, a destination that is not exactly a manifest tuple, the model
  endpoint, any call after the fetch end, and any call past the totals. A refusal creates no pin request.
- It sends a fixed `GET` with no body, a fixed header set and no cookies, dials the manifest's address for the
  tuple, verifies TLS against the system roots, follows at most five redirects with the same check on each hop,
  reads at most 2 MiB and stops at 30 s.
- Totals per run: 1000 requests, 200 MiB of response bytes, one in flight. Five 429 or 503 answers in a row from
  a tuple end fetching for that tuple.
- Each admitted exchange is stored with the task id: time, tuple, URL, status, response headers, body length,
  body digest and the first 64 KiB, up to 64 MiB per run. After that, fetching ends.
- `report_finding` requires exchange ids of the same task and refuses a finding without one. The finding's
  service, host and port are taken from those exchanges.

**Tests.**

- A fixture server that logs every byte: one GET per call, the fixed headers and nothing else, no body, no
  `Authorization` for any URL the model can write.
- Refusals: off-manifest host, off-manifest port, the model endpoint, a URL with credentials, a redirect to each
  of these, a call after the fetch end, call 1001. For each: no connection at the fixture, no pin request row.
- The fixture's own request count equals the tool's counter, under redirects and failures.
- A finding naming no exchange, another task's exchange or an invented id is refused.
- With the manifest missing, unreadable or malformed: every fetch is refused.

## The Norma read

Slice 1b records the hash of the Norma module in the build's vendored dependencies and reads that tree, not the
git tag, for: how a session's registry is built, what is appended to it, how a nil list is treated, how deferred
tools dispatch, and whether the pre-tool-use hook sees every dispatch. Patch 1's registry test is the proof that
does not depend on the read.
