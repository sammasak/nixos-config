# 0100: Paddock's Qwen4 drives ARTEX with a GET-only fetch, inside its own network namespace

## Status

Proposed, design v4 (25 December 2026, nixos-config#2041). Design only: no scan, probe or task has run against
any service. v1, v2 and v3 were reviewed; this text (v4) replaces them. Implementation and disconnected VM tests
may proceed. The dry run on asus and the live run wait for the VM acceptance evidence and its security review.

Amended the same day for a second owner request: a standing ARTEX service with a browser UI at
`artex.sammasak.dev`. The amendment is the section "Standing service and browser UI". Everything before it
describes the per-run assessment profile and stays true for an assessment run.

## Context

The owner forked ARTEX (sammasak/ARTEX, a fork of BaaRai/ARTEX; Go, AGPL-3.0, an LLM-driven penetration-test
assistant) and asked that the local Paddock Qwen4 drive it to assess our own services, with findings we then
fix. #2041 sets four hard rules: enrolled owned assets only, non-destructive by default, local only, and an
owner-gated first live run.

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
  with no session at all: the custom tool test, notification and search tests, model discovery and test
  (`server/server.go:971,918,921,1017,842`), MCP save and refresh (`:978,981`), the ScopeSentry sync (`:987`)
  and side questions (`server/side_questions.go:276`).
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

Each patch is one single-purpose commit on the branch `homelab` of sammasak/ARTEX, created at `ab40834`, with a
row in that branch's `PATCHES.md`. This repo holds no patch file: the package pins `homelab` by rev. The fork's
`main` is not pushed to. Files, intent and tests are in `docs/artex/patch-set.md`; how upstream is taken in is
"Fork branch and upstream sync" below. The build is the assessment build: the patches are not switched by a
setting. There are two builds of the one branch, told apart by the `embedui` build tag: the per-run build this
section describes, and the standing build with the UI (see "Standing service and browser UI"). In short:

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
- **Operator access is root on asus.** There is no browser session in the per-run profile: status and pause go through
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

## Standing service and browser UI

Amendment, 25 December 2026. The owner, verbatim: "also deploy artex on homelab using paddock. artex.sammasak".
Read as: ARTEX runs as a standing service on asus, its model is Paddock, and its web UI answers at
`https://artex.sammasak.dev` through the edge. Nothing here has been built, started or requested.

The request names no port. The epic said asus:5000; on asus that port is the store cache, and Paddock answers on
`sam.fleet.listeners.paddock-asus`, port 11540 (modules/core/fleet.nix). The module derives the URL from the
listener. What is observed wins over the text.

### Two modes

| | Standing service | Per-run assessment profile |
|---|---|---|
| Purpose | look at ARTEX, talk to the model, read tasks | one authorized run against enrolled listeners |
| Container, veth | `artex`, `artex0`, kept between starts | `artex-run`, `artexrun0`, `ephemeral` |
| Build | `homelab` with the `embedui` tag: UI in | `homelab` without the tag: no UI in the binary |
| Patches active | 1, and 2 with the standing route list | 1 to 4, 2 with the per-run route list |
| Scope | none: the target set is empty, for good | the manifest's tuples, for the window |
| Reaches | Paddock, nothing else | Paddock and the manifest's tuples |
| Operator | browser: edge, Authentik, then ARTEX login | root on asus, the typed program; no browser |
| Secrets | ARTEX's own key files; the owner's password | per run, by descriptor; setup refused |
| State | one state directory on asus, kept | a fresh run directory, never mounted again |

The sections above were written when there was one container and say `artex` and `artex0` for the per-run
profile. From here the standing service holds those two names, because the module being built now uses them, and
slice 3 builds the per-run container as `artex-run` on `artexrun0` with its own /30, table and target set.

What keeps the two apart:

- **No shared state.** Different containers, state directories, databases and key files. A session token from
  the standing service is signed with a key the run server never sees, so it is not a session there.
- **No shared network.** Each veth has its own table. The standing table's target set is never written: no unit
  in the repo does it, and a build check holds that. Slice 5's admit step writes the run's set only.
- **No UI in the run build.** The UI is compiled in only with the `embedui` tag (`server/webui_embed.go:1`,
  `server/webui_stub.go:1`). The run package is built without it, so there is no page to serve.
- **No ingress to a run.** The `artex-ui` listener forwards to the standing container's address only. The run's
  API keeps the root-only rule of the Network section.
- **Never both at once.** Slice 5's admit step refuses while `container@artex` is active. The owner stops the
  standing service first, a clean stop with its state kept. Paddock has one slot, and one mode at a time is
  simpler to reason about than two.

A task made in the standing service is not an assessment. Patch 1 gives no role a shell, a subprocess or a fetch
tool, and the table admits Paddock only, so such a task can talk to the model and to nothing else. The first real
assessment stays owner-gated through slices 5 to 8, unchanged.

### What the UI may and may not do

May: pass Authentik, sign in to ARTEX, set the first password, read status, tasks, model exchanges, findings,
logs and settings, create a task, and pause or resume one.

| May not | Enforced by | Check |
|---|---|---|
| Move the model off Paddock, add a provider | model and settings writes refused; Paddock only | C routes; B sinks |
| Use a cloud key | none is set; the module asserts it | B assertion |
| Set a proxy, search backend or notification | settings, channel writes refused; Paddock only | C routes; B sinks |
| Add an MCP server or custom tool | routes refused; patch 1 connects and offers none | C routes; #2049 |
| Run anything on the server | executing routes refused; no binary on `PATH` | C routes; B processes |
| Read or write server files | file routes refused; keys outside the data directory | C routes; B paths |
| Enroll a target | no admit unit, selection or authorization; set empty | B set writers |
| Assess a real service | no fetch or shell in any role; Paddock only | #2049; B sinks |

"Paddock only" is the `artex` table: the container reaches Paddock's listener and nothing else. "C routes" is
PR C's check of every route against the rendered site. "B sinks", "B processes" and "B paths" are PR B's VM
test: packet sinks on every denied destination, the process list, and the key directory's place.

A task's text may name a target, and `POST /api/tasks` can store `target_gate` and task credentials with it
(`server/server.go:1784,1804`). They are inert: nothing in the standing service can dial a target.

### Routes

The UI calls nearly every API route (`web/src/lib/api.ts`), so the rule is a positive list, by method and path.
ARTEX registers 285 routes at `ab40834` (`server/server.go:755-1056`, `server/finding_traffic.go:84-90`,
`server/side_questions.go:276-285`). 106 are served, 179 refused. A refused route answers 404.

| Routes | Decision | Why |
|---|---|---|
| `GET /api/auth/status`, `/health`, `/ready`, `/stats` | served | status |
| `POST /api/auth/login` | served | sign in |
| `POST /api/auth/init` | served | first password; refuses once one is set (`server/auth.go:422-423`) |
| `POST /api/tasks` | served | create a task |
| `POST /api/tasks/{id}/control` | served | `pause` or `resume` only (`server/server.go:1279`) |
| `POST /api/active` | served | open a task in the UI; resumes it like `resume` (`:1259`) |
| Every other `GET`, except the rows below | served | reads: tasks, model records, findings, settings, logs |
| `GET /api/workspace/*`, `/skills/{name}/files*` | refused | file manager on the data directory |
| `GET /api/sync/scopesentry/*` | refused | connects out when configured |
| `GET /api/traffic*`, `/task-archives*`, `/chat/mentions`, `/mcp/{id}/tools` | refused | part of refused features |
| `GET /api/tasks/{id}/credentials` | refused | the credential store |
| Side questions, all methods | refused | model work outside a task (`server/side_questions.go:276`) |
| `POST /api/auth/change-password` | refused | not in the list above; a later decision |
| `POST /api/tools/custom/test`, `/settings/python/detect` | refused | executes on the server (`:971,974`) |
| MCP save, refresh and delete | refused | connects or starts a subprocess (`:978-981`) |
| `POST /api/llm/test`, `/llm/models` | refused | calls a URL from the request (`:842,1017`) |
| Notification channel test, delivery retry | refused | sends (`:918,920`) |
| `POST /api/settings/web-search/test` | refused | sends (`:921`) |
| `POST /api/traffic/replay`, `/traffic/ingest` | refused | stores traffic, sends a stored request (`:899,900`) |
| `POST /api/sync/scopesentry/*` | refused | connects out (`:984,987`) |
| Chat, conversations, deepen, retests, reruns, lessons | refused | model work the list does not name |
| `PUT /api/settings`, `POST /api/llm`, `/llm/profiles*` | refused | model, proxy, search, capture, noise |
| Task model binding, retry policy, pool reset | refused | model settings |
| Notification channel, trigger, agent, prompt, tool writes | refused | settings |
| Custom tool, skill, visibility and MCP writes | refused | settings |
| Guard rule, judge, tool config, decision, exemption, pin writes | refused | approval settings |
| Scope, asset, company, credential, goal, constraint writes | refused | scope |
| Workspace, archive, category, template, finding, task edits; `gc` | refused | not in the list |

The file manager's root is the data directory (`server/workspace.go:29`); the ScopeSentry reads connect at
`server/sync_scopesentry.go:101,172,215`.

The per-route list, all 285 rows, is data in PR C, generated from the route table of the pinned source. Its check
fails on a registered route with no decision, so moving the pin cannot add an undecided route.

How the served `GET` handlers were vetted: each handler body was searched for a subprocess, an outbound request,
a file write, a settings write and an engine start. Three matches, all harmless: a temp directory removed after
an export (`server/server.go:2443`), the skills directory created if missing, and an error name. The search did
not follow calls into helpers. PR C's VM check is the proof: every served `GET`, then the sinks and process list.

### Where the refusal sits

At the edge, by path, until patch 2 exists. Then in both places.

The edge site serves the static UI, and under `/api/` only the served rows; any other method or path gets Caddy's
own 404 and never reaches asus. The ingress does not wait for patch 2, for three reasons. The browser reaches
ARTEX through the edge and no other way. The list is positive, so an unknown route is refused. And what a refused
route could do if it did run is already bounded by the container: Paddock is the only destination, and there is
no binary to start.

What the edge rule does not cover, stated plainly: a caller that does not come through the edge. Root on asus
reaches the API on the veth. A process on the edge host can open the `artex-ui` listener directly, because a
listener admits by source address; it skips Authentik and the path rules. Both still need ARTEX's own password
for anything past `/api/auth/*`, `/api/health` and `/api/ready`, and both stay inside the container's limits.
Patch 2's standing list closes this by refusing in ARTEX itself.

PR C is not proposed for merge until the package the module uses includes patch 1 at a graded head.

### Edge and Authentik, as read in this repo

- **A site** is an entry in `sites` in modules/homelab/edge.nix (lines 59 to 111), which becomes the virtual host
  `<name>.sammasak.dev` on the wildcard certificate (lines 153 to 160). Its name must also be in
  `sam.fleet.sites` (modules/core/fleet.nix:533-540; the assertion is edge.nix:198), and its backend goes into
  the `caddy-edge` check's facts (edge.nix:236-242). black-pi probes every site
  (modules/homelab/monitoring/blackbox.nix:13-23); an Authentik site needs the `https_302_auth` exception that
  grafana has (line 19).
- **Authentik is attached** by `import authentik` inside the site's `route` block, as grafana does
  (edge.nix:66-69). The snippet (edge.nix:142-151) sends each request to the embedded outpost on the edge's
  loopback first.
- **No per-site credential.** One proxy provider in `forward_domain` mode with cookie domain `sammasak.dev`
  covers every subdomain (modules/homelab/authentik/blueprints/custom/domain-gate.yaml:8-21) and is bound to the
  embedded outpost (lines 36 to 42). A new site needs no application, client id, secret or sops entry, so there
  is no owner command for Authentik.
- **Authentik admits any of its users.** The gate's application has no policy binding (domain-gate.yaml:23-32).
  The coordinator's own check login is such a user. So Authentik keeps strangers out; ARTEX's password, which
  only the owner sets and knows, is what makes the session the owner's.
- **TLS ends on our Caddy on acer.** The certificate is a Let's Encrypt wildcard by DNS-01 (edge.nix:119-120,
  modules/homelab/acme.nix:1,37). Cloudflare hosts the DNS zone and sees the challenge record, not the traffic.
