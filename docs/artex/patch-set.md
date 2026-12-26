# ARTEX assessment patch set

For nixos-config#2041, ADR 0100, slice 1b. Patch 1 is written (PR #2049); patches 2 to 4 are not. Each patch is
one single-purpose commit on the branch `homelab` of sammasak/ARTEX (a fork of BaaRai/ARTEX), created at
`ab40834`, with a row in that branch's `PATCHES.md`. This repo holds no patch file: the package pins `homelab` by
rev. Line numbers are in sammasak/ARTEX at `ab40834`; Norma lines are from the git tag of `v0.4.11` and are
re-read in the module the build vendors before any test is trusted. Taking upstream in is the ADR's "Fork branch
and upstream sync".

No patch is switched by a setting, a flag or a database row. There are two builds of the one branch, told apart
at build time by the `embedui` tag. `pkgs.artex` has the tag: it is the standing build, with the UI. `pkgs.artex-run`
has no tag: it is the per-run assessment build, with no UI in the binary, and a build check fails if its binary
carries the tag. Patches 1 and 4 are the same in both. Patch 2 has parts for each, listed there. Patch 3 is in
the run build only.

## Patch 1: tools

**Files.** A new file in `agent/`; the five session creations (`agent/worker.go:648`, `agent/capture.go:29`,
`agent/mainagent.go:195`, `agent/chat.go:222`, `agent/provider.go:649`); `agent/assembly.go:61-87`;
`server/assembly.go:71-105`.

**Intent.**

- `AugmentTools` no longer calls the augmentation hook: no skill, no MCP connection, no host tool, no custom tool
  is looked up or connected while tools are assembled.
- Every session is created by one function. It builds the tool list from the table below, by implementation, not
  by filtering what was assembled. It returns an empty list, never a nil one. It clears `EnableWebFetch`, web
  search, skills, plan, memory, `Todos`, ask-user and deferred tools in the options and turns background tasks
  off. `TodoWrite`, where a role has it, is added by name from the table like every other tool.
- The same function installs the first pre-tool-use hook, which blocks any call whose tool name is not in the
  role's row.
- `Read`, `LS`, `Glob` and `Grep` are wrapped. Every path parameter is made absolute against the task's own
  directory and resolved with symlinks followed; a result outside that directory is refused before the library's
  tool runs. A pattern that is absolute or climbs with `..` is refused the same way. The library reads any path
  otherwise, the server's credentials and `/proc/self/environ` included.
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
- Each file tool asked for the secrets file, `/proc/self/environ`, `/proc/self/fd/3`, the manifest, the
  PostgreSQL data directory, a path with `..` and a symlink placed in the task's directory that points out of it:
  all refused, no byte returned.
- With `NORMA_DISABLE_RIPGREP=1`, `Grep` starts no child; the test also runs with an `rg` and an `npm` on `PATH`.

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
| before, continued | `GET /api/target-gate/exemptions`, `POST /api/tasks` |
| after the task exists | `GET /api/tasks`, `GET /api/tasks/{id}`, `GET /api/settings`, the finding read routes |
| after, continued | `POST /api/tasks/{id}/control` with `pause` only |

- Not served in any phase, among others: the custom tool test, MCP management, notification and search tests,
  model discovery and test, the ScopeSentry sync, side questions, chat, workspace file routes, traffic replay,
  Python detection, finding retests and deepening, password change and first-time setup. No route that writes an
  exemption, decides a pin request or changes a task's `target_gate` is served. The embedded web UI is not
  served.
- One task per server lifetime: a second `POST /api/tasks` answers 404.

**Which parts each build gets.**

| Part of patch 2 | Run build | Standing build |
|---|---|---|
| No scheduler, notifier, MCP discovery or archive recovery at start | yes | yes |
| Every non-terminal task paused at start | yes | yes; the owner resumes one in the UI |
| A positive route list, 404 otherwise | the phase table above | the ADR's route decision table, no phases |
| The embedded UI | not in the binary | served |
| One task per server lifetime | yes | no |
| Settings writes answer 404 after the task exists | yes | not needed: never served at all |
| `timeout_seconds` missing or 0 becomes 3600; larger is cut to 3600 | no; enrollment sets it | yes |

The tag picks the parts at build time.

**Tests.**

- Every registered route not in the table answers 404 with a valid session, and no outbound connection or child
  process follows.
- A database seeded with running, queued and timed-out tasks, a trigger and an enabled MCP row: after start, no
  model call, no subprocess, all tasks paused.
- After the task exists, each settings, profile and prompt write answers 404. An exemption write answers 404 in
  every phase.
- A second `POST /api/tasks` in the same server lifetime answers 404 and creates no row.
- Standing build: every refused row of the ADR's table answers 404 with a valid session; a task created with no
  timeout, with 0 and with 99999 is stored with 3600; tasks found running at start are paused and stay paused
  until resumed; a second task can be created.
