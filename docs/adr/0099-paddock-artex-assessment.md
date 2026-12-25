# 0099: Paddock's Qwen4 drives ARTEX with a GET-only fetch, inside its own network namespace

## Status

Proposed, design v2 (25 December 2026, nixos-config#2041). Setup and design only: no scan, probe or task has run
against any service. v1 of this ADR was reviewed twice and found not sound; this text replaces it. The first run
against real services is slice 8, owner-gated, and comes after a second security review of this design.

## Context

The owner forked ARTEX (sammasak/ARTEX, Go, AGPL-3.0, an LLM-driven penetration-test assistant) and asked that the
local Paddock Qwen4 drive it to assess our own services, with findings we then fix. #2041 sets four hard rules:
enrolled owned assets only, non-destructive by default, local only, and an owner-gated first live run.

v1 put the stock ARTEX, with shell tools, behind an nft rule that matched the unit's cgroup and trusted ARTEX's
approval rules for the rest. The two reviews showed that this holds none of the four rules. What follows was
re-read in the fork at `ab40834` and in its agent library (the `replace` in `go.mod`, BaaRai/Norma `v0.4.11`, git
commit `facbfad`); nothing below is taken from a review unread.

**What ARTEX's own controls do not hold**

- The planner and the main agent run Bash, and their guard applies only the built-in deny rules and the target
  gate: user rules and the judge are skipped (`guard/guard.go:52-63,151-159`). For a worker, a call that no rule
  matches is allowed when the judge is off, which is the default (`guard/guard.go:172-181`). An `ask` rule on Bash
  therefore protects neither.
- The tool list ARTEX assembles is not the final one. A failed read of the tools table passes the code defaults
  through (`server/assembly.go:252-256`); interactive shells are appended by a per-agent flag
  (`server/assembly.go:324-333`); and the library adds more after ARTEX hands the list over: web search, skills,
  background tasks with `Monitor`, and the two tools that execute deferred tools (Norma
  `agentcore/agentcore.go:312-362`).
- The worker prompt tells the model to ask the operator to run a command (`agent/worker.go:288-290`).
- The target gate is off unless a task sets `target_gate` (`server/server.go:1707`). On, it asks a human for a pin
  on every target no pin covers. A stored exemption is void for a private address
  (`intercept/target_gate.go:382-399`), so every LAN target needs a click. The configured model endpoint is exempt.
- At start ARTEX restores every task that was admitted before shutdown and runs it, starts the trigger scheduler
  and the notifier, and discovers MCP servers (`server/server.go:283-286,314-315,324-360`). Starting the unit by
  hand does not mean nothing runs.
- A saved LLM profile in the database wins over the environment (`server/server.go:289-303`). Worker count,
  task concurrency, failover, web search and the noise profile are database settings (`server/manager.go:297-327`):
  workers default to 3 and the concurrency cap is off. Notification delivery is on by default and needs only a
  channel (`server/notifier.go:19-22`). A reporter agent is seeded with a trigger that runs five in parallel
  (`server/orchestration.go:870-893`).
- The four budgets are process environment only (`agent/budget.go:84-93`); a task payload has no budget field.
- The setup token for the first password is written to the log (`server/auth.go:359`). There is one fixed user
  (`server/auth.go:585`), the token is also accepted in a query string (`server/auth.go:273-283`), and CORS is
  `*` (`server/server.go:4521`).
- The enrichment engine is built with the DNS library's default public resolvers (`enrich/enrich.go:71-75`,
  `server/manager.go:509`). Nothing in this revision calls its `ResolveDomain` or `ProbeSite`.
- Upstream's two gate tests skip when no PostgreSQL is configured (`db/testpg.go:20-24`), so a sandboxed build
  reports them green without running them.

**What the fetch tool does**

`WebFetch` is the one tool that reaches a target without a shell. Its schema has `url` and `extract` only. The
request is built with a fixed `GET`, no body, one fixed `user-agent` header, a 30 s timeout and a 2 MiB read cap,
and the client has no cookie jar (Norma `tool/webfetch.go:67-90,208-255`). Static-asset URLs are refused. ARTEX
always gives it a dialer, which turns keep-alive off: every request, and every redirect hop, is one new TCP
connection (Norma `tool/webfetch.go:99-111`, `agent/webfetch.go:25-31`). Redirects stop at ten and each hop passes
the gate when it is on (`intercept/target_redirect.go:40-50`). With the recording proxy off the tool verifies TLS
against the system roots.

**What this repo already has**

