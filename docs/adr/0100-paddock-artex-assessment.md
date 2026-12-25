# 0100: Paddock's Qwen4 drives ARTEX with a GET-only fetch, inside its own network namespace

## Status

Proposed, design v4 (25 December 2026, nixos-config#2041). Design only: no scan, probe or task has run against
any service. v1, v2 and v3 were reviewed; this text (v4) replaces them. Implementation and disconnected VM tests
may proceed. The dry run on asus and the live run wait for the VM acceptance evidence and its security review.

## Context

The owner forked ARTEX (sammasak/ARTEX, Go, AGPL-3.0, an LLM-driven penetration-test assistant) and asked that the
local Paddock Qwen4 drive it to assess our own services, with findings we then fix. #2041 sets four hard rules:
enrolled owned assets only, non-destructive by default, local only, and an owner-gated first live run.

Stock ARTEX holds none of them by itself. The points below were read in the fork at `ab40834` and in its agent
library, Norma `v0.4.11` (the `replace` in `go.mod`), from the git tag at `facbfad`. The module the Nix build
actually consumes is verified in slice 1b; until then every Norma line here is a reading of the tag.

- **Shell tools escape the rules.** The planner and the main agent run Bash under a guard that skips user rules
  and the judge (`guard/guard.go:52-63,151-159`); for a worker, a call no rule matches is allowed while the judge
  is off, the default (`guard/guard.go:172-181`).
- **The assembled tool list is not final.** A failed read of the tools table passes code defaults through
  (`server/assembly.go:252-256`). The library appends web search, skills, background tasks with `Monitor` and the
  deferred-tool executors after ARTEX's list (Norma `agentcore/agentcore.go:312-362`), and a nil list becomes its
  default tools, Bash included (`agentcore/agentcore.go:285-288`).
- **Work happens before and beside a session.** Tool augmentation connects every visible MCP server while tools
  are assembled, which can start a subprocess (`server/assembly.go:71-105`). Authenticated routes execute things
  with no session at all: the custom tool test, MCP creation and refresh, notification and search tests, model
  discovery and test (`server/server.go:842,918,921,971,1017`), MCP save and refresh (`:978,981`), the
  ScopeSentry sync (`:987`) and side questions (`server/side_questions.go:276`).
- **The gate asks, it does not refuse.** It is off unless a task sets `target_gate` (`server/server.go:1707`),
  applies block rules only (`intercept/target_gate.go:157,367-379`), and asks a human for a pin otherwise. A
  request stays open after the call stops waiting and a later click still pins
  (`intercept/target_request.go:93-100`). A stored exemption on a private IP literal holds; only a name that
  resolves to a private address voids one (`intercept/target_exempt.go:20-57`, `intercept/target_gate.go:382-399`).
  The model endpoint is exempt by configuration and never voided (`server/manager.go:985-1000`). With the gate on,
  the guard's hook runs before the tool: a target no exemption or pin covers gets a request row and a wait
  (`guard/guard.go:189-215`). With it off the check returns at once and writes nothing
  (`intercept/target_gate.go:90-95`).
- **Start resumes work.** Admitted tasks are restored and run, and the scheduler, the notifier, MCP discovery and
  archive recovery start (`server/server.go:283-286,314-360`, `server/task_archives.go:36-50`). A task timeout
  ends in a final planner round on a context a pause cannot cancel (`server/engine_timeout.go:236-253,306-312`).
- **Settings live in the database.** A saved LLM profile wins over the environment (`server/server.go:289-303`);
  workers, concurrency, failover, search, proxies, capture and the noise profile are rows
  (`server/manager.go:297-327`). Budgets are environment only (`agent/budget.go:84-93`).
- **Credentials.** The setup token is logged (`server/auth.go:359`). There is one fixed user
  (`server/auth.go:585`); a session token lasts seven days and is valid for any server holding the same key at
  password version 0 (`server/auth.go:180-200`); it is accepted in a query string (`server/auth.go:273-283`).
- **Evidence.** With the recording proxy off there is no traffic store (`traffic/evidence.go:29-32`), and a finding
  can be saved with no bound traffic (`agent/tools.go:1486-1492`).
- **File tools read anything.** `Read`, `LS`, `Glob` and `Grep` open any path the server's user can
  (Norma `tool/files.go:36-58`, `tool/helpers.go:117-122`); `Grep` runs `rg` if present and otherwise tries an
  `npm install` (Norma `tool/ripgrep.go:50-70`).
- **Prompts.** Asset records, which hold target-derived text, are appended to the worker's system prompt
  (`agent/worker.go:533-538`); a stored prompt that fails to render falls back to the built-in one
  (`agent/prompt.go:48-72`).

What the stock fetch tool does: `WebFetch` takes `url` and `extract`, sends a fixed `GET` with no body and one
header, has no cookie jar, stops at 30 s and 2 MiB, and opens one connection per request because ARTEX gives it a
dialer (Norma `tool/webfetch.go:67-111,208-255`, `agent/webfetch.go:25-31`). Go's client turns credentials in a
URL into a Basic `Authorization` header, so the model could try passwords with it.

In this repo: Paddock answers on `sam.fleet.listeners.paddock-asus` with no key, admitting acer and black-pi only
(modules/core/fleet.nix, modules/homelab/paddock.nix). The host firewall admits a listener's `from` hosts by
address and fails anything else that is not a `sam.fleet.public` entry (modules/core/network.nix). ADR 0067's
table guards every `ve-*` interface on asus, a runtime host (modules/workers/core/firewall.nix,
modules/roles/runtime-host.nix). asus is on around the clock for now, so its power window bounds nothing.

## Decision

The model chooses what to fetch. It can only GET, only through one fetch implementation we patch in, only to the
exact tuples of an owner-authorized manifest, under totals ARTEX counts and limits the kernel holds. That patched
fetch is ARTEX's one refusal point; the nft table is the independent second boundary. ARTEX's own target gate is
off and its pins and exemptions are not used. Scanners and shells are a later design.

### One build, four patches

The fork is not pushed to. Four patches live in this repo and are applied by the package; their files, intent and
tests are in `docs/artex/patch-set.md`. The build is the assessment build: the patches are not switched by a
setting. In short:

1. **Tools.** Augmentation and MCP connection are off before any session exists. Sessions are created in one
   function that builds the tool list from named implementations per role, never returns a nil list, clears every
   library option that adds tools, and blocks any other tool name at dispatch. The file tools are wrapped so they
   open nothing outside the task's own directory.
2. **Quiet start and routes.** Nothing resumes or starts at boot. The API serves a positive list of routes and
   answers 404 on every other; once the run's task exists, only read routes and pause remain.
3. **No setup token, no secret on disk for the server.** The password hash and both keys are read once from a
   descriptor systemd hands over, then it is closed; first-time setup is refused.
4. **Fetch, manifest and evidence.** See the next section.

### Fetch: ARTEX refuses, counts and captures

Patch 4 replaces the library's fetch with one in ARTEX, registered under the same name and given to the worker
only. It reads the manifest file once at start and, with no valid manifest, refuses every call.

- **Destination.** The URL's scheme, host and port must equal a manifest tuple exactly. Anything else is refused
  at once, before any lookup or dial. Nothing waits and nobody clicks: there is no approval step in this design.
  The connection is dialled to the manifest's address for that tuple; no name is ever resolved.
- **Not the model.** The model endpoint is never a manifest tuple, and the fetch tool refuses it. The model client
  is a separate code path.
- **Request.** Fixed `GET`, no body, a fixed header set, no cookies. A URL that carries credentials is refused.
- **Redirects.** Each hop passes the same check; at most five.
- **Totals.** At most 1000 requests and 200 MiB of response bytes per run, one in flight, 2 MiB per response.
  Five 429 or 503 answers in a row from one tuple end fetching for that tuple. After the manifest's fetch end
  every call is refused, which also holds for the final planner round.
- **Capture.** Each admitted exchange is recorded: time, tuple, URL, status, response headers, the body's length
  and digest and its first 64 KiB, up to 64 MiB per run.
- **Findings.** `report_finding` must name captured exchanges of the same task. Service, host and port of a
  finding come from those exchanges, not from the model's asset ids or text.

**The target gate is off for the run's task.** The stock gate covers a target only by an exemption or a person's
pin, and this design has neither, so with the gate on every fetch would wait for a click that no route serves.
With it off the guard's hook returns before it extracts, resolves or writes anything, and the fetch's own check
does not read gate state. The pin machinery is out of the design: no pin request, no pin, no stored exemption.
Enrollment verifies exactly that, gate off and none of the three present, so a stray one refuses the run.

### Process and state

- ARTEX runs in a NixOS container `artex` on asus (systemd-nspawn, the standard piece), never started at boot.
  The container module's defaults are overridden where they hurt: `ephemeral` on, so the root is empty at every
  start and the guest journal is not linked into the host's; `nix.enable = false`, so the Nix daemon socket is not
  bound in; `networking.useHostResolvConf = false` with no nameserver; IPv6 disabled inside; and `Restart=no` on
  `container@artex`, which otherwise restarts on failure.
- **It never restarts by itself or on a deploy.** Besides `Restart=no`, `RestartForceExitStatus` is set empty
  (the module sets 133, which restarts whatever `Restart=` says) and the container's `restartIfChanged` is false, so a
  switch on asus during a run leaves it alone. A restart could not continue a run in any case: the authorization
  is used once, so a second start finds none and admits nothing. No deploy to asus during a run is the operating
  rule on top.
- The server runs as the unprivileged user `artex`, no capabilities, no agent subprocess, no binary on `PATH`,
  the recording proxy off (`-proxy ""`). `NORMA_DISABLE_RIPGREP=1` forces the library's own search code, so
  `Grep` never looks for `rg` or tries an install. `ARTEX_UPDATE_CHECK` and `ARTEX_ARCHIVE_STORAGE` are unset: no
  release lookup at GitHub and no S3 archive. A build check holds the unit's environment to a named list.
- **The model cannot read the run's secrets.** The file tools open any path the server's user can, so the fix has
  two halves. The secrets file is root-only and the server's user cannot open it: systemd opens it (`OpenFile=`)
  and hands the server a descriptor, which patch 3 reads once and closes. Nothing secret is in the environment,
  and the unit has `ProtectProc=invisible` with `ProcSubset=pid`. And patch 1 wraps `Read`, `LS`, `Glob` and
  `Grep`: a path that resolves, symlinks followed, outside the task's own directory is refused. The password
  itself never enters the container; only its hash does.
- PostgreSQL runs inside the container with its own two auth lines: `local artex artex peer` for the server and
  `local artex artex_report peer` for the reporting job. `artex_report` owns nothing, is read-only, and can
  `SELECT` one schema of views that show the run's task only.
- **Per run, all fresh:** the PostgreSQL cluster, ARTEX's data directory with transcripts and agent directories,
  temp space, the JWT key, `ARTEX_SECRET_KEY` and the password. The admit step creates the run directory and
  generates the three secrets into it, root-only, printing and logging nothing. A session from an earlier run fails on
  the new key. Earlier run directories are kept and never mounted again. Archive recovery finds nothing to recover.
- The container has CPU, memory and task limits, and the run directories sit on a size-capped filesystem.

### Network

One veth, host side `artex0`, on a /30 outside the LAN and outside the guests' 10.233.0.0/16. It is created
through the container's `extraVeths`, so no `ve-*` interface exists and ADR 0067's table never sees it. The /30
is added to asus's NAT sources for forwarded targets.

**Routes inside, exactly.** The container module gives an extra veth one route, to the host's end of the /30, and
no default route. The container's network setup adds one host route per address it may reach, each through that
end: asus's LAN address, where Paddock listens, and the address of each eligible listener's host. Nothing else
is routed, so any other destination fails inside the container before the table is asked.

**Host admission, exactly.** The host firewall would refuse the container, whose address is no fleet host's. Each
port the container may reach on asus gets a `sam.fleet.public` entry on interface `artex0` with its reason: the
port of `paddock-asus`, and the port of each eligible listener asus serves. This is the mechanism the guests'
`ve-+` entries use. It widens the keyless Paddock's callers by one source, the container. A target on another
host must already hold asus in its listener's `from`, and sees asus's address.

**The table `inet artex`** is loaded by `artex-firewall.service` as ADR 0067 loads its table: one `nft -f`
transaction, `networking.nftables.flushRuleset` refused, `container@artex` bound to the unit. A sketch; slice 3
renders it and runs `nft --check`:

```
table inet artex {
  set targets { type ipv4_addr . inet_service; flags timeout; }
  chain input {   # container to host
    type filter hook input priority filter; policy accept;
    iifname != "artex0" accept
    meta nfproto ipv6 drop
    ip saddr $guest ip daddr $asus tcp dport $paddock accept
    ip saddr $guest ip daddr . tcp dport @targets jump paced
    ip saddr $guest tcp sport 8787 ct state established accept
    counter drop }
  chain output {  # host to container
    type filter hook output priority filter; policy accept;
    oifname != "artex0" accept
    meta nfproto ipv6 drop
    ip saddr $asus tcp sport $paddock ip daddr $guest ct state established accept
    ip saddr . tcp sport @targets ip daddr $guest ct state established accept
    ip daddr $guest tcp dport 8787 meta skuid root accept
    counter drop }
  chain forward { # container to and from another host
    type filter hook forward priority filter; policy accept;
    iifname != "artex0" oifname != "artex0" accept
    meta nfproto ipv6 drop
    iifname "artex0" ip saddr $guest ip daddr . tcp dport @targets jump paced
    oifname "artex0" ip saddr . tcp sport @targets ip daddr $guest ct state established accept
    counter drop }
  chain paced {
    ct state new limit rate over 2/second burst 4 packets drop
    ct state new limit rate over 600/hour burst 20 packets drop
    ct count over 2 drop
    accept }
}
```

- **Admitted, all TCP over IPv4:** container to Paddock's listener; container to each tuple in `targets`; root on
  the host to the API on 8787; and their replies. Nothing else: no IPv6, ICMP, UDP or DNS, no other host service.
- **Both directions read the set as it is now.** There is no blanket established rule for targets, so emptying the
  set stops held connections too, host-local ones included.
- **A loaded or reloaded table has an empty set.** Losing the elements suspends the run until a new admission.
- **No DNS.** There is no resolver inside and the fetch resolves nothing: it dials the manifest's address.
- **What the limits are.** 2 new connections a second with a burst of 4, and 2 open at once. The hourly rule is a
  token bucket that refills, not a rolling ceiling. The strict ceiling is patch 4's counter.
- **Operator access is root on asus.** There is no browser session in this profile: status and pause go through
  the typed program. The API still has no TLS and permissive CORS; nothing but root on the host can reach it.

### Scope: opt-in, reviewed, selected on the host

- **Eligible is a reviewed list in this repo**, one PR per listener, each with a short review record: the methods
  it answers, its routes, how it authenticates, whether it forwards, whether it calls out, and the worst a GET can
  cost. The shape is `docs/artex/scope.example.json`.
- **Never eligible, by assertion:** egress proxies (`github-egress` and any like it), the store caches, Paddock,
  the edge and its sites, SSH, DNS, and any listener whose record says it forwards or calls out. A check feeds
  each of these to the evaluation and requires the failure.
- **The selection for a run is a file on asus**, root-owned, never committed: a version and a list of listener
  names. Address and port come from the eligible list and `sam.fleet`, never from the file.

### Authorization and order

The owner's one command, from a real terminal with `sudo`, resolves the selection into the **manifest** and shows
it: tuples (listener, address, port, scheme), the one operation (GET), the totals and limits, the model id and
endpoint, the package's store path, the settings digest and the rendered firewall file. It writes the
authorization file: the manifest's digest, a run id, the mode (`plan-only` admits no tuple, or `read-only`), and
`not_before` and `not_after` as absolute UTC times at most 120 minutes apart.

Units, in order. One small typed program does the checking; systemd can test that a file exists, not that a
digest matches.

1. `artex-firewall.service`: the table, set empty.
2. `artex-admit.service`: under a lock, and only while no run is active, re-resolves the manifest and compares
   the digest; checks the times; moves the file into a replay ledger that is outside every run directory; creates
   the run directory and its secrets; writes the manifest for the container. A second use of a run id fails.
3. `container@artex`: PostgreSQL, then ARTEX, idle.
4. `artex-enroll.service`: applies the settings, reads them all back and compares the digest. Only then does it
   open the set, each tuple with a timeout at the fetch end, and create the task. A difference leaves the set
   empty and stops.

The authorization directory is root-only. A check fails the build if any module, tmpfiles rule or unit in this
repo writes into it besides creating it empty.

### Settings, frozen

The settings digest covers the whole settings table, the guard's rules, the stored exemption list (empty), the
LLM profiles (one:
`ollama` wire format, Paddock's URL from `sam.fleet`, the served model id from `homelab.paddock`,
`context_window_k` 128), the agents' prompt bodies and tool bindings, and the trigger, MCP and notification rows
(none enabled). Named values: `workers` 1, `task_concurrency_enabled` on with limit 1, `noise_profile` quiet,
`llm_pool_enabled` and `llm_pool_bind_fallback` off, `web_search_enabled` off, `traffic_capture` off,
`global_proxy` empty, `noa_compaction` at its default, `notify_enabled` off. The task's `target_gate` is off, and
no stored exemption, pin or pin request exists; enrollment reads all four back. Budgets are environment: task
400000 tokens and 80 turns, intent 120000 and 25. No cloud key variable is set. After the task exists the routes that
could change any of this answer 404.

### Time

| Point | Value |
|---|---|
| fetch end | the earlier of 90 min after admit and 20 min before `not_after`; refused if under 10 min away |
| set elements and manifest | expire at the fetch end |
| task `timeout_seconds` | 5 minutes before the fetch end |
| stop begins | a transient timer 10 min before `not_after`; `RuntimeMaxSec=6300` on `container@artex` if earlier |
| stop may take | `TimeoutStopSec=600` on `container@artex`; 540 on the report unit inside, the default elsewhere |
| reserve | at least 10 minutes from fetch end to stop for the pause, then up to 10 for the report |

Every clean stop of the container, the timer and `RuntimeMaxSec` included, runs the reporting job: it is the stop
action of a unit ordered so that ARTEX stops first and PostgreSQL last. The module's unit sets no stop timeout of
its own, so without the two values above the host's default would cut the report short.

### Kill switch, in order

1. `nft flush set inet artex targets`. Target traffic stops in both directions, whatever ARTEX does.
2. Pause the task (rule 4: pause, never kill).
3. Verify quiet from the table's counters and the connection table.
4. Stop the container, which writes the report. State stays on disk.

The first run is attended as an operating rule: a person with a hand on step 1. Attendance is not a control.

### Reporting

`docs/artex/reporting-workflow.md`. Records, digest and triage stay on asus and the owner reads them there. The
admit and enroll units run on the host, whose journal is shipped: they log a run id and counts, never a tuple, a
listener name or a selection. No
finding, class, severity or target name goes to any cloud session, the coordinator included. What the owner asks
the factory to fix is the owner's own message. This changes the epic's "findings become tickets": a ticket is
opened by the owner's decision, not by the workflow.

## Declared variations

Where this text departs from the settled decisions, and why.

- **Per-run secrets are made by the admit step, not by sops. This touches rule 3** (secrets are the owner's). The
  JWT key, `ARTEX_SECRET_KEY` and the password are random values made after the owner's authorization. They guard
  only that run's API, which only root on asus can reach. They give no reach to any host, account or service, and
  they are dead when the run ends: run state, like a session nonce. Sops values would be the same in every run,
  against the per-run decision, and would put a long-lived secret in the repo. No agent sees or prints them.
- **Patch 4 replaces the fetch implementation** and is the refusal, with the gate off. A wrapper around the
  library's fetch cannot capture the exchange or choose the dial address, and the stock gate can only ask.
- **No browser UI; the API is root-only.** With nothing to click, a browser session is only attack surface.
- **The report is the container's stop action**, not a step before the stop, so a timed stop reports too.
- **The container is `ephemeral`**: an empty root at every start, and no guest journal linked into the host's.
- **The planner has no fetch.** Only the worker reaches a target; the main agent and chat have no tools.
- **`-exec-uid -1` is passed**, where the decision said no `-exec-uid`. Leaving it unset only logs that the drop is
  unavailable; `-1` states it (`server/execpriv.go:49-53`). Both do no privileged work.
- **The enrichment resolver is left in place.** It is built with public resolvers (`enrich/enrich.go:71-75`),
  nothing in this revision calls it, and the container has no route for it. A patch would be a fifth to maintain.
- **The matrix has more rows than the reviews listed**: rows were split where one hid two results.

## Enforced by

`docs/artex/acceptance-matrix.md` is the definition of slice 6 and holds the proof of each row.

| Property | Check |
|---|---|
| No tool beyond the named ones, any role | patch 1's registry test: nil, empty and failed-load cases included |
| Nothing runs outside a session | patch 2's route test: every unlisted route is 404, no child process |
| ARTEX refuses an off-manifest fetch | patch 4's test with the gate off: refused before any dial |
| No approval machinery is in use | enrollment: gate off, no exemption, pin or request row; VM row 28 |
| The model cannot read a secret | patch 1's path test; VM row 31 |
| The container never restarts by itself | VM: exit 133, a failure and a switch each leave it stopped or untouched |
| Every timed stop writes a report | VM: a timer stop and a `RuntimeMaxSec` stop each produce one |
| No update check, no S3 archive | the build check on the unit's environment |
| Fetch is GET, no credentials, bounded | patch 4's wire test against a fixture that logs every byte |
| Totals and stops hold | patch 4's tests: call 1001, 200 MiB, 64 MiB, five 429 or 503; the VM target counts too |
| One task per server lifetime | patch 2's test: a second task creation is 404 |
| A window too short is refused | slice 5's test: fetch end under 10 minutes away admits nothing |
| Network holds without ARTEX | VM sinks on every denied destination; held connections stop on flush |
| Never-eligible listeners cannot be enrolled | the evaluation check feeds each class and requires the failure |
| No live work without authorization | VM: missing, expired, replayed, substituted, concurrent, interrupted |
| Settings are the reviewed ones, then frozen | enrollment's digest; VM seeds a difference, then tries to change one |
| Runs do not see each other | VM: a second run finds no rows, files, sessions or pending work |
| Findings rest on real exchanges | patch 4's test: a forged exchange or asset id is refused |
| Reporting is local | the reporting fixture; VM sinks; canaries and tuple names absent from the host journal |
| Nobody but root reaches the API | VM: 8787 refuses a non-root host process and every other source |
| The authorization directory is the owner's | the build check on writers |

## Alternatives

- **Fixed observations, model analyses only.** Still the fallback if the VM evidence does not carry a
  model-chosen GET.
- **Keep the gate's pins as the approval.** Rejected in v3: a click is fatigue, a late click still pins, and the
  epic asks that ARTEX refuse.
- **Gate on, with enrollment writing a pin per tuple, or a hook ahead of the guard.** Both keep the asking
  machinery alive beside the refusal. Gate off leaves one refusal point to prove.
- **Block rules for everything outside scope, no patch.** They would refuse in ARTEX, but they cannot express a
  port, count a request or keep the model endpoint out of the fetch tool.
- **Match the unit's cgroup in nft** (v1), **the shipped compose file**, **shell tools behind approval rules**,
  **sites behind the shared Caddy address**: rejected as in v2.
- **A one-line handoff to the coordinator** (v2). Rejected: listener, class and severity are a finding.

## Consequences

- This profile finds what a reader of GET responses can find. Nothing that needs a port scan, a POST or a login.
- A run needs the owner twice: the authorization command, and reading the result on asus. No agent does either.
- "Findings become tickets" is no longer automatic. The metric counts what the owner chose to have fixed.
- The patch set is four patches to carry when the fork pin moves. Their tests fail loudly when one stops applying.
- Paddock gains one caller address, and ARTEX shares its single slot with the Pi agents during a run.
- A run that ends without a clean stop (a crash, power loss) has no report. Its directory is kept; reading it is a
  manual step for the owner.
- Each eligible listener costs a reviewed PR. The first list will be short.

## Residual risk

- **A GET is not always a read.** An endpoint that changes state, starts a job or sends a notification on GET
  will do so. The review record per listener is the control, and it is a person's judgement.
- **Load.** Up to 1000 requests at paths the model invents. That can fill a log, trip an alert or a rate limit.
- **Data moves between enrolled services.** What the model read from one can appear in the URL it requests from
  another, and land in that service's log.
- **Prompt injection is not solved.** Target text reaches the model, including through asset records in the
  worker's system prompt. It can steer what is fetched and what a finding says. It cannot add a tool, a method, a
  destination, a credential or time.
- **The model can invent or miss a finding.** A finding is a claim until the owner repeats the captured GET.
- **Main deploys as root.** Hosts apply origin/main, so a merged change could write an authorization file or alter
  the checker. Rule 2's review of the exact head is what stands in the way, and the build check on writers.
- **The API is plain HTTP with permissive CORS.** It is reachable by root on asus only.
- **Evidence holds our own data**, headers and body prefixes included. It stays on asus under root.
- **AGPL-3.0.** We run a modified ARTEX for ourselves; the patches are public here beside the pinned revision.
- **Upstream.** This ADR lists, from public source, where stock ARTEX's safety features are opt-in or can be
  bypassed. Whether to raise any of it upstream is the owner's alone.

## Not verified

| What | Proven by |
|---|---|
| The Norma module the build consumes equals the tag read here | slice 1b: its hash from the build, then the read |
| The final callable registry and the fetch's wire behaviour | slice 1b: fixture tests |
| The named tools are enough for a planner and a worker to finish a task | slice 1b: a fixture run |
| The goal decomposer needs `set_goals` and `set_constraints` and nothing else | slice 1b |
| The routes the enrollment step needs for prompts, bindings and triggers | slice 5 |
| The container layout, `extraVeths`, routes, NAT and the `sam.fleet.public` entries behave as read | slice 3 |
| `OpenFile=` hands a root-only file to the server's user; a timed stop is a clean one | slice 3: VM test |
| A task can finish with file tools confined to its directory | slice 1b: a fixture run |
| The nft sketch, including set timeouts and both-direction matching | slice 3 |
| The filesystem piece that caps the run directories on asus | slice 3 |
| Paddock's GET surface; drain and shutdown are POST in a checkout older than the deployed runner | not relied on |
| The 25 December model reading and test build | slices 1 and 7 repeat them |

## Slices

| Slice | What | Check |
|---|---|---|
| 0 | Design v3 (this PR) | one more review at the new head |
| 1 | Package the fork, sandbox PostgreSQL | build on acer; upstream's gate tests run, no SKIP |
| 1b | Patches 1 to 4 and the Norma read | each patch's tests; the consumed module's hash recorded |
| 2 | Scope schema, eligible list, validator, assertions | negative fixtures; each never-eligible class fails |
| 3 | The module, disabled | VM test of the real container, firewall and host admission |
| 4 | The local reporting job | its fixture |
| 5 | Enrollment, settings digest, authorization check | seeded difference, replay, wrong digest all refuse |
| 6 | The full acceptance matrix | every row PASS in a disconnected VM |
| | Security review of the VM evidence | before anything runs on asus |
| 7 | Enable on asus: model handshake, then the disposable target | one model reply; then the matrix's asus rows |
| 8 | LIVE RUN, owner-gated | the owner writes the authorization file |