- **Nothing fronts the edge in this repo**: no tunnel, proxy or CDN is declared. Inside, lenovo's AdGuard
  answers `*.sammasak.dev` with the edge's LAN address (hosts/lenovo-21CB001PMX/configuration.nix:179-186). The
  tailnet arrives through lenovo's subnet route (modules/homelab/tailscale.nix:48); acer runs no client.
- **Not provable from the repo:** whether the router forwards port 443 from outside, and whether a public record
  exists. The edge's firewall admits 443 from any source (fleet.nix:673-677).

**Local only, applied.** No third party sees the traffic, so the settled decision asks for no restriction. This
text adds one anyway, because the repo cannot show the edge is closed to the outside: the `artex` site refuses a
client outside `sam.fleet.lanCidr` with 403, the way the otlp site refuses a non-fleet source (edge.nix:82-88).
A LAN browser and black-pi's probe pass. A tailnet client passes if lenovo's route presents it with a LAN
address; PR D's check reads that, and the range is widened only if it fails.

**The hop from acer to asus is plain HTTP on the LAN**, as grafana's hop to black-pi is. The password and the
session token cross it.

### How the edge reaches the UI

One new fleet listener, `artex-ui`, on asus, `from` the edge host only, in the shape of the grafana listener
(fleet.nix:567-571). modules/core/network.nix renders its rule and fails any other opening. The module forwards
that port to the container's API with one standard piece, a DNAT in the `artex` table or `systemd-socket-proxyd`.
This is the only new opening from another host. On asus itself the container gains the `artex0` entry to
Paddock's port that the Network section already describes, and root keeps its path to the API.