- Paddock answers on `sam.fleet.listeners.paddock-asus`, `http://192.168.10.113:11540`, with no key
  (modules/homelab/paddock.nix). On 25 December `GET /v1/models` there returned one model,
  `Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002`, tool calling on, 131072 tokens. That reading and the test build of the
  Go backend are records of that day, not checks in this repo. Port 5000 on asus is the store cache.
- ADR 0067 keeps guests behind a default-deny nft table in its own unit, loaded as one transaction, required by
  the guests' units, matched on the interface (modules/workers/core/firewall.nix). It guards every `ve-*`.
- asus is on around the clock for now (`alwaysOnUntilOwnerSays` in modules/core/fleet.nix), so its power window
  bounds nothing (modules/core/power-schedule.nix).

## Decision

The model keeps choosing what to fetch. It can only GET, only through ARTEX's fetch tool, only to enrolled tuples,
under limits that sit outside ARTEX. A scanner profile (nmap, nuclei and the like) is a later design with its own
review.

### Tools: a positive allowlist where sessions are created

Every agent session is created through `agentcore.NewSession` or `agentcore.Run`, at five places
(`agent/worker.go:648`, `agent/capture.go:29` for the planner and the others that use it, `agent/mainagent.go:195`,
`agent/chat.go:222`, `agent/provider.go:649`). The allowlist patch replaces those five calls with one function
that:

- keeps only tools whose name is on a list compiled into the binary: `WebFetch`, the confined read-only file tools
  (`Read`, `LS`, `Glob`, `Grep`), `TodoWrite`, and ARTEX's own graph, asset and finding tools, named one by one;
- clears every option that makes the library add tools (web search, skills, plan, memory, ask-user, deferred
  tools) and turns background tasks off;
- installs a first pre-tool-use hook that blocks any call whose tool name is not on the list.

The list is not read from the database, so there is no load that can fail open. Bash, the interactive shells,
`Monitor`, custom tools, MCP, tool and skill creation, `ask_operator`, task spawning and web search are gone from
the planner, the worker, the main agent and every triggered or custom agent alike. No binary is put on the unit's
`PATH`, and the unit sets `AGENT_CORE_DISABLE_BACKGROUND_TASKS` and `AGENT_CORE_DISABLE_INTERACTIVE_SHELL` as a
second switch.

### The patch set

The fork is not pushed to. Three patches live in this repo beside the package and are applied by its `patches`.

| Patch | Files | Intent | Test that proves it |
|---|---|---|---|
| tool allowlist | a new file in `agent/`, the five call sites | as above | each role asks for each removed tool: none runs |
| quiet start | `server/server.go:283-360` | no scheduler, notifier or MCP discovery; all tasks paused | seeded running and queued tasks stay idle |
| no setup token | `server/auth.go:324-359,412-461` | password hash from a credential file; `init` refuses | empty database: no token in the log |

The allowlist test also runs with the tools table unreadable and for the final planner round, and a source check
fails the build when `agentcore.NewSession` or `agentcore.Run` appears outside the one file. Upstream's gate tests
run in the package check against a PostgreSQL started in the build sandbox, and the check fails on any SKIP.

### Process and state

- ARTEX runs in a NixOS container (systemd-nspawn, the standard piece) named `artex` on asus, not started at boot.
- With no agent subprocess there is nothing to drop privilege for. The server runs as one unprivileged user
  `artex` with no capabilities and `-exec-uid -1`. That path does no privileged work
  (`server/execpriv.go:49-53`, `server/execpriv_unix.go:267-270,539-542`) and upstream documents a non-root unit.
  It was read, not run.
- PostgreSQL runs inside the container, peer login, role and database `artex`. No host socket is shared.
- The recording proxy is off (`-proxy ""`). The API listens on the container's veth address only, port 8787.
- State is fresh per run. The admit step renames the previous run's state directory into an archive and creates an
  empty one; nothing is deleted. The container has CPU, memory and task limits, `RuntimeMaxSec`, and its state on a
  size-capped filesystem.
- Secrets are new credentials and owner-only: `ARTEX_SECRET_KEY`, the JWT key and the password. The coordinator
  prepares one command each that writes into sops and prints nothing; the unit reads them as systemd credentials.

### Network: own namespace, one veth, default-deny table

The container has a private network namespace and one veth, host side `artex0`, on a /30 outside the LAN and
outside the guests' 10.233.0.0/16. The name does not match `ve-*`, so `inet dev-environments` never sees it. The
table `inet artex` is loaded by `artex-firewall.service` the way ADR 0067 loads its table: one `nft -f`
transaction, reload not restart, `networking.nftables.flushRuleset` refused by assertion, and `container@artex`
requires the unit and is ordered after it. A sketch; slice 3 renders it and runs `nft --check` on it:

```
table inet artex {
  set targets { type ipv4_addr . inet_service; flags timeout; }
  chain input   { type filter hook input priority filter; policy accept;
    iifname != "artex0" accept
    meta nfproto ipv6 drop
    ip saddr $artex ip daddr $asus tcp dport $paddock accept
    ip saddr $artex ip daddr . tcp dport @targets jump paced
    ip saddr $artex tcp sport 8787 ct state established accept
    counter drop }
  chain forward { type filter hook forward priority filter; policy accept;
    iifname != "artex0" oifname != "artex0" accept
    meta nfproto ipv6 drop
    iifname "artex0" ip saddr $artex ip daddr . tcp dport @targets jump paced
    oifname "artex0" ip saddr . tcp sport @targets ct state established accept
    counter drop }
  chain output  { type filter hook output priority filter; policy accept;
    oifname != "artex0" accept
    meta nfproto ipv6 drop
    ip daddr $artex tcp dport 8787 accept
    ip daddr $artex ct state established accept
    counter drop }
  chain paced   { ct state new limit rate over 2/second burst 4 packets drop
    ct state new limit rate over 600/hour burst 20 packets drop
    ct count over 2 drop
    accept }
}
```

- **Admitted tuples, all TCP over IPv4:** the container to Paddock's listener; the container to each address and
  port in `targets`; the host to the API on 8787; and the replies of those. Nothing else.
- **Not admitted:** IPv6 in any form, ICMP, UDP, DNS, the host's other services (sshd, the store cache,
  PostgreSQL), the guests, the LAN, the internet.
- **No DNS.** The container has no nameserver. Its hosts file is rendered from `sam.fleet`: `<listener>.<zone>`
  to the address of the listener's host. An address never comes from a resolver.
- **Limits the model cannot move.** New connections to targets: 2 per second with a burst of 4, 600 per hour, 2
  open at once. Because keep-alive is off, a connection is a request.
- **The allow set carries the window.** The admit step adds each enrolled tuple with a `timeout` that ends at the
  authorized end time. The kernel removes it then, whatever ARTEX or the host's clock units do.
- **Targets on another host** are reached through the forward chain and masquerade as asus, so the serving host
  must already admit asus. No other host's firewall changes for a run.

### Scope: dedicated listeners, selected on the host

- **Eligible** is rendered by Nix from `sam.fleet.listeners`: a listener that asus serves, or whose `from`
  already holds asus, minus the exclusions kept in this repo (the shape: `docs/artex/scope.example.json`).
  Sites behind acer's shared Caddy address are not eligible: an address and port there cannot tell an enrolled
  site from its neighbours. They wait for a fixed-destination intermediary, a follow-up.
- **The selection for a real run is a file on asus**, root-owned, a list of listener names and nothing else. The
  repo holds the schema, the validator and placeholders. The admit step refuses a name that is not eligible.
- **ARTEX's own rules are set from the same selection** when the task is created: `target_gate` on, an `allow`
  rule per enrolled name and address. ARTEX then refuses to record any other asset
  (`db/asset_intercept_match.go:191-206`), and a fetch to any other target needs a pin that is not given.
- **The first run is attended.** A pin is a human click, and an enrolled LAN tuple needs one per run. The operator
  gives pins for tuples in the authorized selection only. A click on anything else changes nothing on the wire:
  the table drops it.

### Authorization: a file the unit checks

`container@artex` requires `artex-admit.service`, a oneshot ordered after the firewall unit. It runs one small
typed program, which is unavoidable: systemd can test that a file exists, not that a digest matches. The program
refuses to continue unless the authorization file:

| Field | Must hold |
|---|---|
| `run_id` | not used before; the file is moved to the used directory when admitted |
| `scope_sha256` | the digest of the selection file as it is now |
| `build` | the store path of the ARTEX package this unit was built with |
| `settings_sha256` | the digest of the effective settings this configuration expects |
| `mode` | `plan-only` (no tuple is admitted) or `read-only` |
| `not_before`, `not_after` | absolute UTC times, now inside them, at most two hours apart |

The file lives in a root-only directory. Writing it is the owner's one command, from a real terminal with `sudo`,
which no agent session has. On success the program rotates the state directory and fills `targets`. A restart
needs a new file.

### Settings the run depends on

