# 0099: Paddock's Qwen4 drives ARTEX against our own services, inside an egress allowlist

## Status

Proposed (25 December 2026, nixos-config#2041). Setup and design only: no scan, probe or task has run against any
service. The first run against the enrolled scope is owner-gated (slice 8).

## Context

The owner forked ARTEX (sammasak/ARTEX, Go, AGPL-3.0, an LLM-driven penetration-test assistant with a web UI) and
asked on 25 December 2026 that the local Paddock Qwen4 drive it to assess our own services, with findings returned
as tickets we fix. #2041 sets four hard rules: owned assets only on an explicit allowlist, non-destructive by
default, local only, and an owner-gated first real run.

Read from the fork at `ab40834` and from asus on 25 December:

- **Paddock.** It is not on asus port 5000: that port is the store cache, and `/v1/models` there answers 404.
  Paddock serves on `sam.fleet.listeners.paddock-asus`, `http://192.168.10.113:11540`, with no key
  (modules/homelab/paddock.nix). `GET /v1/models` there returned 200 in OpenAI shape with one model,
  `Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002`, `function_calling: true`, `context_length: 131072`. The chat route
  `/v1/chat/completions` is in the runner's router and was not called. Paddock runs one sequence at a time
  (`max_batch = 1`), and its firewall admits acer's gateway and black-pi's Prometheus only.
- **LLM backend.** Environment only: `ARTEX_LLM_PROVIDER` (`anthropic`, `openai`, `openai-responses`, `ollama`),
  `ARTEX_LLM_BASE_URL`, `ARTEX_LLM_MODEL`, `OPENAI_API_KEY`. Any base URL is accepted; the provider appends
  `/chat/completions`. `ollama` is the keyless OpenAI-wire provider: it sends a placeholder bearer and never reads
  `OPENAI_API_KEY`. The context window is a profile field (`context_window_k`, default 200), not an environment
  variable.
- **Scope.** Rules live in PostgreSQL and are set over the API: global block rules, and per-task `intercept_rules`
  (`allow` or `block`; kinds `exact_domain`, `exact_ip`, `exact_url`, `cidr` and substring variants; no port). The
  per-task target gate refuses a blocked target, and asks a human to pin (host and port) any other target a tool
  call names, refusing after 300 s. The gate is off unless the task sets `target_gate`, it ignores allow rules, and
  it sees only targets a command spells out: in upstream's words it "does not prevent an undeclared connection". A
  shell command with a bare host name, or a script, passes it.
- **Gates and budgets.** Tool rules `allow`, `deny`, `ask` (60 s, then deny) cover Bash, the shell tools, WebFetch
  and file writes; a built-in deny list covers `rm -rf`, `mkfs`, `dd`, SQL `DROP`, HTTP `DELETE` and similar, and a
  user can delete it. Budgets are `ARTEX_TASK_BUDGET_TOKENS`, `ARTEX_TASK_BUDGET_TURNS` and the two `INTENT`
  ones, all unlimited when unset; a task also has `timeout_seconds`, an agent `run_seconds` (1200). A task pauses
  with `POST /api/tasks/{id}/control`. There is no cost cap, no time window and no plan-only mode, though a task
  budget under 50000 tokens starts no worker. `ARTEX_NOISE_PROFILE=quiet` paces platform HTTP to 2 requests per
  second per host and does not pace Bash traffic.
- **Findings.** Table `findings` (name, severity, summary, evidence, status, verification status, assets), with
  request and response snapshots bound to each finding and blobs under the data directory.
  `GET /api/exploration/findings/export?scope=all&format=json` returns them as a JSON array with snapshot headers
  blanked. There is no CLI export.
- **Outbound.** The update check, web search, notification channels and S3 archive are off by default. Asset
  enrichment resolves names through the DNS library's public resolvers and has no switch.
- **Build.** `go build -tags embedui ./cmd/artex` with `CGO_ENABLED=0`, Go 1.26.10 or newer; the UI is a Next.js
  export built with npm from a lockfile and embedded. The backend built on asus with nixpkgs Go 1.27.4 and a stub
  UI. The Dockerfile fetches release binaries, a sqlmap clone, pip packages and a Chromium at build time.

So ARTEX alone cannot hold "owned assets only": its gate is opt-in, prompts where we want a refusal, and does not
see what a shell command connects to.

## Decision

### Packaging and host

- **A Nix build of the fork, pinned by rev.** `buildNpmPackage` for the UI export, `buildGoModule` for the binary,
  upstream's gate tests in the check phase. The pin is the whole supply chain, and the tool set is the unit's
  `PATH`: curl, nmap, httpx and nuclei, and nothing else. sqlmap, dalfox, ffuf, bbot, subfinder and the browser
  stay out, since each is either an exploitation tool or asks third parties about our names. The shipped compose
  file is acceptable and rejected here: see Alternatives.
- **It runs on asus**, beside Paddock. It reaches the model on the node address with no new firewall rule, no
  other host learns to call Paddock, and asus's power window bounds every run. Nothing runs on lenovo.
- **One unit, `artex.service`, not started at boot.** The server keeps upstream's shape: root inside a unit with
  only `CAP_SETUID` and `CAP_SETGID` and the usual `Protect*` settings, agent processes dropped to a separate
  executor user by `-exec-uid`. State is a `StateDirectory` (data, keys, evidence blobs, the traffic index).
- **PostgreSQL on asus** through the existing module (modules/homelab/postgresql.nix), over the Unix socket with
  peer authentication, so there is no database password and the executor user cannot log in as the server.
- **Reachability: loopback only.** `-addr 127.0.0.1:8787` and `-proxy 127.0.0.1:8788`, no `sam.fleet.listeners`
  entry and no edge site. The UI has no TLS, answers CORS `*` and accepts its token in a query string, so the
  operator reaches it through an SSH forward from an owned host and the reporting job reads it on asus. This
  is stricter than LAN-only; a listener for one named caller is the fallback if the forward gets in the way.

### LLM wiring

```ini
ARTEX_LLM_PROVIDER=ollama
ARTEX_LLM_BASE_URL=http://192.168.10.113:11540/v1
ARTEX_LLM_MODEL=Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002
ARTEX_LLM_PRIVATE_ENDPOINTS=192.168.10.113:11540
```

The module derives the URL from `sam.fleet.listeners.paddock-asus.url` and the model id from
`homelab.paddock`'s served stem, so an A/B arm change cannot leave ARTEX asking for a model that is gone.
`ANTHROPIC_API_KEY` and `OPENAI_API_KEY` are never set. Paddock has no key today, and `ollama` sends none of ours.
When #2022 gives Paddock a key, the provider becomes `openai` and `OPENAI_API_KEY` comes from a sops-nix secret
through `EnvironmentFile`; the key is never in the repo or the store. The same holds for `ARTEX_SECRET_KEY` and
the UI password, which the owner sets once through the one-time setup token. The enrollment step saves one LLM
profile with `context_window_k = 128` and `workers = 1`, because Paddock has one slot and 131072 tokens. An ARTEX
run competes with the Pi agents for that slot, so a run is announced and the gateway may report Paddock busy.

### Scope and safety

- **The allowlist is data in this repo** (shape: `docs/artex/scope.example.json`). An entry names a
  `sam.fleet.sites` site or a `sam.fleet.listeners` listener, never a free host name or address; the module
  resolves it to an address and port from `sam.fleet`. A third-party name has nothing to refer to.
- **The hard boundary is an nft table on asus**, rendered from the same data: traffic from `artex.service`'s
  cgroup is dropped unless it goes to an enrolled address and port, to Paddock's listener, or to our nameserver
  on port 53. The unit requires the table's unit, so it does not start unfiltered (the shape of ADR 0067). This
  covers every tool, script and library, and it drops the enrichment's public DNS and any cloud model call.
  Names behind acer's Caddy share one address, so between those the table cannot tell: the next layer does.
- **ARTEX's own gate is the early refusal.** Every task is created by the enrollment step with `target_gate`
  on and an `allow` rule per enrolled name and address. With allow rules present ARTEX refuses to record any
  other asset, and any other target a tool call names needs a human pin, which is not given.
- **Non-destructive profile.** The built-in deny rules stay; Bash and the shell tools stay on `ask` with deny
  on timeout; the LLM judge, web search, update check, notification channels and S3 archive stay off;
  `ARTEX_NOISE_PROFILE=quiet`; the untrusted-output boundary stays on. Task text states read and identify only: no
  denial of service, no writes, no credential guessing, no movement past the evidence of a finding.
- **Budgets.** `ARTEX_TASK_BUDGET_TOKENS=400000`, `ARTEX_TASK_BUDGET_TURNS=80`,
  `ARTEX_INTENT_BUDGET_TOKENS=120000`, `ARTEX_INTENT_BUDGET_TURNS=25`, task `timeout_seconds = 3600`, one worker,
  one task at a time. The model is local, so the cost cap is tokens and wall time. The plan-only pass sets the
  task budget to 40000 tokens.
- **Window.** The unit is started by hand for a run and carries `RuntimeMaxSec=2h`; it conflicts with asus's
  scheduled shutdown the way Paddock does. Outside a run nothing listens and nothing can send.
- **Kill switch.** First `POST /api/tasks/{id}/control` with `pause`, which cancels the work in flight and keeps
  the task (rule 4). The hard switch is `systemctl stop artex.service`: findings and evidence are already in
  PostgreSQL and the state directory. Rollback of the deployment is the previous generation.

### Reporting

The workflow is `docs/artex/reporting-workflow.md`. In short: a typed Python job on asus reads the JSON export,
writes a digest and one issue draft per actionable finding; the coordinator files each in the owning repo with
evidence, severity, service, host and a proposed fix, and it runs the normal review and proof path, closed only
when a check shows the issue gone. A false or out-of-scope finding is closed with the reason.

### Enforced by

| Rule | Check |
|---|---|
| Scope holds only our own names | An evaluation assertion: every entry resolves to a `sam.fleet.sites` or `sam.fleet.listeners` name; a flake check feeds it a foreign name and requires the failure. |
| Out-of-scope traffic is refused | A NixOS VM test: from the unit's cgroup, an enrolled address and port connects, an unenrolled one and a public resolver do not, and the unit fails to start without the table. Upstream's `TestTargetGateThroughHook` and `TestBlockRuleWinsOverAllowAndAsk` run in the package's check phase. |
| The service is not reachable beyond the host | The same VM test reads the listening sockets: 8787 and 8788 on loopback only. `sam.fleet` already fails any firewall rule that is not a listener. |
| Local only | The egress table admits one model endpoint; an evaluation assertion refuses the unit when a cloud key variable or a non-fleet LLM URL is set. |
| Budgets and the window exist | An evaluation assertion: the four budget variables and `RuntimeMaxSec` are non-zero when the unit is enabled. |
| No secret in the repo | The existing secrets-verify hook; the module takes paths under the sops-nix secrets directory only. |

## Alternatives

- **The shipped compose file.** One command and upstream's supported isolation model. Rejected as the default: it
  needs a container runtime asus does not otherwise run, its image is built from unpinned network fetches, it
  carries the exploitation tools we want absent, and its bridge network would need the same egress rules written a
  second time. It remains the fallback if the Nix build of the UI proves unworkable.
- **Patch the fork so the gate refuses instead of asks, and is on for every task.** Worth doing later as a small
  fork change, but not the boundary: the gate still cannot see a connection a script makes.
- **Run it on acer through the llm-gateway.** Rejected: the gateway can route to cloud tiers, which breaks local
  only, and acer hosts most of the targets.
- **systemd `IPAddressAllow=` on the unit.** Rejected for the reason in ADR 0098: it cannot express a port.
- **A LAN listener for the UI.** Rejected for now: no TLS and a token in the query string.

## Residual risk

- An autonomous tool pointed at live services can still cause load or surprise inside scope. The pacing does not
  cover shell tools, a scan can trip an alert or a login rate limit, and "read only" is a prompt, a deny list and
  an approval, not a proof.
- The model may invent a finding, or miss a real one. A finding is a claim until the captured request and response
  reproduce it; a clean run is not evidence of safety.
- Target content is untrusted input to the model. The boundary markers reduce prompt injection and do not end it;
  the egress table is what limits where a misled agent can send.
- The executor user can reach the loopback API and the recording proxy. Evidence can hold our own cookies and
  tokens: the export blanks snapshot headers, and bodies are not blanked, so a draft is read before it is filed and
  filed only in a private repo.
- AGPL-3.0: we run the fork for ourselves, and anything we change is committed to the fork and pinned by rev, so
  the running source is always the published one. Upstream contributions stay owner-only.
- Paddock has no key until #2022; any process on asus can already call it.

## Slices

Smallest first; each merges alone.

1. **Package the fork.** Check: the package builds on acer with the two named gate tests passing.
2. **Scope as data, with its assertion.** Check: the flake check that a foreign name fails evaluation.
3. **The service module, disabled.** Unit, database, loopback bind, egress table, Paddock wiring, sops paths.
   Check: the VM test in the table above.
4. **Enable on asus, model handshake only.** Check: live, `/api/ready` answers on loopback and ARTEX's LLM test
   gets a reply from Paddock; no task exists.
5. **Enrollment step.** Renders scope and profile into the task payload. Check: its unit test against the example
   scope; a payload without `target_gate` or budgets is refused.
6. **Dry run on a disposable target.** A throwaway static site on asus is the only scope entry: a plan-only pass,
   then a read-only pass. Check: one exported finding or a clean report with its evidence, and zero admitted
   packets to any other address in the table's counters.
7. **Reporting job.** Check: its unit test turns a fixture export into the digest and drafts, twice, with no
   duplicate.
8. **LIVE RUN against the enrolled scope: owner-gated.** The owner authorizes the scope file, the window and the
   start. Check: the digest, tickets filed, and each fixed ticket closed by its own check.