Inside the container the API listens on the veth address (`-addr`; the default is loopback,
`cmd/artex/main.go:101`). `ARTEX_TRUSTED_PROXIES` names the one address the edge's requests arrive from, so the
login limiter counts the browser and not the edge (`server/login_limit.go:148-162`).

### First start, with no new secret

No sops secret, token or recipient is added. ARTEX makes its own.

1. On first start ARTEX writes `jwt.key` and `secret.key`, mode 0600, into its key directory
   (`server/auth.go:78-128`, `db/secrets.go:33-34,274`). The module sets `ARTEX_JWT_KEY_DIR` to a directory
   beside the data directory, not under it, so the file routes and the file tools cannot name it
   (`config/config.go:58-61`).
2. While no password is set, every start makes a one-time setup token and logs it (`server/auth.go:327-359`).
   Stock ARTEX cannot be told not to: there is no flag, and patch 3, which removes it, belongs to the run build.
3. So the log must not travel. The container is not ephemeral, and the container module then links a persistent
   guest journal into the host's journal directory (`--link-journal=try-guest`, line 213 of the container
   module in the pinned nixpkgs, `23bf3288`). The module sets the guest's
   journald to volatile storage: the guest journal lives in the guest's `/run`, is never on disk, is not linked,
   and is gone when the container stops. asus ships its host journal only.
