# Pi coding agent

Module: `modules/programs/cli/pi/` (Home Manager, opt-in per host via `sam.profile.pi`). Enabled on
`lenovo` and `acer-swift`. The default model is `homelab/auto`, the llm-gateway on acer.
`router/free` is an explicit fallback.

## Distribution decision (2026-10-14)

**Use `earendil-works/pi`, as packaged by nixpkgs `pi-coding-agent` (currently 1.1.0).**

- `badlogic/pi-mono` is not a separate implementation: the GitHub API resolves it
  to `earendil-works/pi` (a transfer/rename, `parent: null`, not a fork).
- The old npm name `@mariozechner/pi-coding-agent` is frozen at 0.73.1. Current
  releases ship as `@earendil-works/pi-coding-agent` (1.2.0 latest on npm).
- nixpkgs `pi-coding-agent` builds from
  `github.com/earendil-works/pi/archive/refs/tags/v1.1.0.tar.gz`, pinned by our
  `flake.lock` nixpkgs. No overlay and no mutable `npm i -g` are needed.
- Extensions, types and docs must all come from this distribution:
  `import type { ExtensionAPI } from "@earendil-works/pi-coding-agent"`. The
  bundled docs are at `$(dirname $(readlink -f $(which pi)))/../lib/node_modules/pi-monorepo/docs/`.

Verified on the pinned 1.1.0 build:

| Capability | Status |
|---|---|
| `pi.registerVirtualModel()` / `route(request, ctx)` with `reason`, `previous`, `failed`, `state` (pi's own `docs/virtual-models.md`) | present: this is the API for the devenv-platform#5 `router/free` extension |
| `pi.registerProvider()`, `ctx.modelRegistry` | present |
| Groq (`groq`, `GROQ_API_KEY`) | built in, authenticated, tool calls hit free-tier TPM limits (below) |
| Cloudflare Workers AI (`cloudflare-workers-ai`, `CLOUDFLARE_API_KEY` + `CLOUDFLARE_ACCOUNT_ID`) | built in, end-to-end tool use verified |
| Gemini (`google`, `GEMINI_API_KEY`) | keyed (no-billing project); `gemini-3.5-flash-lite` passes multi-turn tool use, `3.8-flash` returned 503 "high demand" |
| Cerebras (`cerebras`, `CEREBRAS_API_KEY`; catalog: `gpt-oss-120b`, `qwen-3.8-27b`) | keyed (prepaid trial credits); both models pass multi-turn Rust tasks |

## What the module does

- Installs `pkgs.pi-coding-agent`. The binary is also installed on every
  `devTools` host by `modules/home/pi-harness`; this module adds the config only
  where it is imported.
- Sets `PI_SKIP_VERSION_CHECK=1` (Nix owns upgrades) and `PI_TELEMETRY=0`.
- Seeds missing top-level keys into the writable `~/.pi/agent/settings.json`
  (a longer `retry` backoff). Top-level keys you already have win as whole
  objects, not deep-merged. Three keys are re-pinned on every activation:
  `defaultProvider`/`defaultModel` = `homelab`/`auto`, and `enabledModels` =
  `homelab/{auto,best,local}` plus `router/free`. A `/model` choice lasts until
  the next switch. `auth.json` and `sessions/` are never touched.
- Merges two providers into `~/.pi/agent/models.json` on every activation (jq;
  replaces only those keys, so hand-written providers such as `ollama` for
  pi-harness stay): `msi-ollama` and `homelab`. A models.json that is not a
  JSON object is left alone.
  - `msi-ollama` points at msi's Ollama, the router/free local tier (set in
    `msiOllamaProvider`, `modules/programs/cli/pi/default.nix`).
  - `homelab` (the default: `homelab/auto`, also `best`, `local`) is the
    llm-gateway, a host service on acer at `<acer>:8081` (`modules/homelab/llm-gateway.nix`, set in
    `homelabProvider`). It holds the provider
    keys and fails over across free tiers itself. Pi authenticates with the
    project key `llm_gateway_pi_key` (`secrets/claude/llm-gateway.yaml`, every
    pi host, declared in `modules/core/sops.nix`; a pool runner offering `pi` without
    `sam.profile.pi` declares `sam.workers.piGatewayKey` instead, root 0400 for its egress proxy, in
    `modules/homelab/exec-pool-runner.nix`, the Pi key unless the host names another), read per request via
    `apiKey: "!cat /run/secrets/llm_gateway_pi_key"`.