- The run binary has no `embedui` tag and answers the stub's 404 at `/`.

## Patch 3: no setup token

**Files.** `server/auth.go:324-359,412-461`.

**Intent.** Per-run build only. The standing build has no first-time setup either, through the edge identity
patch below. No setup token is generated or logged. The password hash, the JWT key and the secret key are read
once at start from a descriptor systemd passes (`OpenFile=` on a root-only file), and the descriptor is closed.
None of the three is read from the environment or from a path the server's user can open. Without the
descriptor the server does not start. `POST /api/auth/init` is not served.

**Tests.** An empty database and a captured log: no token appears. Login works with the run's password and the
server refuses to start without the descriptor. A session signed with another run's key is rejected. After
start, the server's environment and its open descriptors hold none of the three values.

## Standing build: edge identity

**Files.** New `server/edge_identity.go` and its test; one line each at the top of `authStatus` and
`initSetupToken` in `server/auth.go`, a `Server` field, the settings read in `cmd/artex/main.go`, and the
`authStatus` effect of the login page. The fork's `PATCHES.md` row `edge-identity` lists every line.

**Intent.** Off unless `ARTEX_EDGE_USER_HEADER`, `ARTEX_EDGE_PEERS` and `ARTEX_EDGE_USERS` are all set; the
standing module sets them (ADR 0100, "Sign-in"). Then `GET /api/auth/status` from a listed TCP peer with exactly
one listed username in the header answers the normal session token; an unlisted, empty or repeated value gets
403; any other peer, or no header, gets the stock answer. No setup token is made. The login limiter is never
touched, and no username, header value or token reaches a log line or a metric. The run build does not set the
three variables, so the patch is inert there.

**Tests.** Ten gate tests in `server`, run by the package build against a sandbox PostgreSQL: allowed peer and
user signs in; the same header from other peers, IPv6 and mapped forms included, is stock; unlisted, case-changed,
padded, empty and repeated values get 403, and an empty list refuses everyone; no header is stock; feature off
ignores the header and still makes the setup token; `X-Forwarded-For`, `X-Real-Ip`, `Forwarded` and
`True-Client-Ip` cannot fake the peer, even with the sender a trusted proxy; no setup token and
`POST /api/auth/init` 403 while on; the limiters stay empty; logs and a metrics scrape carry no username or token;
the three settings parse as documented.

## Patch 4: fetch, manifest and evidence

**Files.** A new file in `agent/` for the fetch tool and the manifest; `agent/webfetch.go` (the library's fetch is
no longer added); `agent/tools.go:1413-1492` (`report_finding`); one migration for the exchange table.

**Intent.**

- The manifest is a file named by the environment, read once at start: tuples (scheme, name, address, port), the
  totals, the fetch end and the model endpoint. Missing or invalid: every fetch is refused.
- The fetch tool keeps the name `WebFetch` and its two parameters. It refuses, before any connection: a scheme
  other than http or https, a URL with credentials, a destination that is not exactly a manifest tuple, the model
  endpoint, any call after the fetch end, and any call past the totals.
- It is the one refusal point in ARTEX. Assessment tasks run with the target gate off, so the guard's hook
  returns before it extracts or writes anything (`intercept/target_gate.go:90-95`, `guard/guard.go:161,189-193`).
  The fetch's check reads the manifest only, never gate state, pins or exemptions.
- It sends a fixed `GET` with no body, a fixed header set and no cookies, resolves no name and dials the
  manifest's address for the tuple, verifies TLS against the system roots,
  follows at most five redirects with the same check on each hop,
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
  of these, a call after the fetch end, call 1001. For each: no connection at the fixture.
- The same off-manifest refusals in a worker session whose task has the gate off, the shipped state: refused,
  and the pin request, pin and exemption tables stay empty. A manifest fetch in that session runs with no wait.
- With the gate forced on in the fixture, the off-manifest call is still never dialled.
- A tuple that answers 429 or 503 five times in a row: the sixth call to it is refused, other tuples still work.
- Response bytes: the call that would pass 200 MiB is refused. Capture: at 64 MiB fetching ends.
- A name whose resolver answer differs from the manifest: the manifest's address is dialled, no lookup is made.
- The fixture's own request count equals the tool's counter, under redirects and failures.
- A finding naming no exchange, another task's exchange or an invented id is refused.
- With the manifest missing, unreadable or malformed: every fetch is refused.

## The Norma read

Slice 1b records the hash of the Norma module in the build's vendored dependencies and reads that tree, not the
git tag, for: how a session's registry is built, what is appended to it, how a nil list is treated, how deferred
tools dispatch, and whether the pre-tool-use hook sees every dispatch. Patch 1's registry test is the proof that
does not depend on the read.