4. The owner reads the token, from a real terminal:

   ```
   ssh -t asus-b460m sudo nixos-container run artex -- journalctl -u artex -o cat --grep 'Setup token'
   ```

   The token prints to that terminal and nowhere else. `sudo` logs the command line, which holds no token.
5. The owner opens `https://artex.sammasak.dev/setup`, passes Authentik, pastes the token and sets a password of
   at least 12 characters (`server/auth.go:36`). The token is cleared and `/api/auth/init` answers 403 from then
   on (`server/auth.go:422-423,460-462`).

Two things the flow cannot avoid. The token line also goes to ARTEX's own log, which it keeps in its database
and shows on the UI's log page (`server/logsink.go:46-67`); by the time anyone can read that page the token is
dead. And a session lasts seven days in the browser's storage and in a cookie (`web/src/lib/auth.ts:21-23`).

### Fork branch and upstream sync

Our patches are commits on `homelab` of sammasak/ARTEX, one purpose each, each with a `PATCHES.md` row. `homelab`
was created at `ab40834`. The fork's parent is BaaRai/ARTEX. Its `main` is 2287 commits ahead of `ab40834` and is
taken in four merge steps, never one: `v0.7.0` (122 commits ahead), `v0.7.1` (648), `v0.7.2` (1797), then `main`
(2287). The three tags and `main` lie on one line of history, each containing the one before.