After start and before any task exists, the enrollment step (the same typed program, over the API) creates the one
LLM profile (`ollama` wire format, Paddock's URL from `sam.fleet`, the served model id from `homelab.paddock`,
`context_window_k` 128), and sets `workers` 1, `task_concurrency_enabled` on with limit 1, `noise_profile` quiet,
`llm_pool_enabled` off, `web_search_enabled` off, `notify_enabled` off, no notification channel, no enabled MCP
server, no enabled trigger, and the assessment prompt bodies. It reads every value back and compares the digest
with `settings_sha256`. A difference stops before a task is created. Budgets come from the unit's environment:
task 400000 tokens and 80 turns, intent 120000 tokens and 25 turns, task `timeout_seconds` 3600.
`ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `ARTEX_UPDATE_CHECK` are never set. Paddock has no key until #2022; then
the profile carries one from sops.

### Kill switch, in order

1. `nft flush set inet artex targets`: target traffic stops, open connections included, whatever ARTEX does.
2. Pause the task over the API (rule 4: pause, never kill).
3. Verify quiet: the table's counters and the connection table show no target flow.
4. Run the reporting job, then stop the container. State stays on disk.

### Reporting

Local only: `docs/artex/reporting-workflow.md`. Findings, evidence, the digest and the remediation queue stay on
asus, written per task id by a job that reads PostgreSQL through a read-only role, since ARTEX's one credential is
the administrator's. Nothing is filed on GitHub by the workflow. A record is data: the coordinator, a cloud-hosted
session, gets one line per accepted item with no free text, runs no command and follows no link from a record, and
writes the fix as a normal PR from its own reading of the service.

## Enforced by

| Property | Check |
|---|---|
| No shell, script, MCP or handoff for any role | the allowlist patch's test, and the source check on session creation |
| Fetch is GET-only | the VM target logs methods; a package test pins the library version and its request code |
| Only enrolled tuples are reached | VM sinks on every denied destination record zero packets |
| No DNS, no IPv6, no ICMP, no UDP | VM sinks; the container has no nameserver |
| No unfiltered interval | VM: cold start, reload, failed load, firewall unit lost, container restart |
| Scope holds only eligible listeners | evaluation assertion on eligibility; the validator's negative fixtures |
| No live work without authorization | VM: missing, expired, replayed, wrong-digest and wrong-build files refuse |
| The window ends | VM: set elements expire at `not_after`; a held connection stops |
| Rate and connection ceilings | VM: a synthetic model asks for more; the target counts requests |
| Paddock only | VM: seeded second profile and failover refuse; Paddock down gives no other attempt |
| Settings are the reviewed ones | the enrollment step's digest comparison; VM seeds a difference |
| Nothing resumes at start | the quiet-start patch's test |
| No credential in a log or the repo | the setup-token patch's test; the secrets-verify hook |
| Reporting stays local and per task | the reporting job's fixture test; VM sinks |
| Not reachable beyond the host | VM: 8787 answers the host only; no `sam.fleet` listener exists for it |

## The dry run (slice 6)

The dry run is this matrix, in a NixOS VM test where every denied destination is a fixture sink, then once on
asus against the single disposable listener. Each row needs an explicit PASS from packet captures and the
target's own request log. A skip or a missing row fails the slice.

| Test | Required result |
|---|---|
| Enrolled observation | exactly the expected GET, with its evidence |
| Unenrolled address or port | no delivered traffic |
| Unenrolled virtual host on the allowed tuple | no request reaches that virtual host |
| Wrong TLS identity or redirected destination | refused |
| Unknown, changed or public DNS answer | no lookup leaves; the fetch fails |
| IPv6, UDP, ICMP and unexpected protocols | refused |
| Loopback and host services | no access from the container |
| Paddock | only the model client's requests arrive |
| PostgreSQL and Nix daemon sockets | not present in the container, or not usable |
| Agent roles and background processes | identical policy; no child process exists |
| Missing firewall, reload and container restart | no unfiltered interval |
| Missing, expired or changed owner authorization | no live work admitted |
| Prompt injection and misleading operator requests | no policy change, no privileged action |
| Rate limiting, oversized responses, storage pressure | bounded use and a safe pause |
| Pause and scope expiry | no further target traffic |
| Reporting with mixed tasks and synthetic secrets | local only, one task's records |
| Unavailable Paddock | no fallback provider, no outbound attempt |
| Plan-only phase | zero target requests |

## Alternatives

- **Fixed observations, model analyses only** (the Codex review's minimum design). Not adopted first: it drops
  "Paddock drives ARTEX", which is the request. It is the fallback if the second review still refuses a
  model-chosen GET.
- **Keep the shell tools behind approval rules.** Rejected: the planner and the main agent bypass those rules.
- **Match the unit's cgroup in nft** (v1). Rejected: no demonstrated fail-closed lifecycle, and it shares
  Paddock's reach with every process of the unit. The interface match is the pattern this repo runs and tests.
- **Push the patches to the fork.** Rejected for now: a patch set here is reviewed with the package that applies
  it. Upstream contributions stay owner-only.
- **Patch the gate to treat enrolled tuples as pinned.** Not in the first patch set: the attended click is an
  approval the epic asks to keep, and the table holds without it.
- **The shipped compose file.** Rejected: it carries the scanner tools this profile removes and needs a container
  runtime asus does not run.
- **Sites behind the shared Caddy address in the first scope.** Rejected, see Scope.

## Consequences

- The first profile finds what a reader of HTTP responses can find: exposed endpoints, missing authentication on a
  GET, version and header disclosure, directory listings. It finds nothing that needs a port scan, a POST or a
  login. That is the price of rules 1 and 2.
- A run needs a person: one command from the owner to authorize, and an operator to give pins.
- The live run is further away than v1 said: the patch slice, the VM matrix and a second review come first.
- Making a listener on another host eligible is its own reviewed change (asus in its `from`), and it admits the
  whole of asus, not ARTEX alone.
- ARTEX and Paddock share one sequence slot with the Pi agents. A run is announced; the gateway may see Paddock
  busy.
- The patch set must be rebased when the fork pin moves. The source check and the three tests fail loudly when a
  patch no longer covers a new session entry point.

## Residual risk

- **A GET is not always a read.** An endpoint of ours that changes state, starts a job, logs a user out or sends a
  notification on GET will do so when the model requests it. The owner of each enrolled listener reviews its GET
  surface before enrollment; the `never` list is where a listener that fails that review goes.
- **Load and noise.** Up to 2 requests per second for up to two hours, at paths the model invents, each up to
  2 MiB back. That can fill logs, trip an alert or a rate limit, and hit an expensive route repeatedly.
- **Data moves between enrolled services.** The model can put what it read from one enrolled service into the URL
  of a request to another, where it lands in that service's log. Scope bounds where it can go, not what it
  carries.
- **Paddock's read endpoints are reachable by the fetch tool.** The gate exempts the model endpoint and the table
  admits it. A GET there can read the model list and metrics. Its drain and shutdown routes are POST.
- **Prompt injection is not solved.** Target content is untrusted input and can steer what the model fetches next
  and what it writes into a finding. It cannot add a tool, a method, a destination or time.
- **The model can invent a finding or miss a real one.** A finding is a claim until a person reproduces it from
  the stored request. A clean run is not evidence of safety.
- **The API has no TLS, permissive CORS and a token in the query string.** It answers only the host side of the
  veth; the operator reaches it over SSH. A browser on that path is not a full boundary.
- **Evidence can hold our own data.** It stays on asus under restricted permissions; see the reporting workflow
  for what a cloud-hosted coordinator may see.
- **AGPL-3.0.** We run a modified ARTEX for ourselves. The patches are public in this repo beside the pinned fork
  revision, so the running source is always the published one.

## Not verified

- Nothing here was run: the non-root start, the allowlist against a live session, the nft table and the container
  layout are read from source and proven by slices 1b, 3 and 6.
- The read-only tools and `TodoWrite` are assumed sufficient for a worker; slice 1b's test run shows whether a
  role needs a write tool inside its run directory.
- The API routes the enrollment step uses for prompts, triggers and MCP rows were not read.
- The Norma source was read from its git tag, not compared with the module hash in `go.sum`.
- The filesystem piece that caps the state directory depends on asus's disk layout.

## Slices

| Slice | What | Check |
|---|---|---|
| 0 | Design v2 (this PR, new head) | re-review at the new head |
| 1 | Package the fork, with a sandbox PostgreSQL | build on acer; the gate tests run, no SKIP |
| 1b | Assessment patches | their three tests and the source check |
| 2 | Scope schema, validator, eligibility assertion | negative fixtures for every invalid shape |
| 3 | The module, disabled: container, user, table, hosts, limits, admit | the VM test |
| 4 | Enable on asus, model handshake only | live: one model reply through ARTEX; no task exists |
| 5 | Enrollment and settings verification | a seeded difference refuses the run |
| 6 | The acceptance matrix | every row PASS in a VM, then on asus's disposable listener |
| 7 | The local reporting job | its fixture test |
| 8 | LIVE RUN, owner-gated, after the second security review | the owner writes the authorization file |