## Credentials

Pi on the hosts holds **no provider key**. Since 2026-10-16
(sammasak/llm-gateway#8) llm-gateway on acer (`modules/homelab/llm-gateway.nix`)
is the only path to cloud models. It holds the Gemini, Workers AI, Groq and Cerebras keys
(`secrets/homelab/llm-gateway.yaml`) and the free-quota ledger that Pi shares with Open
WebUI and factum. Pi authenticates with its project key `llm_gateway_pi_key`
(above). Adding or rotating a provider key is a gateway change: edit that
SOPS file and the catalog in `modules/homelab/llm-gateway.toml`.

The pool's Pi slots on asus (the Pi lane, #1209) sign with another project,
`pi-lane`: `sam.workers.piGatewayKey = "llm_gateway_pi_lane_key"` and
`sam.workers.piGatewayKeyFile`, its own sops file, in
`hosts/asus-b460m/configuration.nix`. asus's runner
(`modules/homelab/exec-pool-runner.nix`) declares that key from that file and
never the Pi key; a host with another key than the Pi key read from a file named
`llm-gateway.yaml` (the Pi key's in `secrets/claude/`, the gateway's in
`secrets/homelab/`) fails evaluation, since a recipient of a file decrypts every key in it.
`modules/homelab/llm-gateway-pi-lane.toml` is the project: `priority = "batch"`,
`tiers = [3]`, `models = ["local"]`, so the gateway, not the prompt, keeps the
lane on tier-3 models of Ollama-kind providers (`local`). `batch` only holds a
project out of a daily quota's interactive reserve, and tier-3 models have no
daily quota: it does not queue the lane behind interactive callers on a
provider's slot. `llm-gateway.nix` asserts the three values
(`modules/homelab/llm-gateway-pi-lane.nix`, seeded by the `llm-gateway-pi-lane`
check) and appends the project to the gateway's config only with
`homelab.llmGateway.piLane.enable` (default off): a project without a key
stops the gateway. The owner step (#1211), in one commit: a `pi-lane` entry in
the project-keys secret (`secrets/homelab/llm-gateway.yaml`), the same key as
`llm_gateway_pi_lane_key` in a new `secrets/claude/llm-gateway-pi-lane.yaml`
encrypted to the personal key and asus alone, its `.sops.yaml` rule before the
`claude/` catch-all and its CLAUDE.md table row, its lines (the reason and both
entries) dropped from `scripts/path-pointers.allow`, an `AWAITING` entry for the
file and asus in `scripts/test-ssh-known-hosts.py` unless asus's pool is turned
on in the same commit (until then asus declares nothing from it), and `homelab.llmGateway.piLane.enable = true` on
acer. One commit, because the switch without the key and the key without the
switch both stop acer's gateway. acer is deployed before asus; then a
`homelab/auto` request with the lane key must be refused and a `homelab/local`
one answered by a tier-3 provider. Until the file exists asus's build with its
pool on fails.

`secrets/claude/llm-cloud.yaml` now holds only factum's keys: its direct
benchmark arms and `llm_gateway_factum_key`. It is encrypted to the personal key
alone, so no host decrypts it at activation. The Pi-only entries
(`groq_pi_agent_api_key`, `cloudflare_pi_agent_workers_ai_token`,
`gemini_api_key`, `cerebras_api_key`) are gone. The Gemini and Workers AI ones
were the gateway's keys. Revoke the Groq and Cerebras ones in their consoles
once nothing uses them.

Escape hatch for a one-off direct call: `/login <provider>` stores a key in
`~/.pi/agent/auth.json` (0600, outside Nix), and `/logout <provider>` removes it.
Do not add provider keys back to shell init.

Before the recipient narrowing, revisions of `llm-cloud.yaml` were also encrypted to
acer/black-pi (and later lenovo), so treat factum's remaining keys as exposed and
rotate them at the provider.

To take over the old hand-made port-forward on lenovo before the first switch:
`systemctl --user disable --now ollama-portforward && rm ~/.config/systemd/user/ollama-portforward.service`.

## router/free

Hosts with `sam.profile.pi = true` get the `router/free` virtual model from
devenv-platform `agents/pi/router-free` (input `devenv-platform`, locked in
`flake.lock`). It is linked read-only into `~/.pi/agent/extensions/router-free`.
It only routes to catalog entries marked free, verified and credentialed, and
fails closed otherwise. Behaviour, limits and tests are documented in its
README.

The catalog is in tiers. Each user turn takes the first ready model of the best
tier, so turns drop a tier while a model cools down or is spent, and climb back
when it recovers. Tool continuations stay on the model that answered. Cooldowns
and daily blocks are kept in `~/.local/state/pi-router-free/ledger.json`, which
every Pi process shares. Each routing decision is logged with its reason in
`routes.log` next to it.

| Tier | Models (2026-10-15) | Free limits observed |
|---|---|---|
| 1 best-free | `google/gemini-3.8-flash`, `gemini-3.7-flash`, `gemini-3.6-flash`, `gemini-3.5-flash`, in that order | 5 RPM and 20 RPD per model; 3.8 and 3.7 often take minutes per turn ("high demand"). Slow models sit out 10-60 min |
| 2 free-floor | `cloudflare-workers-ai/@cf/qwen/qwen3.8-27b`, `google/gemini-3.5-flash-lite` | 10k neurons/day; Flash-Lite RPM 15 |
| 3 local | none enabled. Provider `msi-ollama` (msi's Ollama, below) is wired in, but no msi model passed verification | no quota; msi is off outside its power window |

The local provider is `msi-ollama` in `~/.pi/agent/models.json`, merged in by
this module (sam.fleet.listeners.ollama-msi, by name `http://ollama-msi.fleet.sammasak.dev:11434/v1`, msi's host Ollama, whose
firewall admits the lenovo and acer hosts, the gateway's included). The router probes it before each dispatch, so a powered-off msi
fails over within seconds and is used again once it answers.

```bash
pi --model router/free        # or pick it in /model
/free-status                  # tiers, per-model state, recent routing decisions
just bump devenv-platform     # take a newer router; then just switch
```

On the hosts `router/free` has no credentials and its local tier is disabled,
so it answers "no usable free model (no credentials for: ...)" and points at
`homelab/auto`. It stays installed as an explicit fallback for a session that
brings its own key (`/login`).

To turn it off for one host, set `pi = false` in its `sam.profile` (`hosts/<name>/configuration.nix`). That
removes the module and the extension link. `~/.pi/agent` state
stays.

## Use

```bash
pi                                   # any repo; no devenv/factum needed
/model                               # pick provider/model; Ctrl+P cycles enabledModels
pi --list-models                     # only providers with credentials are listed
pi --model homelab/best -p "..." </dev/null         # one-shot
```

`-p` waits for stdin when it is a non-TTY pipe (scripts, agents), so close it
with `</dev/null`.

`/model` persists the choice as `defaultProvider`/`defaultModel` in
`settings.json` until the next activation re-pins `homelab/auto`.

## Upgrade and rollback

- Upgrade: `just bump nixpkgs && just diff && just switch`. To jump ahead of
  nixpkgs, override `pi-coding-agent`'s `src`/`version` in `pkgs/` (one tag
  bump). That overlay also changes every devTools host, because
  `modules/home/pi-harness` installs the same package. Re-run the verification
  below, since provider catalogs change between releases.
- Rollback: `sudo nixos-rebuild switch --rollback --no-reexec` (without `--no-reexec` it fails on these flake-only
  hosts: README.md), or pick the previous boot-menu entry (systemd-boot on lenovo and acer-swift, the hosts with
  `sam.profile.pi`).
  Pi state in `~/.pi/agent` is version-tolerant and untouched.
- Remove: set `pi = false` in the host's `sam.profile`.
  Seeded keys stay in `~/.pi/agent/settings.json` until you delete them.

## Verification (2026-10-14, Pi 1.1.0)

Bounded task in a throwaway git repo (`calc.py` with `a - b` bug, "fix with
edit, run with bash"), `-p --no-session`:

| Model | Result |
|---|---|
| `cloudflare-workers-ai/@cf/qwen/qwen3.8-27b` | pass: read→edit→bash, printed `5`, ~40s |
| `cloudflare-workers-ai/@cf/openai/gpt-oss-120b` | 400 on the turn after a tool call (Workers AI rejects assistant `content: null`; the llm-gateway rewrites it to `""` and routes this model since 2026-10-17) |
| `cloudflare-workers-ai/@cf/moonshotai/kimi-k2.7-code`, `@cf/zai-org/glm-5.3-flash` | 403 "not available on the Workers Free plan" (fails closed, no charge) |
| `groq/openai/gpt-oss-120b` | 400 on the first turn: "Tool call validation failed: parameters for tool bash did not match schema" (devenv-platform repo `docs/pi-bench.md`) |
| `groq/openai/gpt-oss-20b` | first turn works, then 429: free tier is 8k tokens/min and one Pi turn is ~3-6k |
| `groq/qwen/qwen3.8-27b` | 400 chat-template error on tool-result role |
| `groq/llama-3.3-70b-versatile` | 404: in Pi's catalog, no longer served by Groq |
| `google/gemini-2.5-flash`, `gemini-3-flash-preview`, `gemini-3.1-flash-lite` | 402 "prepayment credits are depleted": the key in `~/.env` belongs to a billing-enabled AI Studio project |

Inputs for the devenv-platform#5 catalog: Pi's built-in catalog drifts from what
providers serve, free plans gate some models per account, and Groq's free TPM
cannot sustain a multi-turn agent loop.

## Free-router eligibility (2026-10-14, tiers 2026-10-15)

Only models listed **eligible** may be offered to a free-only router. Primary
sources: [Cloudflare pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/),
[Groq rate limits](https://console.groq.com/docs/rate-limits),
[Cerebras rate limits](https://inference-docs.cerebras.ai/support/rate-limits).

| Provider / model | Tier and cost class | Limits | Cap behaviour | Verdict |
|---|---|---|---|---|
| `cloudflare-workers-ai/@cf/qwen/qwen3.8-27b` | Workers Free, no card | 10,000 neurons/day, resets 00:00 UTC | hard stop with an error, no overage on Free | **eligible** (multi-turn tool use verified) |
| `groq/openai/gpt-oss-120b`, `gpt-oss-20b` | free org, no card | 30 RPM, 1K RPD, 8K TPM, 200K TPD (observed `x-ratelimit-limit-tokens: 8000`); per **organization**, so a second key in the same org adds no quota | 429 | **routed by the llm-gateway** since 2026-10-17: read+edit+bash passed through it for both (about 2 min each, paced by the 8K TPM) (llm-gateway#13) |
| `groq/qwen/qwen3.8-27b` | free org | same | 429 | excluded 2026-10-14 (400 on tool-result turn); passed through the llm-gateway 2026-10-17 and is routed there (llm-gateway#13) |
| other CF models listed above | Workers Free | | | **excluded**: 400 or 403 (paid-gated); gpt-oss-120b is routed by the llm-gateway since 2026-10-17 (null-content rewrite) |
| `google/gemini-3.5-flash-lite` (new no-billing project) | free tier, no billing account | free-tier RPM/RPD per project | 429; cannot bill | **eligible**, tier 2 (owner approved free-tier use 2026-10-14; free-tier prompts may be used by Google) |
| `google/gemini-3.8-flash`, `3.7-flash`, `3.6-flash`, `3.5-flash` (same project) | free tier, no billing account | 5 RPM, 20 RPD per model (429 `quotaValue`); the day ends at midnight UTC (429 `retryDelay`) | 429 with "billing" wording, which Pi does not retry; router/free rewords it and fails over | **eligible**, tier 1. Verified 2026-10-15 with read+edit+bash: 3.8 in 37s (its first run timed out at 15 min), 3.7 in 775s (minutes per turn; a second run timed out after a correct edit+bash), 3.6 in 67s, 3.5 in 15s |
| `google/gemini-3.1-pro-preview`, `gemini-pro-latest` | free tier | none: 429 quota on the first request | 429 | **excluded**: no free-tier allocation |
| `msi-ollama/*` (msi's Ollama, CPU-only i7-3770K) | local, no cost | none; 7 tok/s prefill, 4 tok/s output (7B), so the first Pi turn takes 5-7 min, over Pi's default 300s idle timeout | connection refused or timeout when msi is off | **excluded** for now (2026-10-15, idle timeout raised for the test): `qwen2.5-coder:7b` and `llama3.2:3b` return tool calls as plain text; `llama3.1:8b` calls tools but failed the task twice (wrong edits, wrong answer) |
| `google/*` with the old `~/.env` key | prepaid billing project | | 402; would bill if topped up | **excluded**; delete that key |
| `cerebras/qwen-3.8-27b`, `gpt-oss-120b` | prepaid trial credits ($5, 30 days); auto-recharge off by default | 5 RPM, 1M TPD on the trial per docs; the key showed 450 RPM, 150K TPM on 2026-10-17 | requests fail when credits run out; the card is only charged when credits are bought or auto-recharge is enabled | verified (logic 3/3 each); **not routed**: a card is on file and auto-recharge was never observed off, so the llm-gateway keeps it `trial-credit` (2026-10-17, llm-gateway#13) |

## Pool lane on asus

Planned in [#1209](https://github.com/sammasak/nixos-config/issues/1209): Pi agents on asus-b460m implement scoped
issues, so that implementation a local model can do costs no hosted tokens. Planning, research, scoping and heavy or
risky implementation stay with Claude Code and Codex.

**Label.** An issue is `agent:pi-ready` (with `size:xs|s` and `risk:low`) once a hosted agent has written its
pi-ticket contract and run `pi-ticket prepare`, so the red check is committed before Pi starts: one bounded change,
its files named, no secrets, no guards, no host access.

**Submit.** `pi-ticket run OWNER/REPO#N --on pool` (sammasak/devenv-platform#178) submits the prepared branch as

```bash
exec-pool submit --agent pi --requires host-asus-b460m --check <Verification> --rounds <Budget> ...
```

`--requires host-asus-b460m`, `--check` and `--rounds` (pi-offload's loop on `homelab/local`,
[#1213](https://github.com/sammasak/nixos-config/issues/1213)) are merged. The slot pushes `pool/<task>` through acer's GitHub
sidecar; acer, which has a `gh` login, opens the draft PR, and an independent hosted reviewer grades its head.

**Routing and escalation.** An `agent:pi-ready` issue goes to Pi first. A 429, two failed check runs or `invalid`
labels it `agent:pi-blocked` with gate `local` and an evidence comment; the coordinator then routes it to Claude or
Codex. Nothing re-runs on another model by itself.

**Hours.** asus runs Mon-Fri 08:30-21:00 CET and is never woken. Outside its window a task waits in acer's queue
(submit refuses a capability no slot offered in the last 4 days).

**Sharing the GPU with Paddock.** The lane's model calls reach Paddock through acer's gateway; the slots get no GPU.
Lane slots follow Paddock's batch (`homelab.paddock.maxBatch`, [#1193](https://github.com/sammasak/nixos-config/issues/1193);
one slot until then), and the `pi-lane` gateway project runs at `batch` priority, tier 3, model `local` only
([#1211](https://github.com/sammasak/nixos-config/issues/1211)). `batch` does not queue the lane behind interactive
callers on Paddock's one sequence (see Credentials); until the gateway does, the lane and interactive callers share
Paddock first come, first served. The gaming boot stops the runner and Paddock.

**State.** Not live. asus's runner ([#1221](https://github.com/sammasak/nixos-config/pull/1221)) and a pi task's
`--check`/`--rounds` (#1246, #1213) are merged; the runner is staged off until the owner makes asus a recipient of `secrets/homelab/exec-pool-runner.yaml` and of the `pi-lane` key file (never of `secrets/claude/llm-gateway.yaml`, which holds the Pi key).
The `pi-lane` project and its key (#1211) wait on the owner's key commit; #1193 and devenv-platform#178 are open.