A step is: merge the tag into `homelab`, never rebase; resolve; run the checks; move this repo's pin by its own
reviewed PR. The next step starts only when the one before has passed. A step passes when all four hold:

1. **Patches intact.** Every `PATCHES.md` row still names a commit on `homelab` whose change is present after
   the merge, and the source check for the single session constructor passes.
2. **Tests green, none skipped.** The package builds at the new rev and each patch's named tests pass; a skipped
   test fails the build.
3. **Routes decided.** The route check finds no registered route without a decision. A new route is refused
   until a reviewed change says otherwise.
4. **The module holds.** The module's VM test is green with the new package: ready, model fixture reached,
   nothing else reached, target set empty.

The line numbers in this ADR are at `ab40834` and are re-read at each step.

## Declared variations

Where this text departs from the settled decisions, and why.

- **Per-run secrets are made by the admit step, not by sops. This touches rule 3** (secrets are the owner's). The
  JWT key, `ARTEX_SECRET_KEY` and the password are random values made after the owner's authorization. They guard
  only that run's API, which only root on asus can reach. They give no reach to any host, account or service, and
  they are dead when the run ends: run state, like a session nonce. Sops values would be the same in every run,
  against the per-run decision, and would put a long-lived secret in the repo. No agent sees or prints them.
- **Patch 4 replaces the fetch implementation** and is the refusal, with the gate off. A wrapper around the
  library's fetch cannot capture the exchange or choose the dial address, and the stock gate can only ask.
- **No browser UI in the per-run profile; its API is root-only.** With nothing to click, a browser session is
  only attack surface. The standing service has a UI; it is a separate mode with no scope (see its section).
- **The report is the container's stop action**, not a step before the stop, so a timed stop reports too.
- **The container is `ephemeral`**: an empty root at every start, and no guest journal linked into the host's.
- **The planner has no fetch.** Only the worker reaches a target; the main agent and chat have no tools.
- **`-exec-uid -1` is passed**, where the decision said no `-exec-uid`. Leaving it unset only logs that the drop is
  unavailable; `-1` states it (`server/execpriv.go:49-53`). Both do no privileged work.
- **The enrichment resolver is left in place.** It is built with public resolvers (`enrich/enrich.go:71-75`),
  nothing in this revision calls it, and the container has no route for it. A patch would be a fifth to maintain.
- **The matrix has more rows than the reviews listed**: rows were split where one hid two results.

From the amendment:

- **The site is closed to non-LAN sources** although no third party sees its traffic. The settled decision asked
  for that only if one did. The repo cannot show that the edge is closed to the outside, and the rule costs one
  matcher.
- **The refusal at the edge is a positive list**, not a list of the dangerous routes. The UI calls nearly every
  route, so a deny list would have to be complete to be safe.
- **Chat, conversations and password change are refused**, and `resume` and `POST /api/active` are served. The
  settled list said sign in, read, create and pause. Pause and resume are one route with a body the edge does
  not read, and the UI opens a task through `/api/active`.
- **The per-run container is renamed** `artex-run`, since the standing service holds `artex`.
- **The guest journal is volatile.** Stock ARTEX always logs the setup token; this keeps it off asus's disk and
  out of the shipped journal. It also means the standing service's own log does not survive a stop.
- **Patches 2 and 3 differ by build.** Patch 2 carries two route lists and patch 3 applies to the run build
  only, both chosen by the `embedui` tag at build time. Still no setting switches a patch.
- **The upstream sync's four pass conditions are this author's wording.** nixos-config#2055 could not be read
  while this was written; the four steps and the patch-commit rule are from the driver's message.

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
| Standing service reaches only Paddock | PR B's VM: model fixture reached, every other sink silent |
| Standing target set stays empty | PR B: build check that no unit writes it; VM reads it |
| No secret added for the standing service | PR B: no `sops.secrets` entry; assertion on cloud key variables |
| The setup token stays off the host journal | PR B's VM: the owner command prints it; host journal has none |
| The UI serves only the decided routes | PR C: every one of the 285 routes against the rendered site |
| No undecided route after a pin move | PR C: a registered route with no decision fails the build |
| One new site, nothing else on the edge | PR C: `caddy-edge` facts; evaluation shows one new virtual host |
| The site is behind Authentik and LAN only | PR C: forward auth before the proxy; non-LAN source gets 403 |
| The site is live as a user sees it | PR D: verify-service, red before deploy, green after |
| Modes never overlap | slice 5: admit refuses while `container@artex` is active |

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
- The patch set is four commits to carry on `homelab` through each upstream merge, 2287 commits in four steps.
  Their tests fail loudly when one stops holding.
- asus runs ARTEX around the clock. It shares Paddock's one slot with the Pi agents whenever a task runs.
- The edge gains a seventh site, and a list of 106 served routes to re-decide whenever the pin moves.
- The owner holds one more password. It is in no vault and no sops file; losing it is a step on asus as root.
- A UI page that calls a refused route shows an error. Chat, the file manager, MCP, skills, notifications and
  every settings form are such pages. That is the design, not a defect.
- Stopping the standing service before a run is a manual step for the owner.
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
- **AGPL-3.0.** We run a modified ARTEX for ourselves; the patches are public commits on the fork's `homelab`
  branch, and this repo names the pinned rev.
- **The edge rule is not ARTEX's rule.** Until patch 2, a process on the edge host or root on asus that holds
  the ARTEX password reaches every route. What it gains is bounded by the container: Paddock only, no binary.
- **Paddock can be asked for anything.** A task or a refused route that did run can send Paddock any request,
  POST included. Paddock has no key. Its drain and shutdown routes are the exposure; see "Not verified".
- **Authentik admits every user it has**, agents' check logins included. ARTEX's password is the owner's gate.
- **Plain HTTP between acer and asus.** A LAN observer on that path reads the password and the session token.
- **A session lasts seven days**, is held in browser storage and a `SameSite=Lax` cookie, and ARTEX also
  accepts a token in a query string. CORS is open, as before. The cookie means a request forged by another
  `sammasak.dev` page can create or pause a task; it cannot reach a refused route.
- **Model text is shown in a browser.** Task and model output reaches the owner's browser on a `sammasak.dev`
  origin, beside the Authentik cookie. An injection that became script there is not ruled out by this design.
- **The setup token sits in ARTEX's own log table** after first start. It is dead once the password is set.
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
| The owner command prints the token; volatile guest journal is not linked or shipped | PR B's VM test |
| The UI is usable with only the served routes | PR C's VM, then the owner's first visit |
| Served `GET` handlers do no work below the handler body | PR C's VM: sinks and process list |
| A tailnet client reaches the site with a LAN source address | PR D |
| The router forwards nothing to the edge; no public record exists | the owner; not readable from the repo |
| Which piece forwards `artex-ui`, and the address ARTEX then sees | PR B |
| nixos-config#2055's own wording of the sync pass conditions | the coordinator compares |

## Slices

| Slice | What | Check |
|---|---|---|
| 0 | Design v4 (PR #2043) and this amendment | one more review at the new head |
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
| B | Standing module on asus: container, table, Paddock wiring, `artex-ui` | VM: ready, model fixture, sinks |
| C | Edge site `artex`, Authentik, LAN only, the route list | all 285 routes; one new site |
| D | verify-service check for the site | red before deploy, green after |

B, C and D are the amendment's slices and come before 3. They need slices 1 and 1b's patch 1 only, and C waits
for patch 1 at a graded head. What they give the later slices:

- **Slice 3** takes B's container definition, veth and route setup, the `sam.fleet.public` entry for Paddock,
  the firewall unit and table template, and the VM fixtures (model endpoint, sinks). It adds the `ephemeral`
  run container, `OpenFile=`, the restart overrides and the size cap.
- **Slice 5** takes B's Paddock wiring and adds the refusal while the standing service is active.
- **Slice 6** takes B's VM subtests as the start of matrix rows 6, 7, 8, 10, 18 and 26.
- **Slice 7** finds the model handshake already proven on asus by B's deploy; it repeats it for the run build.
- **Slices 2, 4 and 8** reuse nothing from B, C or D and are unchanged.
- **Patch 2** takes C's route list as its standing list and its test table.
