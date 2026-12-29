# 0100: Paddock's Qwen4 drives ARTEX with a GET-only fetch, inside its own network namespace

## Status

Proposed, design v4 (25 December 2026, nixos-config#2041). Design only: no scan, probe or task has run against
any service. v1, v2 and v3 were reviewed; this text (v4) replaces them. Implementation and disconnected VM tests
may proceed. The dry run on asus and the live run wait for the VM acceptance evidence and its security review.

Amended the same day for a second owner request: a standing ARTEX service with a browser UI at
`artex.sammasak.dev`. The amendment is the section "Standing service and browser UI". Everything before it
describes the per-run assessment profile and stays true for an assessment run.

Amended 26 December 2026 for a third owner request, verbatim: "for artex give herdr worker the e2e task to get it
up and running using qwen4 on paddock and to use authentik user for sign in". Read as: the person Authentik has
signed in at the edge is the ARTEX user, with no setup token and no ARTEX password. The fork's edge identity patch
does it; "Sign-in: the Authentik user is the ARTEX user" below replaces the first-password flow.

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

### One branch, four patches, two builds

Each patch is one single-purpose commit on the branch `homelab` of sammasak/ARTEX, created at `ab40834`, with a
row in that branch's `PATCHES.md`. This repo holds no patch file: the package pins `homelab` by rev. The fork's
`main` carries nothing of ours; it only fast-forwards from BaaRai/ARTEX through the sync job. Files, intent and
tests are in `docs/artex/patch-set.md`; how upstream is taken in is "Fork branch and upstream sync" below. No
setting, flag or database row switches a patch. There are two builds of the one branch, told apart at build time
by the `embedui` tag: the per-run build this section describes, and the standing build with the UI (see
"Standing service and browser UI"). In short:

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

- ARTEX runs in a NixOS container `artex-run` on asus (systemd-nspawn, the standard piece), never started at boot.
  The container module's defaults are overridden where they hurt: `ephemeral` on, so the root is empty at every
  start and the guest journal is not linked into the host's; `nix.enable = false`, so the Nix daemon socket is not
  bound in; `networking.useHostResolvConf = false` with no nameserver; IPv6 disabled inside; and `Restart=no` on
  `container@artex-run`, which otherwise restarts on failure.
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

One veth, host side `artexrun0`, on a /30 outside the LAN and outside the guests' 10.233.0.0/16. It is created
through the container's `extraVeths`, so no `ve-*` interface exists and ADR 0067's table never sees it. The /30
is added to asus's NAT sources for forwarded targets.

**Routes inside, exactly.** The container module gives an extra veth one route, to the host's end of the /30, and
no default route. The container's network setup adds one host route per address it may reach, each through that
end: asus's LAN address, where Paddock listens, and the address of each eligible listener's host. Nothing else
is routed, so any other destination fails inside the container before the table is asked.

**Host admission, exactly.** The host firewall would refuse the container, whose address is no fleet host's. Each
port the container may reach on asus gets a `sam.fleet.public` entry on interface `artexrun0` with its reason: the
port of `paddock-asus`, and the port of each eligible listener asus serves. This is the mechanism the guests'
`ve-+` entries use. It widens the keyless Paddock's callers by one source, the container. A target on another
host must already hold asus in its listener's `from`, and sees asus's address.

These are the per-run objects, each with its own name: container `artex-run`, veth `artexrun0`, table
`inet artexrun`, set `run_targets`, units `artexrun-firewall.service`, `artexrun-admit.service` and
`artexrun-enroll.service`. The standing service's objects carry the plain `artex` names and are a different
container, veth, table and set.

**The table `inet artexrun`** is loaded by `artexrun-firewall.service` as ADR 0067 loads its table: one `nft -f`
transaction, `networking.nftables.flushRuleset` refused, `container@artex-run` bound to the unit. A sketch;
slice 3 renders it and runs `nft --check`:

```
table inet artexrun {
  set run_targets { type ipv4_addr . inet_service; flags timeout; }
  chain input {   # container to host
    type filter hook input priority filter; policy accept;
    iifname != "artexrun0" accept
    meta nfproto ipv6 drop
    ip saddr $guest ip daddr $asus tcp dport $paddock accept
    ip saddr $guest ip daddr . tcp dport @run_targets jump paced
    ip saddr $guest tcp sport 8787 ct state established accept
    counter drop }
  chain output {  # host to container
    type filter hook output priority filter; policy accept;
    oifname != "artexrun0" accept
    meta nfproto ipv6 drop
    ip saddr $asus tcp sport $paddock ip daddr $guest ct state established accept
    ip saddr . tcp sport @run_targets ip daddr $guest ct state established accept
    ip daddr $guest tcp dport 8787 meta skuid root accept
    counter drop }
  chain forward { # container to and from another host
    type filter hook forward priority filter; policy accept;
    iifname != "artexrun0" oifname != "artexrun0" accept
    meta nfproto ipv6 drop
    iifname "artexrun0" ip saddr $guest ip daddr . tcp dport @run_targets jump paced
    oifname "artexrun0" ip saddr . tcp sport @run_targets ip daddr $guest ct state established accept
    counter drop }
  chain paced {
    ct state new limit rate over 2/second burst 4 packets drop
    ct state new limit rate over 600/hour burst 20 packets drop
    ct count over 2 drop
    accept }
}
```

- **Admitted, all TCP over IPv4:** container to Paddock's listener; container to each tuple in `run_targets`; root on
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
  it answers, its routes, how it authenticates, whether it forwards, whether it calls out, whether a GET writes,
  and the worst a GET can cost. The shape is `docs/artex/scope.example.json`.
- **Never eligible, by assertion:** egress proxies (`github-egress` and any like it), the store caches, the
  model endpoint (Paddock, the gateway's listener and its site), ARTEX itself (its site and its listeners), a
  name whose GET writes (the ntfy site), a port that is not TCP or is zero, and any entry whose record says it
  forwards, calls out or writes on GET. No entry can waive these. Every listener on the edge host, and every
  listener on a port `sam.fleet.public` also opens (SSH, DNS, the tailnet), is never eligible either: a listener
  can waive nothing. A check feeds each of these to the evaluation and requires the failure.
- **A site, refused unless its entry waives it:** a `sam.fleet.sites` name is refused for the edge host, the site
  name and the edge's 443 that `sam.fleet.public` opens, and, when Caddy proxies it, for `fixed-relay`. The owner
  allowed the seven edge sites on 26 Dec 2026: no name under the domain has a public record, so a site is reached
  from the LAN and the tailnet only. A site's entry passes a class only by naming it in `waives`, once, and its
  reason is in the PR its `reviewedIn` names. A waiver of a class the entry is not refused for fails, so a waiver
  opens that class for that site and nothing else.
- **A proxy to fixed upstreams is not forwarding (decided 26 Dec 2026, nixos-config#2213).** Six of the seven
  sites are Caddy reverse proxies, so a record that called every relay forwarding left only `herman` enrollable.
  The fetch's guarantee is that the model cannot add a destination, a credential or time (Residual risk). An
  egress proxy adds a destination and a credential and the model endpoint adds self-invocation; a vhost that
  dials only addresses fixed in this repo adds neither, its upstream is simply the target. So `forwards` and
  `callsOut` stay unwaivable and mean what a GET with no credential can make an entry relay to or call beyond the
  fixed upstreams `lib/artex-scope.nix` lists per site. The check holds that list to the text of the edge's Caddy
  sites as `modules/homelab/edge.nix` sets it: each site's `reverse_proxy` lines and its `import authentik` must
  dial exactly the listed upstreams at their addresses from `sam.fleet`, one upstream a line; any other import,
  `forward_auth`, `php_fastcgi`, `invoke`, `copy_response`, a `to` or `dynamic` upstream, a network log output or
  `tracing` in a site fails, as does a virtual host beyond the sites, a site alias, a virtual host served under a
  name other than its own, Caddy settings or a Caddyfile given beside the text, or shared Caddy text that dials
  anything but Authentik. It reads the option values, not the Caddyfile. Such a site is refused for `fixed-relay`
  until its entry waives it and describes the upstream a credential-less GET reaches and the gate that stops it.
  A plain waiver of `forwards` was rejected: it is a reviewer's say-so and treats ntfy like Grafana.
- **Three sites stay out whatever their record says.** `llm-gateway` fronts Paddock, the model ARTEX runs on.
  `artex` is the assessor itself; the Grafana site shows the same edge and Authentik path. `ntfy` takes a publish
  by GET from anyone on every topic but the fleet's (`modules/homelab/ntfy.nix`, `auth-default-access`), the
  first residual risk, a GET that is not a read; `writesOnGet` gives that a field for every entry. `auth`,
  `grafana`, `otlp` and `herman` can be enrolled, each by its own reviewed PR.
- **One enrolled site opens the edge's 443 at the network layer for all seven,** since `run_targets` holds
  address and port. Only the fetch's exact host comparison keeps a run off the other sites; the fork owes a
  fixture test that a manifest holding one site refuses another site's name at the same address and port.
- **An entry named like a site is the site,** never a listener of the same name: `<site>.<domain>` over HTTPS at
  the edge host's address, port 443. A site `sam.fleet.public` does not open on that port is refused.
- **The selection for a run is a file on asus**, root-owned, never committed: a version and a list of entry
  names. Address and port come from the eligible list and `sam.fleet`, never from the file.

### Authorization and order

The owner's one command, from a real terminal with `sudo`, resolves the selection into the **manifest** and shows
it: tuples (listener, address, port, scheme), the one operation (GET), the totals and limits, the model id and
endpoint, the package's store path, the settings digest and the rendered firewall file. It writes the
authorization file: the manifest's digest, a run id, the mode (`plan-only` admits no tuple, or `read-only`), and
`not_before` and `not_after` as absolute UTC times at most 120 minutes apart.

Units, in order. One small typed program does the checking; systemd can test that a file exists, not that a
digest matches.

1. `artexrun-firewall.service`: the table, set empty.
2. `artexrun-admit.service`: under a lock, and only while no run is active, re-resolves the manifest and compares
   the digest; checks the times; moves the file into a replay ledger that is outside every run directory; creates
   the run directory and its secrets; writes the manifest for the container. A second use of a run id fails.
3. `container@artex-run`: PostgreSQL, then ARTEX, idle.
4. `artexrun-enroll.service`: applies the settings, reads them all back and compares the digest. Only then does it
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
| stop begins | a timer 10 min before `not_after`; `RuntimeMaxSec=6300` on `container@artex-run` if earlier |
| stop may take | `TimeoutStopSec=600` on `container@artex-run`; 540 on the report unit, the default elsewhere |
| reserve | at least 10 minutes from fetch end to stop for the pause, then up to 10 for the report |

Every clean stop of the container, the timer and `RuntimeMaxSec` included, runs the reporting job: it is the stop
action of a unit ordered so that ARTEX stops first and PostgreSQL last. The module's unit sets no stop timeout of
its own, so without the two values above the host's default would cut the report short.

### Kill switch, in order

1. `nft flush set inet artexrun run_targets`. Target traffic stops in both directions, whatever ARTEX does. This
   is the run's set. The standing table `inet artex` has a set of its own that is always empty.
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
| Container | `artex`, kept between starts | `artex-run`, `ephemeral` |
| Veth, host side | `artex0` | `artexrun0` |
| Table and set | `inet artex`, set `targets`, never written | `inet artexrun`, set `run_targets` |
| Firewall unit | `artex-firewall.service` | `artexrun-firewall.service` |
| Other units | the UI and metrics proxy sockets | `artexrun-admit.service`, `artexrun-enroll.service` |
| Package | `pkgs.artex`, built with the `embedui` tag | `pkgs.artex-run`, built without it |
| Patches active | 1, edge identity, and the standing parts of 2 | 1 to 4, the per-run parts of 2 |
| Scope | none: the set is empty, for good | the manifest's tuples, for the window |
| Reaches | Paddock, nothing else | Paddock and the manifest's tuples |
| Operator | browser: edge and Authentik; ARTEX takes the Authentik username | root on asus, the typed program; no browser |
| Secrets | ARTEX's own key files; no password needed | per run, by descriptor; setup refused |
| State | one state directory on asus, kept | a fresh run directory, never mounted again |

No object is shared and no name is shared. Every per-run section above uses the right-hand names; the run's kill
switch flushes `inet artexrun run_targets` and never names the standing table.

What keeps the two apart:

- **No shared state.** Different containers, state directories, databases and key files. A session token from
  the standing service is signed with a key the run server never sees, so it is not a session there.
- **No shared network.** Each veth has its own /30, table and set. The standing set `inet artex targets` is
  never written: no unit in the repo does it, and a build check holds that. Slice 5's admit step writes
  `inet artexrun run_targets` only.
- **No UI in the run build.** The UI is compiled in only with the `embedui` tag (`server/webui_embed.go:1`,
  `server/webui_stub.go:1`). `pkgs.artex-run` is built without it, and a build check fails if its binary carries
  the tag.
- **No ingress to a run.** The `artex-ui` listener is proxied to the standing container's address only. The
  run's API keeps the root-only rule of the Network section.
- **Never both at once.** `container@artex` and `container@artex-run` each carry `Conflicts=` on the other, so
  starting either stops the other cleanly. Slice 5's admit step also refuses while `container@artex` is active:
  the owner stops the standing service first, on purpose. The conflict is the backstop for a switch or reboot
  of asus during a run. That starts the standing container and so ends the run with a clean stop and a report,
  which is the safe direction: target traffic stops. Paddock has one slot in any case.

A task made in the standing service is not an assessment. Patch 1 gives no role a shell, a subprocess or a fetch
tool, and the table admits Paddock only, so such a task can talk to the model and to nothing else. The first real
assessment stays owner-gated through slices 5 to 8, unchanged.

### The standing container, in full

The per-run "Process and state" list does not apply by reference. This is the standing list.

- **Container.** NixOS container `artex` on asus, started at boot, not `ephemeral`. `nix.enable = false`, so no
  Nix daemon socket inside. `networking.useHostResolvConf = false` and no nameserver. IPv6 disabled inside.
  CPU, memory and task limits. It restarts on failure, the container module's default, stated here because a
  restart resumes unfinished tasks until patch 2 pauses them; a resumed task still reaches only the model.
- **State.** One directory on asus, bound in: ARTEX's data directory, its key directory beside it, and the
  PostgreSQL cluster. Nothing else from the host is bound in.
- **Server.** User `artex`, unprivileged, an empty capability bounding set, `NoNewPrivileges`,
  `ProtectProc=invisible`, `ProcSubset=pid`. Flags: `-exec-uid -1`; `-proxy ""`, because stock ARTEX otherwise
  starts its recording proxy on 127.0.0.1:8788 (`cmd/artex/main.go:103`); `-addr` on the veth address, port
  8787. No binary on the unit's `PATH`.
- **PostgreSQL** inside the container, one auth line, `local artex artex peer`. No password exists.
- **Environment, a named list held by a build check.** Set: `ARTEX_PG_DSN` (the socket), `ARTEX_JWT_KEY_DIR`,
  `ARTEX_LLM_PROVIDER=ollama`, `ARTEX_LLM_BASE_URL` (from the fleet listener), `ARTEX_LLM_MODEL` (from
  `homelab.paddock`), the four budget variables below, `NORMA_DISABLE_RIPGREP=1`, `ARTEX_SKILL_DIR` (an empty
  directory in the store: the default, `skills` beside the binary, is in the read-only store and does not exist, so
  `GET /api/skills` answered 500, #2269; the empty one lists no skill, gives the agents none and takes no write),
  `ARTEX_METRICS_ADDR` (see
  "Metrics"), and the three edge identity settings: `ARTEX_EDGE_USER_HEADER=X-Authentik-Username`,
  `ARTEX_EDGE_PEERS=10.234.0.1` and `ARTEX_EDGE_USERS` from `homelab.artex.edgeUsers` (see "Sign-in"). Nothing
  else. In particular
  not set: `ARTEX_UPDATE_CHECK`, `ARTEX_ARCHIVE_STORAGE`, `ARTEX_LLM_PROXY`, `ARTEX_TRUSTED_PROXIES`,
  `ARTEX_SECRET_KEY`, `ARTEX_CONFIG`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`. An assertion refuses a model URL
  that is not the fleet listener's.
- **The model is configured by environment only.** A saved profile would win over the environment
  (`server/server.go:289-303`), and every route that saves one is refused, so none exists and the three
  variables are the configuration (`agent/provider.go:230`).
- **Budgets.** `ARTEX_TASK_BUDGET_TOKENS=400000`, `ARTEX_TASK_BUDGET_TURNS=80`,
  `ARTEX_INTENT_BUDGET_TOKENS=120000`, `ARTEX_INTENT_BUDGET_TURNS=25`, the run profile's values
  (`agent/budget.go:84-93`). Unset means unlimited, so they are in the named list. A task's spend is restored
  from the database after a restart, so a restart does not refill it.
- **Task timeout.** Stock ARTEX takes it from the request only: `timeout_seconds`, where 0 means none
  (`server/server.go:1703,1744-1745`). Neither the environment nor the edge can force it. The standing part of
  patch 2 does: a missing or zero value becomes 3600 seconds and a larger one is cut to it. Until patch 2 the
  budgets are what stops one task from holding Paddock's slot, and pause is always served.
- **Journal.** The guest's journald uses volatile storage (see "First start").
- **Network.** Private network, one extra veth `artex0`, a route to the host end and to asus's LAN address for
  Paddock, no default route. Table `inet artex`, loaded by `artex-firewall.service`, to which the container is
  bound: default deny in both directions on `artex0`; admitted are the container to Paddock's listener, the UI
  proxy and root on the host to port 8787, the metrics proxy and root on the host to port 8789, and their
  replies. The set `targets` exists with rules keyed on it
  in both directions, as in the run's table, and stays empty. No IPv6, ICMP, UDP or DNS.

What differs from the run container: it is kept, starts at boot and restarts; it makes its own keys instead of
taking them by descriptor; it has no manifest, admit or enroll unit; and it has an ingress.

### What the UI may and may not do

May: pass Authentik, which signs the person in to ARTEX, read status, tasks, model exchanges, findings, logs and
settings, create a task, and pause or resume one. No password is set, entered or changed.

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
| Make the browser fetch from elsewhere | the site's Content-Security-Policy | C header |

"Paddock only" is the table `inet artex`: the container reaches Paddock's listener and nothing else. "C routes"
is PR C's check of every route against the rendered site. "B sinks", "B processes" and "B paths" are PR B's VM
test: packet sinks on every denied destination, the process list, and the key directory's place.

### Routes

The UI calls nearly every API route (`web/src/lib/api.ts`), so the rule is a positive list, by method and path.
ARTEX registered 285 routes at `ab40834` (`server/server.go:755-1056`, `server/finding_traffic.go:84-90`,
`server/side_questions.go:276-285`), and the pinned rev with edge identity registers the same 285
(`modules/homelab/artex-routes.json`). 104 are served, 181 refused. A refused route answers 404.

| Routes | Decision | Why |
|---|---|---|
| `GET /api/auth/status` | served | status, and the edge identity sign-in |
| `GET /api/health`, `/ready`, `/stats` | served | status |
| `POST /api/auth/login` | refused | no password needed; Authentik signs in |
| `POST /api/auth/init` | refused | no first password; ARTEX makes no setup token while edge identity is on |
| `POST /api/tasks` | served | create a task; what it writes is listed below |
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
| `POST /api/llm/test`, `/llm/models` | refused | calls a URL from the request (`:842,1017`); see below |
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
| Scope, asset, company, credential, goal, constraint routes | refused | scope |
| Workspace, archive, category, template, finding, task edits; `gc` | refused | not in the list |

The file manager's root is the data directory (`server/workspace.go:29`); the ScopeSentry reads connect at
`server/sync_scopesentry.go:101,172,215`.

**"Talk to the model" stays a task.** `POST /api/llm/test` makes one small completion, but with the provider, base
URL and proxy from the request body, which the edge cannot read. The table holds it to Paddock's listener, yet a
crafted base URL could aim that POST at another Paddock path, drain included, for every user on the list
(`agent/provider.go:162-171` only appends `/v1` and the endpoint, so a trailing `?` turns them into a query). So
it stays refused. A signed-in user reaches the model through ARTEX's own provider,
the environment's configuration, by creating a task (`POST /api/tasks`, served, bounded by the budgets) and reads
the exchange back from `GET /api/llm/records` (served).

**What `POST /api/tasks` really writes.** Besides the description and goal, the body may carry `name`,
`category_id`, `timeout_seconds`, `plan_heartbeat_seconds`, `plan_quiet_mode`, `llm_profile_id`,
`llm_profile_ids`, `llm_rotate`, `source_task_ids`, `company_ids`, `target_gate`, `seed_first_intent`,
`coverage_enabled`, `intercept_rules` and `credentials` (`server/server.go:1694-1715`). Three of these store
more than a task row: task credentials, task intercept rules, and the target. `seed()` parses a target out of
the text and upserts it into the global asset table (`server/server.go:1951-1980`). So the one served write
route does write an asset, although the asset routes are refused. Profile and company ids can name only rows
that exist, and no route that makes one is served. All of it is inert here: nothing in the standing service can
dial a target, and no later slice reads the standing database.

**Matching is per segment, not by prefix.** In Caddy a path pattern that ends in `*` matches every longer path,
so a naive pattern for `GET /api/tasks/{id}` would also serve `/api/tasks/1/credentials` and the side-question
routes. Each served row is therefore rendered as an anchored expression in which `{id}` is exactly one path
segment, and the method is part of the match.

**PR C's check sends real requests.** The per-route list, all 285 rows, is data in PR C, generated from the
route table of the pinned source; a registered route with no decision fails the build, so moving the pin cannot
add an undecided route. The check runs the rendered site against a backend fixture that records what arrives.
For each refused route it sends one concrete instance and these variants: `%2F` in place of a slash, a doubled
slash, a `..` segment, a trailing slash, and the path in upper case. Each must answer 404 and leave the fixture
untouched. For each served route one concrete instance must arrive unchanged.

**How the served `GET` handlers were vetted.** Each handler body was searched for a subprocess, an outbound
request, a file write, a settings write and an engine start. Three matches, all harmless: a temp directory
removed after an export (`server/server.go:2443`), the skills directory created if missing (a no-op: it is the
empty store directory `ARTEX_SKILL_DIR` names), and an error name.
The search did not follow calls into helpers, and it missed one that the review found: `GET /api/health` with a
session calls the update check, which asks api.github.com when `ARTEX_UPDATE_CHECK` is set
(`server/server.go:1086`, `server/update_check.go:18-44`). The variable is not in the standing environment list
and the table admits no such destination. PR C's VM check is the proof for the rest: every served `GET`, then
the sinks and the process list.

### What the browser may load

Model text is rendered in the owner's browser. Transcripts, findings and reports go through react-markdown
(`web/src/components/markdown.tsx:54`). It emits no script, but it keeps an http or https image URL, and an
image is fetched without a click. So `![](https://grafana.sammasak.dev/...)` in model output would make the
owner's browser send a GET that carries the owner's `sammasak.dev` cookies, Authentik's included, and an outside
URL could carry data out in its query string. That path skips the container, the empty set and enrollment.
ARTEX itself sets only `frame-ancestors` (`server/server.go:1067`).

The `artex` site therefore sets its own Content-Security-Policy, replacing ARTEX's:

```
default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;
font-src 'self'; connect-src 'self'; frame-src 'none'; object-src 'none'; worker-src 'none'; base-uri 'self';
form-action 'self'; frame-ancestors 'self'
```

What the embedded UI needs beyond `'self'`, read from its source at `ab40834`:

| Need | Where | Policy |
|---|---|---|
| An inline script sets the theme before paint | `web/src/scripts/theme-boot.tsx:112` | inline script |
| Next's static export inlines page data as scripts | `web/next.config.mjs`, `output: "export"` | inline script |
| An inline style block for charts; style attributes | `web/src/components/ui/chart.tsx:95` | inline style |
| The coverage graph draws from `data:` images | `coverage-graph-tab.tsx:59` under `web/src/app` | `data:` images |
| Fonts are local files | `web/src/lib/fonts/registry.ts:3` | `font-src 'self'` |
| API calls and both event streams are same-origin | `web/src/lib/api.ts:138,212-224` | `connect-src 'self'` |

No external origin is needed: every outside URL in the UI source is sample text or a placeholder. No
`'unsafe-eval'` and no `blob:` source is granted. PR C's check asserts the exact header on a page and on an API
answer, and scans the built UI for an inline script, an `eval` or an origin this table does not explain; the
build, not this reading of the source, is what decides. Inline script stays allowed because the export needs it.
The policy does not make injected markup harmless by itself; react-markdown emitting no raw HTML does that.

A link is not covered. Model text can contain a link, and a click on it is a normal navigation that no policy
stops. See "Residual risk".

### Where the refusal sits

At the edge, by path, until patch 2 exists. Then in both places.

The edge site serves the static UI, and under `/api/` only the served rows; any other method or path gets Caddy's
own 404 and never reaches asus. The ingress does not wait for patch 2, for three reasons. The browser reaches
ARTEX through the edge and no other way. The list is positive, so an unknown route is refused. And what a refused
route could do if it did run is already bounded by the container: Paddock is the only destination, and there is
no binary to start.

**What the edge rule does not cover: a caller that does not come through Caddy.** There are two.

- **Root on asus** reaches the API on the veth. Root can do anything on asus already.
- **A process on the edge host.** A fleet listener admits by source address, so anything on acer could open
  `artex-ui` directly, past Authentik and the path rules. acer runs agent panes, so this is not hypothetical.
  With edge identity there is no password behind it: such a caller could send `X-Authentik-Username` itself
  and be signed in. The output rule below is what stops it, and the caller stays inside the container's limits.

Two things are chosen from source to narrow the second.

- **Only Caddy may open the listener.** The edge host gets one output rule: a connection to asus's `artex-ui`
  port from any user but `caddy` is rejected. It is the shape ADR 0067's table already uses for the egress
  listeners (modules/workers/core/firewall.nix:43-45). Guests on acer do not pass an output chain, and that same
  table already holds each guest to its own address and services. Root on acer is not stopped; root there
  already owns Caddy.
- **No header names the peer.** `ARTEX_TRUSTED_PROXIES` stays unset, so `X-Forwarded-For` is never read, and
  the edge identity check reads only the socket's peer address. The login route is refused at the edge and no
  password exists, so the login limiter guards nothing reachable; the sign-in never touches it.

Patch 2's standing list then refuses in ARTEX itself, which closes what is left.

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
- **Authentik admits any of its users; ARTEX admits a list.** The gate's application has no policy binding
  (domain-gate.yaml:23-32), so every Authentik user passes the edge. ARTEX signs in only the usernames in
  `homelab.artex.edgeUsers`: the owner's, `sammasak`, and the coordinator's check login, `claude-coordinator`,
  which the owner's request for a Playwright check needs. A user whose username is not on the list gets 403
  from `GET /api/auth/status` and no session. The match is on the username, which can change; see "Residual
  risk".
- **`claude-coordinator` is an AI check login.** Once listed it has full use of ARTEX, as the owner has. It is
  listed because the owner asked for the Playwright verification through it, and deleting its one entry from
  `homelab.artex.edgeUsers` removes it.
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

**The hop from acer to asus is plain HTTP on the LAN**, as grafana's hop to black-pi is. The username header and
the session token cross it.

### How the edge reaches the UI

One new fleet listener, `artex-ui`, on asus, `from` the edge host only, in the shape of the grafana listener
(fleet.nix:567-571). This is the only new opening from another host. On asus itself the container gains the
`artex0` entry to Paddock's port, the mechanism the Network section describes for the run's veth, and root keeps
its path to the API.

**The forwarding piece is `systemd-socket-proxyd`, not a DNAT.** Both are standard. The proxy gives the tighter
rule, for three reasons read from modules/core/network.nix.

- With the proxy, the socket listens on asus itself, so the connection passes the host's input chain. That is
  where network.nix renders the listener's rule, admitting exactly the `from` addresses (lines 33 to 41), and
  where its assertion fails any other opening (line 196). The edge-only source is enforced by the piece that
  already enforces every listener.
- With a DNAT, the packet is forwarded, never input. The listener's rule would not see it, and the `artex`
  table would have to match the edge's address itself: a second, hand-written copy of the rule.
- With the proxy, the container sees one peer, the host end of its /30, under the proxy's own user. The table
  admits port 8787 from that user and from root, and from nothing forwarded at all.

Inside the container the API listens on the veth address (`-addr`; the default is loopback,
`cmd/artex/main.go:101`).

### Sign-in: the Authentik user is the ARTEX user

ARTEX has one account, `ARTEX`. The fork's edge identity patch (sammasak/ARTEX `PATCHES.md`, row
`edge-identity`) lets a proxy that has already authenticated the person name them in a header. It is on only
when three settings are set, and the module sets all three:

- `ARTEX_EDGE_USER_HEADER=X-Authentik-Username`, the header the outpost's answer carries.
- `ARTEX_EDGE_PEERS=10.234.0.1`, the only direct TCP peer that may assert it. ARTEX reads the socket's remote
  address, never `X-Forwarded-For` or any other header.
- `ARTEX_EDGE_USERS`, the comma-joined `homelab.artex.edgeUsers`, a typed list compared exactly. Empty refuses
  everyone.

**The hop, and why `10.234.0.1` is the right peer.**

1. The browser reaches Caddy on acer. The `artex` site refuses a non-LAN source, then `import authentik` asks the
   outpost; signed out is a 302 to Authentik. Signed in, `copy_headers` deletes every client-sent
   `X-Authentik-Username` and sets the outpost's value (the `caddy-edge` check holds that order).
2. Caddy opens asus's `artex-ui` listener, port 11541. On acer the table `inet artex-edge` resets that connection
   from any user but Caddy's; on asus the host firewall admits port 11541 from acer's address only.
3. `artex-ui.socket` hands the connection to `systemd-socket-proxyd`, which runs as `artex-ui` and dials the
   container's API at `10.234.0.2:8787` over `artex0`. Its source is the host end, `10.234.0.1`. The table
   `inet artex` admits that dial from `artex-ui` and root only.
4. ARTEX sees peer `10.234.0.1` and the header. A listed user gets `{"initialized": true, "token": ...}`, the
   normal seven-day session a password login issues, with `Cache-Control: no-store`; the login page stores it
   and opens the UI. An unlisted, empty or repeated value gets 403. Any other peer, and the same peer without
   the header, get the stock answer.

`tests/artex-vm.nix` proves the end on asus: through the socket the header signs in and an unlisted user gets 403;
from inside the container (peer `10.234.0.2`), with forged `X-Forwarded-For` and `Forwarded` too, there is no
session. Root on asus dials from `10.234.0.1` as well and is signed in; root owns asus already. The
`artex-metrics` proxy dials from `10.234.0.1` too, but only to port 8789, the metrics listener, which serves
`GET /metrics` alone: `GET /api/auth/status` with the header through it answers 404 with no token (asserted).
`tests/artex-edge-vm.nix` proves the edge: a forged header in any letter case never reaches the upstream, signed in
or signed out. The fork's gate tests prove the rest, including that the path never counts against the login
limiter and writes no username or token to a log or a metric.

### Metrics

Amendment, 26 December 2026 (#2041). The fork's `homelabmetrics` package starts a second listener only when
`ARTEX_METRICS_ADDR` is set; until now it was unset, so ARTEX served no metrics. The standing service sets it to
the veth address, port 8789, so the listener is part of the standing service:

- **What it serves.** `GET /metrics` only, the Prometheus text format; another method is 405 and another path 404,
  so neither the API nor the UI is reachable on it. The series are counts and states: task runs and tasks by
  outcome and status, findings by severity and status, the usage ledger's model calls, tokens and latency, the
  database read and the build's rev. No label carries a finding's text, a target, a listener or a task name,
  and none is added in this repo.
- **Who reaches it.** A second fleet listener, `artex-metrics`, on asus, `from` black-pi, Prometheus's host, only,
  through its own `systemd-socket-proxyd` socket under its own user, in the shape of `artex-ui`. The table
  admits port 8789 from that user and root on the host, as 8787 from the UI proxy; the container's links and
  routes do not change, and it gains no new destination. On asus no local process can open the socket: it
  gets the output reject the UI port has.
- **Where it shows.** Prometheus job `artex`, and the Grafana page `artex` on black-pi.

### First start, with no new secret

No sops secret, token or recipient is added. ARTEX makes its own keys, and no password is needed. On an
instance where one was set before 26 December 2026 it stays in the database: password login and change are
refused at the edge, so it is unreachable from a browser, and the edge session simply carries its version.

1. On first start ARTEX writes `jwt.key` and `secret.key`, mode 0600, into its key directory
   (`server/auth.go:78-128`, `db/secrets.go:33-34,274`). The module sets `ARTEX_JWT_KEY_DIR` to a directory
   beside the data directory, not under it, so the file routes and the file tools cannot name it
   (`config/config.go:58-61`).
2. Stock ARTEX makes and logs a one-time setup token on every start while no password is set
   (`server/auth.go:327-359` at `ab40834`). With edge identity on it makes none and logs one line saying so, so
   `POST /api/auth/init` always answers 403 and `/setup` is never needed. The edge refuses that route anyway.
3. The guest journal stays volatile. The container is not ephemeral, and the container module then links a
   persistent guest journal into the host's journal directory (`--link-journal=try-guest`, line 213 of the
   container module in the pinned nixpkgs, `23bf3288`). The module sets the guest's journald to volatile storage:
   the guest journal lives in the guest's `/run`, is never on disk, is not linked, and is gone when the container
   stops. asus ships its host journal only.
4. The owner opens `https://artex.sammasak.dev`, passes Authentik, and the UI opens signed in. Nobody runs a
   command on asus, reads a journal, or types a token or a password.

A session lasts seven days in the browser's storage and in a cookie (`web/src/lib/auth.ts:21-23`). When it
expires, the UI goes to its login page, which signs in again through Authentik. Signing out does the same.

### Fork branch and upstream sync

The rule is nixos-config#2055; this is its record for ARTEX.

- **Parent.** sammasak/ARTEX is a fork of BaaRai/ARTEX. Autumn-27 is only the Go module path.
- **`main` is a pure mirror.** Nothing of ours has ever been on it. It fast-forwards from BaaRai/ARTEX through
  the sync job, `gh repo sync sammasak/ARTEX --source BaaRai/ARTEX --branch main`, which refuses if the
  branches have diverged. It stands at `ab40834`, 2287 commits behind.
- **`homelab` holds our patches.** It was created at `ab40834`, the rev every reviewed claim, build and test in
  #2041 was made against. Each patch is one single-purpose commit that arrives by a PR on sammasak/ARTEX with
  its row in `PATCHES.md`: purpose, files, and "offered upstream: owner's call, not offered". Where the code
  allows, a patch sits behind a build flag, in a new file or in a hook, so that an upstream merge does not
  touch it.
- **nixos-config pins `homelab` by rev** (`?ref=homelab&rev=...`) and keeps only the names of the tests its
  check phase requires. No patch file lives in this repo.
- **Pushing anything to BaaRai/ARTEX stays the owner's.** Fork PRs are opened with the repository named, so one
  cannot land on the parent by default.

Upstream is taken in four tested steps, never one jump.

| Step | Merge into `homelab` | Commits |
|---|---|---|
| 1 | tag `v0.7.0` | 122 |
| 2 | tag `v0.7.1` | 526 |
| 3 | tag `v0.7.2` | 1149 |
| 4 | upstream `main` at the day's head | 490 |

Each step is one PR on the fork that merges that upstream point into `homelab`: a merge, never a rebase or a
force-push. It passes only with all four of:

1. **The fork's own CI** green on the PR.
2. **The patch tests, which are the tripwire.** `TestOneSessionConstructor` fails the build when upstream adds
   or moves a place that creates an agent session, and the role registry tests fail when a tool appears that is
   not on a role's list.
3. **One consumer build** of `pkgs.artex` in nixos-config at the merged rev.
4. **A re-read** of this ADR's claims against the new source, for every claim a patch leans on, recorded on the
   PR.

A conflict or a red tripwire opens a ticket that names the patch.

Two more conditions come from this amendment and are not #2055's. The pin PR's route check must find no
registered route without a decision. And the module's VM test is read green on the new rev before anything runs
on it; that reading is not part of the pin PR's merge check, because VM tests run on the scheduled path.

Order against the rest of #2041: the deploy and the disconnected VM matrix proceed on `ab40834` plus patches,
the source that was reviewed. The steps run beside them as their own tickets. No assessment run of any kind
happens on a rev whose claims were not re-read.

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
- **The per-run objects are renamed**, all of them: `artex-run`, `artexrun0`, `inet artexrun`, `run_targets`
  and the `artexrun-` units. The standing service holds the plain names because the module in progress uses them.
- **The guest journal is volatile.** It was chosen to keep stock ARTEX's setup token off asus's disk; with edge
  identity no token is made, and it still keeps ARTEX's log out of the shipped journal. The standing service's own
  log does not survive a stop.
- **Patches 2 and 3 differ by build.** Patch 2 has standing parts and per-run parts, and patch 3 applies to the
  run build only, all chosen by the `embedui` tag at build time. Still no setting switches a patch.
- **The task timeout is not enforced until patch 2.** Stock ARTEX reads it from the request only. Budgets are
  enforced from the first deploy.
- **No trusted proxy is named.** No header is ever taken as a client address. The login route is refused at the
  edge, so per-browser counting is not needed.
- **Authentik, not an ARTEX password, signs in.** The owner asked for it on 26 December. ARTEX's own password
  gave a second factor only against an Authentik user who was not the owner; the list of allowed usernames does
  that now while each listed name is held by its intended person, and the edge's output rule and the asus firewall keep anyone else from asserting a username.
- **Inline script is allowed by the site's policy.** The static export needs it. Images, frames, connections,
  fonts, objects and workers are held to the site itself.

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
| A waiver opens its class for its site only | the evaluation check: each class kept, a listener waiving, each unwaivable class waived |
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
| The UI serves only the decided routes | PR C: every one of the 285 routes against the rendered site |
| No undecided route after a pin move | PR C: a registered route with no decision fails the build |
| One new site, nothing else on the edge | PR C: `caddy-edge` facts; evaluation shows one new virtual host |
| The site is behind Authentik and LAN only | PR C: forward auth before the proxy; non-LAN source gets 403 |
| The site is live as a user sees it | PR D: verify-service, red before deploy, green after |
| No setup token, no password; Authentik signs in | fork gate tests; artex-vm: no token logged, the header signs in |
| Only the UI proxy's address may name the user | assertion and artex-eval seeds; artex-vm: inside the container, no session |
| The upstream gets the outpost's username only | artex-edge-vm: a forged header in any case never arrives |
| Only listed Authentik usernames get a session | fork gate tests; artex-vm: an unlisted user gets 403 |
| Standing environment is the named list | PR B: build check on the unit's environment; no update check |
| One task cannot hold Paddock without end | PR B: budget variables in the list. Patch 2: timeout clamp test |
| The UI listener admits the edge host only | PR B: network.nix's listener rule; VM: another source is refused |
| Only Caddy opens the listener from the edge | PR C: the output rule; VM: another user on the edge is rejected |
| The browser loads from the site only | PR C: the exact policy header on a page and on an API answer |
| The policy fits the built UI | PR C: scan of the built UI for inline script, `eval` and other origins |
| A refused route cannot be reached by spelling | PR C: one instance and five variants per refused route, all 404 |
| The run build has no UI | slice 1b: build check that `pkgs.artex-run` carries no `embedui` tag |
| Modes never overlap | `Conflicts=` both ways; slice 5: admit refuses while `container@artex` is active |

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
- The edge gains a seventh site, and a list of 104 served routes to re-decide whenever the pin moves.
- No ARTEX password is needed. Whoever holds a listed Authentik username holds ARTEX; adding or removing one is
  a PR to `homelab.artex.edgeUsers`. Removal stops new sessions at the next deploy; a session already issued
  stays valid for up to seven days unless `jwt.key` is rotated (root on asus deletes it, then restarts the
  container).
- A UI page that calls a refused route shows an error. Chat, the file manager, MCP, skills, notifications and
  every settings form are such pages. That is the design, not a defect.
- Stopping the standing service before a run is a manual step for the owner. A switch or reboot of asus during
  a run ends the run, cleanly and with a report, because the standing container starts and the two conflict.
- A standing task ends at 400000 tokens or 80 turns, whichever comes first. A longer conversation is a new task.
- The edge host gains one output rule, and the site one response header.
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
- **The metrics proxy shares the UI proxy's peer address.** Both `systemd-socket-proxyd` units dial from
  `10.234.0.1`, so ARTEX cannot tell them apart by peer. The metrics one reaches port 8789 only (the table admits
  `artex-metrics` there and nowhere else), and that listener has no API, so it cannot sign in. A change that
  pointed it at 8787 would let black-pi sign in by header; the table's reviewed rules in `artex-eval` hold the
  ports.
- **The edge rule is not ARTEX's rule, and no password backs it.** Until patch 2, root on asus, or root or
  Caddy's own user on the edge host, reaches every route by naming a listed user in `X-Authentik-Username`. Other
  users on the edge host are stopped by the output rule, and other hosts by asus's firewall. What such a caller
  gains is bounded by the container: Paddock only, no binary.
- **Paddock can be asked for anything.** A task or a refused route that did run can send Paddock any request,
  POST included. Paddock has no key. Its drain and shutdown routes are the exposure; see "Not verified".
- **Holding a listed Authentik username is holding ARTEX.** Authentik admits every user it has; ARTEX admits the
  owner and `claude-coordinator`. That check login's password is in sops, readable by the owner's key only.
- **ARTEX trusts the Authentik username, and an Authentik user can change it.** The header is
  `X-Authentik-Username`, not a stable id. Live reading by the coordinator's check login on 26 December 2026,
  Authentik 2026.5.6: `GET /api/v3/flows/executor/default-user-settings-flow/` offers `username` as an editable
  field (type `username`, not read-only). `/api/v3/admin/settings/` answers 403 to that login, so the system
  setting itself was not read.
- **A listed name is safe only while its intended person holds it.** Authentik keeps usernames unique, so a
  listed name can be taken only while it is free. `claude-coordinator` exists (read from
  `/api/v3/core/users/me/`). `sammasak` was taken from the vault, not from Authentik, and is confirmed only when
  the owner's own sign-in works. If it were free, any Authentik user could rename to it and sign in; and if a
  listed user renames themselves, the old name becomes free for anyone. So "a user not on the list gets 403"
  holds only while every listed name is held by its intended person. The gate's closing mechanism is now in the
  repo and staged on `homelab.artex.ownerUid` (default null). While it is null the edge identity stays on
  `X-Authentik-Username` and `homelab.artex.edgeUsers` by design, so the owner keeps access while the owner's uid
  is unknown. Setting `homelab.artex.ownerUid` to the owner's uid flips ARTEX to `X-Authentik-Uid` and the uids in
  `homelab.artex.edgeUserUids` plus that uid, a one-line change, which a username rename no longer unseats.
  `claude-coordinator`'s uid is pinned already (read from `/api/v3/core/users/me/`), so the coordinator is
  rename-proof the moment the switch flips; the owner's uid is not read by the check login (403) and must not be
  guessed. The fork patch takes any header name and `copy_headers` already strips and sets `X-Authentik-Uid`, so no
  fork or edge change is needed. Turning username change off in Authentik stays the owner-only alternative, and the
  username-change blueprint lock is #2182's second layer. The gate is not closed until the owner's uid is filled.
- **Plain HTTP between acer and asus.** A LAN observer on that path reads the username header and the session
  token, as it could read the password before. asus admits port 11541 by acer's source address, so a LAN host
  that takes acer's address could send its own header and be signed in: by ARP spoofing while acer is up, or by
  simply configuring `192.168.10.110` while acer is off or asleep, with no spoofing at all. Before edge identity
  it would also have needed the password.
- **Root inside the container can pose as the peer.** It could add `10.234.0.1` inside the container's network
  namespace and connect from it. ARTEX itself runs with no capabilities, so this needs root in the container,
  which already owns ARTEX's state.
- **A session lasts seven days**, is held in browser storage and a `SameSite=Lax` cookie, and ARTEX also
  accepts a token in a query string. CORS is open, as before. The cookie means a request forged by another
  `sammasak.dev` page can create or pause a task; it cannot reach a refused route. `GET /api/auth/status` now
  returns a session, but another origin cannot read it: with CORS's `*` the browser sends no Authentik cookie,
  so that request gets the 302, and a credentialed one may not be read under `*`.
- **Model text is shown in a browser**, on a `sammasak.dev` origin beside the Authentik cookie. The site's
  policy stops the fetches that need no click: an image, frame, font, stylesheet or connection to any other
  origin, on the LAN or outside. Two things remain. A link in model text is a normal navigation when the owner
  clicks it: the browser then sends a GET to whatever it names, with the owner's cookies if that is one of our
  sites, and with whatever the model put in the URL. And inline script is allowed, so the policy would not
  contain markup that became script; that rests on react-markdown emitting no raw HTML. Read a link before
  clicking it.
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
| No setup token is logged; volatile guest journal is not linked or shipped | artex-vm: "edge identity is on, no setup token; the guest journal stays in the guest" |
| The owner's Authentik username is `sammasak` (the vault's 2026-07-06 Authentik postmortem); not read from Authentik | the owner's own sign-in |
| The edge identity switches to `X-Authentik-Uid` with pinned uids when `homelab.artex.ownerUid` is set | staged, not yet flipped (owner uid unknown); artex-uid-vm proves the uid arm, artex-edge-vm the strip; see "Residual risk" |
| The UI is usable with only the served routes | PR C's VM, then the owner's first visit |
| Served `GET` handlers do no work below the handler body | PR C's VM: sinks and process list |
| A tailnet client reaches the site with a LAN source address | PR D |
| The router forwards nothing to the edge; no public record exists | the owner; not readable from the repo |
| `systemd-socket-proxyd` in front of a container address, and the table's rule for its user | PR B |
| The policy header fits the built UI: no `eval`, no other origin, the inline scripts as read | PR C |
| Caddy's path matching for the encoded variants; the reading is from its documented behaviour | PR C |
| The edge's output rule holds guests too, through ADR 0067's table | PR C |
| The Go binary records its build tags, so the `embedui` check can read them | slice 1b, or another form |
| `Conflicts=` between two `container@` units stops the other cleanly, report included | slice 3 |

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
| B | Standing module on asus: container, table, Paddock wiring, budgets, `artex-ui` | VM: ready, model, sinks |
| C | Edge site `artex`: Authentik, LAN only, route list, policy header, output rule | 285 routes and variants |
| D | verify-service check for the site | red before deploy, green after |

B, C and D are the amendment's slices and come before 3. They need slices 1 and 1b's patch 1 only, and C waits
for patch 1 at a graded head. What they give the later slices:

- **Slice 3** takes B's container definition, veth and route setup, the `sam.fleet.public` entry for Paddock,
  the firewall unit and table template, and the VM fixtures (model endpoint, sinks), each under the run's own
  name. It adds the `ephemeral` run container, `OpenFile=`, the restart overrides, the size cap and the
  `Conflicts=` pair.
- **Slice 5** takes B's Paddock wiring and adds the refusal while the standing service is active.
- **Slice 6** takes B's VM subtests as the start of matrix rows 6, 7, 8, 10, 18 and 26.
- **Slice 7** finds the model handshake already proven on asus by B's deploy; it repeats it for the run build.
- **Slices 2, 4 and 8** reuse nothing from B, C or D and are unchanged.
- **Slice 1b** adds `pkgs.artex-run` without the `embedui` tag, and the check that it has none.
- **Patch 2** takes C's route list as its standing list and its test table.
