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
  where it is imported. That module also links `~/.pi/agent/extensions/pi-harness.ts` to
  `${pkgs.piHarness}/pi-harness.bundle.mjs`, the pi-harness extension, which reads `PICODE_EP` and
  `PICODE_KEY_FILE` for its endpoint and key.
- Sets `PI_SKIP_VERSION_CHECK=1` (Nix owns upgrades) and `PI_TELEMETRY=0`.
- Seeds missing top-level keys into the writable `~/.pi/agent/settings.json`
  (a longer `retry` backoff). Top-level keys you already have win as whole
  objects, not deep-merged. Three keys are re-pinned on every activation:
  `defaultProvider`/`defaultModel` = `homelab`/`auto`, and `enabledModels` =
  `homelab/{auto,best,local}` plus `router/free`. A `/model` choice lasts until
  the next switch. `auth.json` and `sessions/` are never touched.
- Merges one provider into `~/.pi/agent/models.json` on every activation (jq;
  replaces only that key, so hand-written providers stay): `homelab`. A
  models.json that is not a JSON object is left alone.
  - `homelab` (the default: `homelab/auto`, also `best`, `local`) is the
    llm-gateway, a host service on acer at `<acer>:8081` (`modules/homelab/llm-gateway.nix`, set in
    `homelabProvider`). It holds the provider
    keys and fails over across free tiers itself. Pi authenticates with the
    project key `llm_gateway_pi_key` (`secrets/claude/llm-gateway.yaml`, every
    pi host, declared in `modules/core/sops.nix`), read per request via
    `apiKey: "!cat /run/secrets/llm_gateway_pi_key"`.

## Credentials

Pi on the hosts holds **no provider key**. Since 2026-10-16
(sammasak/llm-gateway#8) llm-gateway on acer (`modules/homelab/llm-gateway.nix`)
is the only path to cloud models. It holds the Gemini, Workers AI, Groq and Cerebras keys
(`secrets/homelab/llm-gateway.yaml`) and the free-quota ledger that Pi shares with
factum. Pi authenticates with its project key `llm_gateway_pi_key`
(above). Adding or rotating a provider key is a gateway change: edit that
SOPS file and the catalog in `modules/homelab/llm-gateway.toml`.

The gateway's `pi-lane` project (the Pi lane, #1209; acer's `agent<n>` slots sign with it through their `lane`
egress, `modules/workers/agents.nix`) is
`modules/homelab/llm-gateway-pi-lane.nix`'s `settings`: `priority = "batch"`,
`tiers = [1, 2, 3]`, `models = ["local", "auto"]`: local first, the free cloud tiers when Paddock is off.
`agent-run` asks acer's gateway `/status` whether an `asus-paddock/` model is ready and writes `MODEL=local`, else
`MODEL=auto`, into the slot's `spec.env`; the guest asks for `homelab/$MODEL`. `local` admits only self-hosted
models and `auto` only the catalog's free (non-billing) ones, and no physical cloud model may be named. `batch` holds
the lane out of a daily quota's interactive reserve (30 %), so on the cloud tiers it yields to interactive callers. `llm-gateway.nix` asserts the three values
(`modules/homelab/llm-gateway-pi-lane.nix`, seeded by the `llm-gateway-pi-lane`
check) and appends the project to the gateway's config only with
`homelab.llmGateway.piLane.enable` (default off): a project without a key
stops the gateway. The key (#1211) is a `pi-lane` entry in the project-keys secret
(`secrets/homelab/llm-gateway.yaml`).

The `assistant` project (#2172, for the Open WebUI assistant of #2150) follows the same pattern in
`modules/homelab/llm-gateway-assistant.nix`: `priority = "interactive"`, `rpm = 30`, `tiers = [3]`,
`models` = `local` plus each enabled self-hosted tier-3 model by name (#2277: `GET /v1/models` lists them, so Open
WebUI's picker shows the Paddock model's name), so it reaches the self-hosted Paddock model only and the gateway refuses
`auto`, `best` and any cloud model for it. `llm-gateway.nix` asserts the four values (seeded by the `llm-gateway-assistant` check) and adds
the project only with `homelab.llmGateway.assistant.enable` (default off, and it requires
`homelab.llmGateway.asus.enable`); its key is the `assistant` entry in the same secret, and acer enables it.

Open WebUI's side (`modules/homelab/assistant.nix`, #2278) keeps a first chat small. Built-in tools are off for every
model (`DEFAULT_MODEL_METADATA`, capability `builtin_tools`): on 0.14.3 they put 27 tool schemas into each
browser chat, and the owner's first one-line question carried 10967 input tokens. Follow-up and tag generation are
off (one extra model call each per answer); title generation stays (one call of about 300 tokens per new chat). The
features turned back on since (Features, below) add no tool schema while built-in tools stay off. With built-in tools off, a file attached to a browser chat
reaches the model only through the capability `file_context`, which is on (without it 0.14.3 drops the file
silently). Embeddings and retrieval are on (`modules/homelab/assistant-knowledge.nix`, #2325): the embedding model is a
store path served on loopback, so nothing downloads. An upload's text is extracted on acer (plain text, PDF through
pypdf) and embedded; a file of up to 50000 characters still goes into the prompt whole (the package's
`FULL_TEXT_THRESHOLD`), a larger one or a Knowledge collection by its best chunks (`RETRIEVAL_FULL_CONTEXT=False`).
Retrieval query generation is off: the user's message is the query. Every chat runs native function calling with
built-in tools off (#2365). Upstream 0.14.3 then skips model Knowledge, folder files and the forced web search; a
three-line commit on the fork's `homelab` branch (`open_webui.utils.middleware`), which the `open-webui` flake input
builds (#2368, #2379), runs all three when built-in tools are off. So a Knowledge collection (#2279) attached to a model
is retrieved into the one model call of each message, and one picked in a chat with `#` is retrieved like an attached
file. Only the web search path of that commit has a test (`assistant-search-vm`); model Knowledge and folder files
inside a chat are not read live yet.

Every setting in Open WebUI's admin menu comes from `modules/homelab/assistant.nix` (#2297). With
`ENABLE_PERSISTENT_CONFIG=False` and `ENABLE_OAUTH_PERSISTENT_CONFIG=False`, 0.14.3 reads each key of `config.py`'s
`DEFAULT_CONFIG` from the environment and the package's own defaults, never from the database's `config` table
(its `Config` model's `persistent_enabled_for`, `get` and `upsert`). An admin's save there lands in the process's memory
only: it holds until the next restart of assistant.service, then the environment wins again. A save that changes a key of `homelab.assistant.settings` (`OPEN_WEBUI_MANAGED_CONFIG`) is refused with 403 naming the key, and changes nothing (the sign-in and feature keys below, `assistant-vm`'s sign-in and toggle saves). `assistant-vm` proves
it: a Subagents save through the admin API writes no row and is gone after a restart, and rows written straight into
the table for web search, image generation, subagents, Google Drive and code execution change nothing.

Since 29 Dec some keys are Nix-managed: `homelab.assistant.settings` (`modules/homelab/assistant-settings.nix`, #2453)
is the fork renderer's own option tree (`pkgs.openWebuiSettings`, the fork's settings renderer with its registry
for the package version). A declared key renders its environment variable into assistant.service and joins the key list
in the store file `OPEN_WEBUI_MANAGED_CONFIG` names; with nothing declared it adds no variable. A key declared there
whose variable another module also sets raw is an evaluation error naming both. Declared now, 27 keys: the twelve sign-in keys (#2491, see Authentication), speech's five
`audio.tts.*` (#2458), web search's six `web.search.*` and `models.default_params` (#2464), `tools.sandbox.enable` and
`rag.bypass_embedding_and_retrieval` (#2467), and `tools.sandbox.engine` (#2530). An admin save that changes one of them returns 403 ("Managed by the
deployment configuration and read-only here: <key>. Nothing was changed.") instead of holding in memory until a
restart; a save that leaves them unchanged, and changes to unmanaged fields, still work. Each feature module keeps its
"overrides a pinned Open WebUI setting" guard over its raw pins plus its rendered settings, so a `mkForce` on a
declared key fails acer's evaluation; `assistant-settings-managed` holds the list to the union of the features'
lists. Still raw: process-level variables, keys with two environment names or a secret type, every
`USER_PERMISSIONS_*`, since managing one leaf of `user.permissions` locks the whole object.

| Admin section | State, and what pins it |
|---------------|-------------------------|
| General | On, from the sign-in pins: `ENABLE_SIGNUP=False` and `ENABLE_API_KEYS=False` raw; `ui.default_user_role=pending`, `ui.enable_login_form=false`, `webui.url` and `ui.enable_community_sharing = false` managed through `homelab.assistant.settings` |
| Features | On, managed from the owner's admin export of 28 Dec (`<feature>.enable = true` in `homelab.assistant.settings`): memories, notes, canvas, artifacts, calendar, automations, apps, channels, comments, tasks, Tether and context compaction (`chat.context_compaction.token_cap = 80000`). Memories and notes add prompt tokens when used (#2278 had them off). Tether lets a signed-in user's own device serve models and tools through acer: only the two admins sign in today, and the user role's Tether permission is pinned off (`USER_PERMISSIONS_FEATURES_TETHER=False`), so only admins use it. Three of these features have an endpoint that takes a token in its URL and needs no session, each only after an admin has created that token: a published calendar feed, an automation webhook and a channel webhook; the edge serves the chat on the LAN only |
| System Model | Title generation on (package default); follow-up, tags, retrieval and search query generation off (managed `system_model.*.enable = false`): one extra model call each |
| Users, Groups | Database rows by design: Authentik sign-in creates each user, `OAUTH_ADMIN_ROLES=assistant-owners` with `ENABLE_OAUTH_ROLE_MANAGEMENT` sets the role at every sign-in. The group is the owner and the coordinator's operator login `claude-coordinator`, both from the blueprint (#2150) |
| Teams | Off, the package's `ENABLE_TEAMS` default |
| Functions | Off (`ENABLE_FUNCTIONS=False`, asserted by `modules/homelab/assistant-tools.nix` while Python tools are on): a function is admin-written Python that runs with `exec` inside assistant.service, next to its secrets, no sandbox covers it, and Open WebUI's plugin loader refuses to load one |
| Python tools | On, only in the Monty sandbox (#2335, merged 28 Dec, live reading owed; `modules/homelab/assistant-tools.nix`: `ENABLE_TOOLS=True`, `ENABLE_TOOL_SANDBOX=True`, `TOOL_SANDBOX_ENGINE=monty`): a tool is a database row an admin writes in Workspace, Tools, run by pydantic-monty in its own worker process with no file, environment or socket access and no packages. Only admins create, import, export or share one (`USER_PERMISSIONS_WORKSPACE_TOOLS_*=False`); a pending account gets 401. **Leaves the LAN:** a tool's `http_request` calls, to public HTTP(S) hosts only (`ENABLE_LOCAL_WEB_FETCH=False` refuses loopback, LAN and private addresses; a proxy in the environment is asserted out, since it would skip that check). The sandbox switch and its engine are Nix-managed settings (`homelab.assistant.settings.tools.sandbox.enable` and `.engine`, #2363): an admin import of either, and an admin config save of the switch, is refused with 403, and a stored database row loses to the declared value; `assistant-tools-vm` holds both, and its seed shows an unmanaged engine whose null import returns 200. The Monty worker has no memory limit of its own: assistant.service's 1920M `MemoryMax` is the only bound; `assistant-tools-vm` read a `MemoryPeak` of 1598 MiB after a transcription and a tool call. `assistant-tools-vm` turns red with the sandbox off |
| Authentication | Authentik OIDC only; password, login form, LDAP, API keys and trusted headers off. Managed through `homelab.assistant.settings` (`modules/homelab/assistant.nix`; the `signin` list of `assistantManaged` in `flake-modules/assistant-check.nix`): `ldap.enable`, `ui.enable_login_form` and the `oauth.*` provider, client, scopes, redirect, signup, email merge and role mapping keys; raw: `ENABLE_SIGNUP` and `WEBUI_AUTH`, `OAUTH_ADMIN_ROLES`, `OAUTH_ALLOWED_ROLES` and the session ages (two environment names each), `ENABLE_API_KEYS` (a key-like name) and those with no settings key (`ENABLE_PASSWORD_AUTH`, `ENABLE_OAUTH_PERSISTENT_CONFIG`) |
| Connections | One OpenAI-compatible connection, the llm-gateway on loopback (managed `openai.enable`, `OPENAI_API_BASE_URL`, the key from `gatewayKeyFile`), whose assistant project admits self-hosted models only; Ollama off (managed `ollama.enable = false`) |
| Models | Defaults for every model pinned (`DEFAULT_MODEL_METADATA`), and the default params Nix-managed (`models.default_params`); a per-model override is a database row, see below. Three declared presets (#2449, `modules/homelab/assistant-models.nix`, `homelab.assistant.models`, null by default): `homelab-general` (Assistant), `homelab-svenska` (Assistent (svenska)) and, since #2569, `homelab-ops` (Homelab), whose `meta.toolIds` attach the fleet, Prometheus, notes and GitHub servers (each only while declared), with native function calling; all on base model `local` with a short system prompt (capped at 300 characters by `assistant-models-assertion`), no grants, so admins only. The fork's `OPEN_WEBUI_MANAGED_MODELS` file and a pre-start step (`open_webui.utils.managed_models apply`) write them before the server starts; an admin update, toggle or delete of a declared preset returns 403 and leaves the row unchanged, an undeclared model stays editable (`assistant-models-vm`). Every ID starts with `homelab-` and none sets `adopt` (asserted); a preset dropped from the declaration is deactivated, not deleted. That step also runs the database migrations, so assistant.service has a 15 min start timeout (`TimeoutStartSec`, #2450) instead of the default 90 s |
| Subagents | Off (managed `subagents.enable = false`): each subagent is more calls on the one self-hosted model |
| Analytics | On, the package default: it reads the local chat database, no egress |
| Integrations | Tool servers allowed (`ENABLE_TOOL_SERVERS=True`); each connection is a `homelab.assistant.toolServers` entry its server's module adds, rendered sorted by id into `TOOL_SERVER_CONNECTIONS` (its type allows only loopback, no auth sent, no cookies and no `access_grants`, so admin-only), not preselected for any chat (no `toolIds` in `DEFAULT_MODEL_METADATA`; the admin picks a server per chat in the composer), admitted at its port only for root and the assistant user (`modules/homelab/assistant-port.nix`), and runs as its own unit in an expendable slice with its own MemoryMax and OOMScoreAdjust 500, outside acer's counted budget, so assistant.service keeps its 1920M. Connected: the fleet status server below; GitHub (`modules/homelab/assistant-github.nix`) only once the owner's token file exists, below; Notes (`modules/homelab/assistant-notes-server.nix`, slice 1 of `docs/adr/0105-assistant-notes-and-calendar.md`), below. Python tools: sandboxed, see Python tools. Every chat runs native function calling (`DEFAULT_MODEL_PARAMS`, #2365; declared in `modules/homelab/assistant-search.nix` as `models.default_params` and Nix-managed since #2464): a chat with a server selected is one model call plus one per tool round, the tool specs riding in every call and round, at most 8 rounds per message (`CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS`); the approval mode default never asks. The loop runs in the browser's streamed chat flow; the chat API without it gets the `tool_calls` back. Legacy, before, cost a second model call with a server attached and ran one tool round only, which is why no server is preselected (#2362; readings in Web Search) |
| Machines | Slice 1 of `docs/adr/0108-assistant-machines.md` (#2332, merged 28 Dec): `MACHINE_CONNECTIONS` comes from `homelab.assistant.machines.hosts` (`modules/homelab/assistant-machines.nix`), one admin-only connection per wired host to a loopback forward on acer (from port 8100, opened only by root and the assistant user), carried over SSH with acer's own `assistant-machines` key to an `open-terminal` user whose key has `restrict`, `from=` acer and a fixed command; there Open Terminal (nixpkgs) runs with no network, no sudo and a read-only system (`modules/homelab/open-terminal.nix`). No host is wired yet: acer sets no hosts, so `MACHINE_CONNECTIONS` is still `[]` and the menu is empty. Slice 2 pins the key and wires lenovo-21CB001PMX and black-pi, then a live reading; msi-ms7758 and asus-b460m are never targets (Open WebUI contacts every machine at each start, outside their power window). What would leave the LAN: the command output the model reads, to the model provider through the llm-gateway, as every chat. Kept beside it: the fixed `fleet_status(host, check)` tool (`docs/adr/0107-assistant-fleet-status.md`, `modules/homelab/fleet-status.nix`, `modules/homelab/assistant-fleet.nix`), three fixed checks (`uptime`, `failed`, `generation`) on the three hosts that never sleep, over SSH to a `fleet-status-<check>` user with `restrict`, `from=` acer and that fixed `command=`; no journal, no unit status, no shell |
| Documents | Text extraction in process (`CONTENT_EXTRACTION_ENGINE=""`: plain text, PDF through pypdf), embeddings from llama-cpp.service on loopback (`modules/homelab/assistant-knowledge.nix`, #2325: `BYPASS_EMBEDDING_AND_RETRIEVAL=False`, Nix-managed since #2467 as `rag.bypass_embedding_and_retrieval`, so an admin save turning the bypass on returns 403, `EMBEDDING_ENGINE=openai`, `EMBEDDING_OPENAI_API_BASE_URL` on port 8116, `EMBEDDING_OPENAI_API_KEY` empty) with intfloat/multilingual-e5-small as a Q8_0 GGUF fetched by hash (`EMBEDDING_QUERY_PREFIX="query: "`, `EMBEDDING_CONTENT_PREFIX="passage: "`, as e5 expects), vectors in Chroma (`VECTOR_DB=chroma`); no reranker and no hybrid search (`RERANKING_MODEL=""`, `ENABLE_HYBRID_SEARCH=False`); nothing leaves acer (Knowledge, below); Tika, Docling, Mistral OCR and the other engines off (each needs its own server or a hosted key); Google Drive and OneDrive off (managed `google_drive.enable`, `onedrive.enable`: hosted) |
| Web Search | On, admins only, through a local SearXNG (`modules/homelab/assistant-search.nix`): `ENABLE_WEB_SEARCH=True`, `WEB_SEARCH_ENGINE=searxng`, `SEARXNG_QUERY_URL=http://127.0.0.1:8888/search`, 3 results (`WEB_SEARCH_RESULT_COUNT`), snippets only (`BYPASS_WEB_SEARCH_WEB_LOADER=True`: acer fetches no result page) and no embedding (`BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL=True`: #2325's embeddings are not used for results); the user-role permission off (`USER_PERMISSIONS_FEATURES_WEB_SEARCH=False`, still a raw pin). The six search settings are Nix-managed since #2464: an admin save that changes one returns 403 naming the key (`assistant-search-vm`). In 0.14.3, forced web search runs only under legacy function calling (`open_webui.utils.middleware`, about lines 2806 to 2808). The native path offers search only as a built-in tool, and `builtin_tools=false` turns that off. #2326 therefore set `function_calling=legacy` for every chat; the fork's `homelab` commit (above) also runs the forced search when built-in tools are off, so since #2365 `DEFAULT_MODEL_PARAMS` sets `function_calling=native` and a search is still one model call carrying the results (`assistant-search-vm`; `assistant-search-vm-unpatched-seed`, on upstream's v0.14.3 tag, must fail). Read live on acer on 28 Dec: under legacy at 545d601, a plain message 1 model call and 1.47 s to first content (1.55 s before legacy), the same with the fleet status server attached 2 calls and 7.86 s, past the limit fixed in advance (double, or over 5 s), so #2362 preselects no server (`DEFAULT_MODEL_METADATA` carries no `toolIds`, pinned by `assistant-prompt-assertion`), after which a plain message took 1 call and 1.26 s (963b9ee); under native at a3bde7b, a plain message 1 call and 1.14 s, search on 1 call carrying the results (468 prompt tokens, 15.3 s to first content), and a browser chat with notes selected ran two `list_directory` rounds in one message and named real ADR files, where legacy stopped after one round. Context compaction runs inside the request. Search query generation stays off, so the search itself sends the user's message as the query with no extra call. SearXNG is `services.searx` (searx.service, `DynamicUser`, in `assistant-search.slice`, MemoryMax 160M, expendable outside acer's counted budget at `OOMScoreAdjust=500`), JSON format on, on 127.0.0.1:8888 only, opened only by root and the assistant user (nftables), engines Bing, Seznam and Mwmbl (#2364), all enabled by name, so one blocked engine leaves two. DuckDuckGo and keyless Brave are removed: measured from acer's address on 28 Dec, DuckDuckGo answered with a CAPTCHA on 10 of 10 queries, and Brave answered too many requests on the first and was suspended for the other nine. Relevance is weak and Swedish poor (Seznam is a Czech index, Mwmbl's is small, Bing answered 7 of 10). An engine that fails is skipped for 30 s, one that answers with a CAPTCHA for an hour and one that rate-limits or denies for 10 min; Open WebUI sends no timeout of its own, so SearXNG's 4 s engine timeout bounds a search, and `assistant-search-vm` fails unless exactly those three general engines are enabled; its secret key random per boot in a root-only `/run` file (no sops). Brave Search API (#2366, merged 28 Dec, live reading owed): once the owner's `brave-search` secret exists (`ssh -t lenovo 'cd ~/nixos-config && just rotate-secret brave-search'`), SearXNG also runs its `braveapi` engine, the key rendered by sops into a root-only environment file that searx-init substitutes at start, never in the store; without the file acer declares no secret and exactly the three keyless engines (`assistant-search-brave-eval`). **Leaves the LAN, accepted by the owner:** every query goes from acer to Microsoft (Bing), Seznam (Czechia) and Mwmbl, and with the key also to Brave (the paid Search API), none to DuckDuckGo; with the web loader bypassed no result page is fetched. `assistant-search-vm` proves it offline with a stub engine |
| Code Execution | The Run button on a code block is on, in the browser (managed `code_execution.enable = true`, `code_execution.engine = "pyodide"`): Pyodide and its wheels ship in the open-webui-frontend store path and load from acer's own `/pyodide/`, so code runs on the phone at no server cost; unproven live. The code interpreter is off (managed `code_interpreter.enable = false`, #2278), and would do nothing here anyway: under native function calling with built-in tools off, 0.14.3 sends the model no tool to run code with |
| Interface | The package's defaults, plus one managed banner (`ui.banners`, ADR 0105): the model's host powers off at night, taken from asus's `power` entry in `modules/core/fleet.nix`; a changed banner save is refused with 403, and prompt suggestions saved here last until a restart |
| Audio | Speech to text in process: the local Whisper engine (managed `audio.stt.engine = ""`) with faster-whisper from the package and `audio.stt.whisper_model` set to a store path, Systran/faster-whisper-small at a pinned revision, fetched by hash (`WHISPER_COMPUTE_TYPE=int8`), so `HF_HUB_OFFLINE` stays on and nothing downloads; text to speech (#2327, merged 28 Dec, live reading owed) from assistant-speech.service on loopback (`modules/homelab/assistant-speech.nix`, below: `AUDIO_TTS_ENGINE=openai`, `AUDIO_TTS_OPENAI_API_BASE_URL` on port 8114, `AUDIO_TTS_OPENAI_API_KEY` pinned empty, `AUDIO_TTS_MODEL=piper`, `AUDIO_TTS_VOICE=en_US-ljspeech-medium`; `audio.tts.engine`, `audio.tts.openai.api_base_url`, `audio.tts.model`, `audio.tts.voice` and `audio.tts.split_on` Nix-managed since #2458, so an admin save that changes one returns 403), admins only (`USER_PERMISSIONS_CHAT_TTS=False`); nothing leaves the LAN; realtime voice off (managed `audio.realtime.enabled = false`: OpenAI's hosted API) |
| Images & Videos | Off (managed `image_generation.enable`, `images.edit.enable`, `image_generation.prompt.enable`, `video_generation.enable`): the engines are OpenAI and Gemini (hosted keys) or AUTOMATIC1111 and ComfyUI (a GPU acer lacks) |
| Pipelines | Off: a pipelines server would be a second connection, and the only one is the gateway |
| Database | Export and import, the package defaults; an imported config lands in memory only, as above |

Notes, read-only (ADR 0105 slice 1): nixpkgs' `mcp-server-filesystem` 2.6.0 runs as `mcp-server-filesystem
--transport streamable-http --read-only <dir>` on 127.0.0.1:8098 (`/mcp`), a `DynamicUser` with `IPAddressDeny=any`
and `IPAddressAllow=localhost`, no state directory, in its own expendable `assistant-notes.slice` at 144M (peak 109.6 MiB in `assistant-notes-vm`, × 1.3, rounded up to 16M) with OOMScoreAdjust 500, outside acer's counted
budget, so assistant.service keeps its 1920M (node peaked at 103 MiB resident in a local probe). `<dir>` is built at each deploy: one directory per source with the Markdown under `docs/` and the
top-level `.md` files of llm-gateway, factum, herman, pi-harness, nix-audit, skills and devenv-platform (their pinned
revisions), and nixos-config's `docs/` plus README.md, vision.md and goals.md. Forks (paddock, paddock-serve) are left out,
and so is every path naming ARTEX (`docs/artex/`, ADR 0100), which stays the owner's call; other docs that mention
ARTEX in passing are in. Three tools reach the model (`list_directory`, `search_files`, `read_text_file`); `search_files`
matches names, not content. Private input docs enter acer's store, readable by any local account.

GitHub, read-only (#2305): nixpkgs' `github-mcp-server` 1.14.0 runs as `github-mcp-server stdio --read-only
--lockdown-mode --toolsets=issues,pull_requests,repos` under nixpkgs' `mcp-proxy` 0.13.0, which serves it on
127.0.0.1:8096 at `/servers/github/mcp`. Its HTTP mode takes the GitHub token from each request's `Authorization`
header, so Open WebUI would have to hold it; in stdio mode the server reads `GITHUB_PERSONAL_ACCESS_TOKEN`, and
mcp-proxy's named server config gives that variable to the child alone. That config is a root-only sops template from
secrets/github/assistant-read.yaml, loaded as the unit's credential (`LoadCredential`), never in the store, in a unit
environment or readable by the assistant user. The unit is a `DynamicUser` with `IPAddressDeny` on the private, LAN,
tailnet and link-local ranges and `IPAddressAllow` for loopback and the LAN resolver only: the address filter cannot
name api.github.com, so public addresses stay open, and the binary's only host is api.github.com. Only root and the
assistant user open its port (`modules/homelab/assistant-port.nix`). Of its 22 read-only tools five reach the model
(`get_file_contents`, `issue_read`, `list_issues`, `list_pull_requests`, `pull_request_read`; about 2400 tokens of
schema per request). Its 128M cap (mcp-proxy and the Go server peaked at 66 and 25 MiB resident in a local probe) is its own `assistant-github.slice`, expendable (`sam.memory.expendable`, OOMScoreAdjust 500) and outside acer's counted budget, so the kernel and systemd-oomd kill there first and assistant.service keeps its 1920M. Until
the owner runs `ssh -t lenovo 'cd ~/nixos-config && just rotate-secret github-assistant'` and the file is committed
and deployed, acer declares no server, connection, port or secret. A stopped server or a dead token costs only the
tools: the chat logs `Failed to connect to MCP server 'github'` or the call returns an error, and the reply comes.
Issue and pull request text is untrusted input to the model (lockdown mode hides public items by authors without push
access, a filter, not a boundary): with read-only tools only, the worst an injected instruction can do is disclose
what the tools read inside the owner's own chat. Re-examine this before any write-capable tool is connected.

What can still drift, as rows outside the `config` table that persistent config does not cover: per-model overrides
and custom models (the `model` table: a model's system prompt, parameters and capabilities beat
`DEFAULT_MODEL_METADATA` for that model), prompts, skills, Knowledge, groups, and each user's own settings (the
`user` row's `settings`, such as the voice a user picks in their own Settings) and Python tools, which are rows by design. Function rows can be
created but never load while `ENABLE_FUNCTIONS` is off; tool rows run only in the Monty sandbox. `assistant-vm` runs on an empty database
and cannot see acer's; a drift there shows in a live read, as the assistant user on acer:
`sqlite3 /var/lib/assistant/data/webui.db 'SELECT id FROM model'`: the declared `homelab-` presets are rows there too,
so any other ID is an override.

Voice input (#2297) runs in assistant.service, under its `MemoryMax`: the package already ships faster-whisper, and a
separate speech service would take its cap out of the same budget. The model is Systran/faster-whisper-small
(multilingual, so English and Swedish; 484 MB `model.bin`), four files fetched by hash from Hugging Face at a pinned
revision into one store path, which faster-whisper loads as a directory without asking the hub. It loads at the first
transcription and stays. In `assistant-vm` (2 vCPUs) a 2.4 s English clip took 20 to 23 s cold, a second clip 16 to
20 s warm; after both, the unit held 973 MiB of anonymous memory and 507 MiB of page cache (the model file, which the
kernel reclaims before `MemoryMax` bites), with a `MemoryPeak` of 1685 MiB. `base` (145 MB) would be about
three times faster and lighter, but much weaker in Swedish; it is a four-hash change here if `small` proves too slow on
the phone. The microphone needs a secure context, which chat.sammasak.dev is; the edge's chat route sets no CSP,
Permissions-Policy or body limit. Since text to speech the unit has ffmpeg-headless on its path: Open WebUI converts a
recording in a codec it does not list (the browser's Opus WebM) to MP3 before faster-whisper reads it, and compresses
one over its 20 MB limit instead of failing.

Voice output (#2327) is assistant-speech.service, its own unit: `pkgs/assistant-speech/assistant_speech.py`, a small
server over the piper library that answers OpenAI's `POST /v1/audio/speech` with WAV, which Open WebUI transcodes to
MP3. The voices are rhasspy/piper-voices at a pinned revision, fetched by hash at build time into the store:
`en_US-ljspeech-medium` (the default) and `sv_SE-nst-medium`, which an admin picks in their own Settings, Audio. The unit
is a `DynamicUser` on 127.0.0.1 only with egress denied (`IPAddressDeny=any` but localhost), its port opened only by
root and the assistant user (`modules/homelab/assistant-port.nix`), and it refuses a request over 64 KiB with 413. It runs
in `assistant-speech.slice` with `MemoryMax` 576M, expendable (`sam.memory.expendable`, `OOMScoreAdjust=500`): a kill
fails one spoken reply and the assistant keeps answering. `assistant-speech-vm` read a slice peak of 450 MiB after an
English and a Swedish sentence. acer's declared expendable assistant caps total 1488M of the 1536M line
(`flake-modules/assistant-budget-check.nix`: embeddings 384, fleet 96, GitHub 128, maps 144, search 160, speech 576);
the GitHub slice is counted because its token file now exists (without it no slice is declared), and the notes server runs on lenovo since #2484.

Knowledge (#2325) embeds outside assistant.service: the owner writes Swedish, and both multilingual models compared
are 470.6 MB of fp32 weights (about 449 MiB in process), which on top of voice's 1685 MiB `MemoryPeak` does not fit
the assistant's 1920M `MemoryMax`. The model is intfloat/multilingual-e5-small (MIT, 118M parameters, 94 languages, Swedish among
them), as a Q8_0 GGUF (132 MB on disk) from janusz-bit/multilingual-e5-small-gguf at a pinned revision, fetched by
hash. intfloat publishes no GGUF, so it was checked once against intfloat's own `model.safetensors` at revision
614241f6: its F32 tensors are byte-identical, its Q8_0 tensors dequantize to the official values within Q8_0
rounding (worst error 0.0041), and its vocabulary matches but for the mask token. The upstream `services.llama-cpp`
module runs `llama-server --embedding --pooling mean` with it on 127.0.0.1:8116 (`DynamicUser`, `IPAddressDeny=any`
but localhost, no devices; only root and the assistant user open the port, through `homelab.assistant.backendPorts`
and `modules/homelab/assistant-port.nix`), in `assistant-embeddings.slice` with its own `MemoryMax` of 384M, expendable
(`sam.memory.expendable`, `OOMScoreAdjust=500`): it holds no state, so a kill fails one upload or query and the unit
restarts. The user role gets no Knowledge workspace and no chat upload (`USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS=False`,
`USER_PERMISSIONS_CHAT_FILE_UPLOAD=False`); 0.14.3 enforces the first on the server, the second only in the interface
and its built-in file tools, not on `/api/v1/files/`. These and the other user-role permissions on this page are
declared in `modules/homelab/assistant-permissions.nix` through `homelab.assistant.settings`, which makes the whole
`user.permissions` object Nix-managed (#2479): Admin, Users, Groups, Default permissions is read-only in effect, since a
save that changes any value gets 403 and changes nothing, while a group's own permissions stay editable
(`assistant-tools-vm`). A reranker is off: the smallest multilingual one,
BAAI/bge-reranker-v2-m3, is 568M parameters (about 2.3 GB) and a second pass per query. Chroma's vectors are not in
the nightly backup: after a restore, the admin's Knowledge reindex rebuilds them from the uploads. `assistant-vm`
creates a Knowledge collection as the owner, uploads one document of two English paragraphs and one Swedish, and with
no network asks in Swedish for the English spare-key paragraph and in English for the Swedish bicycle one, k=1 each
(a pending user gets 401), once after boot and once after voice; it fails if either unit reaches its cap or saw an OOM
kill. `assistant-vm-knowledge-seed` points llama-server at a missing model file and must fail. Live on acer at df93bec:
a probe file uploaded and processed, and retrieval returned its text for an English question and the same question in
Swedish; llama-cpp.service peaked at 144 MiB. Not read live: a Knowledge collection used inside a chat answer.

Its stored OAuth session row (the Authentik tokens) is deleted at the first chat: the provider issues no refresh token,
and Open WebUI refreshes any token within 5 minutes of expiry, which a 5 minute access token always is. That is
accepted and not a sign-out: the browser session is Open WebUI's own cookie (`BROWSER_SESSION_MAX_AGE`), and the row
serves only forwarding the user's token to tools and backends, which nothing here uses, and the `id_token_hint` of the
Authentik redirect at sign-out (single sign-out is #2205). A refresh token would store a 30 day credential and call
Authentik's token endpoint on every chat request.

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
| 3 local | none. The local model is Paddock on asus, reached as `homelab/local` through the llm-gateway | no quota; asus is off outside its power window |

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

A/B runs of Paddock's local model (arms, switch, evaluation, promotion): `docs/paddock-ab.md`.

### Prepared GitHub issues on local Qwen4

For an owner-authored, low-risk XS or S issue with the Pi task template, name up to three paths, checkable
acceptance criteria and a short Verification. Prepare a failing test and prove the check can pass. Run from a
clone of the project, substituting a real issue and test commit.

```bash
pi-ticket lint OWNER/REPO#N
pi-ticket prepare OWNER/REPO#N --red TEST_COMMIT --green KNOWN_GOOD_FIX
pi-ticket run OWNER/REPO#N --local --on acer-swift
```

A local ticket still fails at dispatch: devenv-platform's `local_runner.py` runs `sudo -n agent-run --local …`, and no
host grants that rule. Once [devenv-platform#194](https://github.com/sammasak/devenv-platform/pull/194) drops the
`sudo -n` and the lock is bumped, `agent-run --local …` run as `lukas` spools the request for the root
`agent-run-spool.service` (see [Run a task](nspawn-workers.md#run-a-task)) and needs no sudo. It reports a busy `ticket1`
with exit 1, not the 75 of a busy pi-ticket worker below.

The owner adds `agent:pi-ready` after lint. Handoff reports the Herdr pane on Acer. Only the final run result
in that pane describes the outcome. Omit `--on acer-swift` when already there. An ordinary run without
`--local` still defaults to the hosted `homelab/auto` route.

- Run at most one local ticket and one free hosted ticket together, on different repositories. Ordinary runs
  take an exclusive lock. The default, local and free hosted routes share five starts per UTC day.
  A busy worker returns 75. The existing exec-pool path has separate limits.
- The local adapter checks the gateway policy and the stable Qwen4 model served by Paddock on ASUS.
  For a new file, `${pkgs.piHarness}/ticket.mjs` (`PI_OFFLOAD_HARNESS` in `modules/workers/agents.nix`) classifies the task and can generate a candidate in
  one pass. Pi handles edits and bounded repairs. `pi_tokens` includes the classifier and generator.
  The bundles build from the `pi-harness` flake input (`npm run bundle`); to update them, move its `rev` in `flake.nix`
  and relock with `just bump pi-harness`; when `package-lock.json` changes, set a new `npmDepsHash` in
  `pkgs/pi-harness/package.nix` and refresh `lock-integrity.patch`, or drop it once upstream's lockfile
  carries the integrity values.
- The free hosted route is off: `sam.agents.freeHosted.enable` (default false, unset on acer) adds its
  4114 signer, extracted key and `/etc/pi-ticket/free.json`. The gateway keeps the `pi-ticket-free` project, since
  its key is in the project-keys secret, but without the signer only the gateway holds that key.
- Once the owner turns it on, use `pi-ticket run OWNER/REPO#N --free-hosted --on acer-swift` only with a reviewed
  [isolated bundle](https://github.com/sammasak/devenv-platform/blob/main/agents/pi/ticket/FREE_HOSTED.md)
  for low-risk public work or a self-contained sanitized task from a private repository. Only the sanitized
  prompt and selected snapshots may leave the host. Exclude credentials, issue text, identifying paths and logs.
  Acer signs the request for the batch project `pi-ticket-free` on port 4114. Its only model is `auto` in
  free hosted tiers 1 and 2. A local outage never selects this route.
- Give independent implementation tasks to Luna while Pi runs. The coordinating agent reviews the exact diff,
  reruns the checks and decides whether to advance the draft. Track coordinator and Luna usage separately
  when available. The dashboard compares worker tokens per verified draft, including recorded failed attempts.
- The dedicated `ticket1` guest receives a prompt, a check and a task specification. Its egress proxy signs
  with the separate `pi-ticket` batch key, limited to tier 3 and `local`. No hosted fallback is available.
  The guest can fetch and push through the pool filter. Only the dispatcher can edit the issue or open the PR.
  The guest checks the prepared revision before calling Pi, with up to three rounds and 900 seconds per check.
  Spill shortens large tool results. Keep the issue context small, ideally under 16k tokens.
- Only a successful patch with matching model evidence is parked on `pool/ID`. Acer checks the branch ancestry,
  scope, protected tests and project gates independently before creating a draft PR. Review and merge stay manual.
  Use the Pi agents dashboard for local outcomes and acer's `~/.local/state/pi-ticket/runs.jsonl` for the
  run record. For interrupted runs, inspect the matching `container@ticket1` journal and remote refs before
  restoring a stale running label.
- Deploy the gateway configuration, encrypted key and worker together on acer, then update the dispatch client.
  Roll back the project and its key together. A missing or extra project key prevents gateway startup.

#### Autonomous tickets on Acer

The user timers work without an open Codex session. Keep production polling off until at least eight clean
results from ten prepared local tickets across two repositories, with no protected test changes or hosted
implementation. Review each run and obtain owner sign-off before enabling the timers. Use a repository-scoped
`GH_TOKEN` in a mode-0600 `~/.config/pi-ticket/poll.env` outside the Nix store. Verify noninteractive Git SSH,
user lingering, Loki, the local gateway project, the serving model and the dedicated guest before enrollment.

Example Home Manager enrollment after qualification:

```nix
sam.pi = {
  pollRepos = [ "sammasak/skills" "sammasak/devenv-platform" ];
  autonomousRepos = [ "sammasak/skills" "sammasak/devenv-platform" ];
  freeRepos = [ ];
  reviewRepos = [ ];
};
```

- `pollRepos` selects repositories from `sam.agents.repos`. With only this option, tickets need
  `agent:pi-ready` and a prepared branch. Set it to `[ ]` to stop all three timers.
- `autonomousRepos` gives standing approval to prepare and run owner-authored issues that meet the
  [contract](https://github.com/sammasak/devenv-platform/blob/main/docs/templates/pi-task.md).
  Include `size:xs` or `size:s` and `risk:low`. Use `agent:hold` to pause one issue.
  Existing linked PRs and active, blocked or review states stay out of dispatch.
- The NixOS option `sam.agents.ticketChecks` maps each exact command to its protected Python test file per repo.
  The initial commands are `python3 -B tests/comment_ban_test.py` in devenv-platform and
  `cd evals && python3 -B -m pytest -q tests/test_nix_audit_regressions.py` in skills. Include the test
  and one or two source files in scope. Review additional suites before enrolling them.
  Generated tests use only the local ticket project on loopback port 4115. The host checks a real regression
  in an offline bubblewrap sandbox, then verifies the fix, test identity, scope, complete 60-line budget and lint.
- `freeRepos` runs an independent timer only for explicitly approved sanitized bundles. Preparing a bundle
  reserves that ticket for the free worker. Local failure never enables the hosted route.
- `reviewRepos` explicitly permits sending masked requirements, a bounded diff and gate evidence to Codex.
  Leave strictly local work out. At 21:05 on weekdays, review new clean heads and save findings under
  `~/.local/state/pi-ticket/reviews/OWNER/REPO/PR/SHA.json`. The service never merges or approves a PR.

Local and free workers check every 15 minutes on weekdays from 08:30 to 17:45 Stockholm time.
The three-hour service limit leaves a buffer before ASUS powers down. Use `pi-ticket queue --dry-run
--autonomous sammasak/skills sammasak/skills` to explain eligibility. `pi-ticket discover --limit 3
sammasak/skills` asks local Pi for proposed slices without filing issues. Proposals require review.
Check the Pi agents dashboard for queue depth, oldest age and blocked reasons, then the service journal
and per-issue state in `~/.local/state/pi-ticket/queue`. Resolve a blocked branch before requeueing.
An interrupted run with no active worker and no linked PR becomes blocked after three hours.

#### Supervised comparison

On 20 December 2026 both routes ran [skills #202](https://github.com/sammasak/skills/issues/202)
on base `d1c4c2d` with the same task and Qwen4 model through the existing gateway.
Both passed 11 focused tests. Gateway token deltas matched the updated worker counters, including
Pi's cache reads and writes. These runs took place outside the dedicated guest.

| Route | Seconds | Requests | Input | Output | Total | Independent review |
|---|---:|---:|---:|---:|---:|---|
| Pi loop | 59 | 5 | 19,709 | 521 | 20,230 | Needed a final newline. |
| One-shot | 31 | 2 | 360 | 495 | 855 | Nine Ruff findings and no directory-type check. |

The old Pi counter omitted cached prompts. Discard its token totals when comparing these routes.
An earlier repair trial passed its checks but missed the explicit nonempty assertion.
The one-shot result still needed work, so these figures measure generation only.

Use the one-shot route for self-contained new files with strong checks. Review the acceptance criteria
against the diff even after tests pass. Count failed attempts when comparing tokens per accepted draft.

### In an nspawn guest on acer (`pi1`, `pi2`)

The same Pi, with no key in the guest: its provider calls the `gateway` egress on its veth's host address, `10.233.<i>.1:4110`, whose
host-side proxy signs with `llm_gateway_pi_key` (docs/nspawn-workers.md). On acer:

```bash
systemctl start container@pi1
pane=$(herdr --machine acer-swift workspace create --label pi1 --cwd /home/lukas --no-focus | jq -r .result.root_pane.pane_id)
herdr --machine acer-swift pane run "$pane" "bash -c 'exec -a pi machinectl shell lukas@pi1 /run/current-system/sw/bin/fish -l -c \"pi --model homelab/local\"'"
herdr --machine acer-swift agent rename "$pane" pi1
```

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
| `google/*` with the old `~/.env` key | prepaid billing project | | 402; would bill if topped up | **excluded**; delete that key |
| `cerebras/qwen-3.8-27b`, `gpt-oss-120b` | prepaid trial credits ($5, 30 days); auto-recharge off by default | 5 RPM, 1M TPD on the trial per docs; the key showed 450 RPM, 150K TPM on 2026-10-17 | requests fail when credits run out; the card is only charged when credits are bought or auto-recharge is enabled | verified (logic 3/3 each); **not routed**: a card is on file and auto-recharge was never observed off, so the llm-gateway keeps it `trial-credit` (2026-10-17, llm-gateway#13) |

## pi-nix: chat with the local Nix expert

On lenovo (the `sam.fleet.deployer`; `modules/programs/cli/pi/pi-nix.py`, `pi-nix.ts` and `nix-find.py`, packaged by
this module, whose build runs `test_pi_nix.py`).

### Start

```bash
pi-nix            # an interactive Pi chat in a fresh nixos-config worktree from origin/main
```

- The worktree is `~/.cache/pi-nix/chats/<stamp>` on branch `pi-nix/chat-<stamp>`. On exit it is removed with its
  branch when nothing changed; otherwise pi-nix prints its path and keeps it.
- Pi's own model traffic goes through the gateway only: Pi runs with its own agent directory
  (`~/.cache/pi-nix/chats/<stamp>.agent`) whose only provider is the gateway's `homelab`, no provider keys in its
  environment, and no other extension. The chat runs on `homelab/local` (one tier-3 model, Paddock on asus; lenovo
  cannot reach asus:11540 itself) while the gateway reports Paddock ready, and on `homelab/auto`, the gateway's free
  cloud tiers, while it does not (#1546). pi-nix still refuses to start when the gateway's `/status` does not answer,
  or when Paddock is ready but serves another model than Qwen 4.
- Paddock is the only local engine (no Ollama, no llama.cpp). Its window is 131072 tokens (#1462), and the first long
  prompt cold-fills slowly: 108k tokens took 687 s on 14 Dec.
- The 14 Dec reading on the 131072 window: with spill on (the default) a six-doc read answered correctly in 136 s at a
  14k peak prompt; with extensions off the same task took 581 s at a 77k peak prompt, also correct, and asus kept
  6.2 GiB free. So keep spill on, and the window holds real sessions past 60k (reading on nixos-config #1462).
- Two ladders of five small Nix refactors each ran through agent-run on 14 Dec (nixos-config #1471 and #1479);
  10/10 passed their precommitted check on the first round in 87-199 s each, with parity unchanged on every host.
  The second ladder reached Paddock through the gateway pi-lane (#1478). Pi takes text-level Nix cleanups, docs and
  verbatim fixes; a change to option definitions or module merging needs an eval outside the guest first (#1475
  failed eval before its fix).
- The appended system prompt is about 450 tokens (the tools, the VERIFY protocol, /gate and /pr); Pi loads the
  repo's context file as usual, and the model reads `docs/nix-modules.md` on demand. Compaction is the same
  `localCompaction` as every `homelab/local` session (`modules/programs/cli/pi/settings.nix`), below the gateway's
  limit. Sessions are kept in `~/.cache/pi-nix/sessions`; the agent directory goes with an unchanged worktree.

### What the chat can do, and what that means

The chat is not a sandbox. The model runs with the owner's shell on lenovo: the logged-in `gh`, ssh to acer as
`lukas`, read access to `/run/secrets/llm_gateway_pi_key` (so `curl` could reach the gateway's hosted tiers), and
the rights to push and open PRs itself; it can also rewrite its private `models.json` mid-session. "Forced local" covers
Pi's own model requests only. `/gate` and `/pr` verify a wrong model's change (scope, lints, parity, guards, VERIFY);
they do not stop a hostile one, which could act outside them. The environment is an allowlist (`--no-mcp`, no provider
keys), which narrows accidents, not intent. The one-shot `pi-nix -p` keeps the real boundary: Pi runs in the
agent-run guest without credentials. Owner decision, not made: a dedicated gateway project key limited to tier 3 for
the chat would make "local only" hold for any HTTP call it makes, at the cost of one new secret.

### In the chat

- Tools the model calls: `nix_find(host, kind, query)` for options (`options` regex, `option` exact name) or
  `packages` (built on acer for that host at the base, about a minute the first time), and `nix_gate(host, verify)`.
- `/gate <host> [VERIFY: ...]`: the gate below, on acer, over the worktree's change (a snapshot commit sent to acer as a
  bundle, the worktree untouched); without clauses it takes the model's last `VERIFY:` line. The verdict is shown and
  sent to the model, so it can fix what failed.
- `/pr <host> [VERIFY: ...]`: the same gate, then the PR: the gated tree is committed on `pi-nix/<host>-chat-<stamp>`,
  pushed through the normal hooks, checked with `just check-commit` and opened as the owner. Never merged.

Example:

```text
$ pi-nix
> make ripgrep available on acer
  (the model calls nix_find acer packages ^ripgrep$, edits hosts/acer-swift/configuration.nix and ends with
   VERIFY: package ripgrep)
> /gate acer-swift
  scope: M hosts/acer-swift/configuration.nix ... GATE PASSED
> /pr acer-swift
  https://github.com/sammasak/nixos-config/pull/...
```

### One-shot, for scripts and agent-run

```bash
pi-nix -p "make tailscale an exit node on lenovo"   # prints the PR URL
pi-nix -p --no-pr "install ripgrep on acer"         # run and gate, report, open no PR
```

Exit 0 passed, 1 gate failed, 2 refused (no single host named, or over 500 characters), 3 Paddock or the agent slot
unavailable, 4 a tool or host failed.

The model understands and solves; pi-nix only verifies.

- Local first: Pi runs through `agent-run` on acer, whose lane (`pi-lane`, #1543) runs `local` while the gateway
  reports Paddock ready and `auto`, its free cloud tiers, otherwise. Before each attempt pi-nix reads acer's gateway
  `/status`: unreachable, it exits 3; Paddock ready but serving another model than Qwen 4, it exits 3; Paddock off, it
  logs that the lane runs `auto` and starts the run (#1546). For about a minute after Paddock stops, the gateway still
  reports it ready while its `/v1/models` lists nothing: pi-nix then runs `agent-run --auto`. A `local` run that ends
  `failed` or `error` with 0 Pi tokens and "server is shutting down" in its summary (pi-offload's report of a Paddock
  that stopped under it) is run once more on `auto`, as `pool/<id>a`. It never contacts asus. A `local` run whose
  `models` name anything but Paddock's Qwen 4 fails; an `auto` run's models are the gateway's free choice.
- pi-nix finds only the one host the request names. On acer, at origin/main, it builds Pi's read-only lookups into the
  store, which the guest shares: `nix-find options|option|packages`, over the host's `pkgs.nixosOptionsDoc` (without
  defaults and examples; lenovo: 26,119 options, 10.5 MB) and the pinned nixpkgs `nix-env -qaP --meta` index
  (105,131 attributes, 9.2 MB, cached per nixpkgs revision). A query prints at most 15 lines, about 35 to 500 tokens.
- Pi gets the request, the lookups, `docs/nix-modules.md` inline, and one duty: end its reply with
  `VERIFY: option <path> = <JSON>; option <path> absent; package <attr>` (any number of clauses).
- The gate, on acer, trusting nothing Pi says:
  - the run's models fit its lane (`local`: only Paddock's Qwen 4);
  - scope: only added or modified regular `.nix` files under `hosts/<dir>/` and `modules/`, never
    `modules/programs/cli/pi/` or `modules/core/checks.nix`, no deletion, rename, symlink, test or check file; no added
    line looks like a key or token; no line of a changed hunk (8 lines of context, so a condition below a bare
    `assertion =` is seen) mentions `assertion`, `assert `, `assertMsg`, `throwIf`, `throwIfNot`, `throw`, `abort`,
    `sam.checks`, `checks =`, `factsCheck` or `failedAssertions`;
  - the host evaluates and every VERIFY clause holds: an option clause reads the evaluated config by attribute path
    (quoted names such as `systemd.services."foo".enable` work; `absent` means the path is missing), compared as typed
    JSON (`true` is not `1`); a package clause checks that its derivation is in the build closure of the host's
    toplevel derivation (build inputs included), not that it is installed at runtime;
  - the repo lints; `just parity` under the heavy lock moves no other host;
  - on every host, `length config.assertions` does not drop and every `config.sam.checks` entry keeps its drvPath
    (parity cannot see a deleted assertion or a weakened check); a new check may appear on the target host only; for
    `assertions` and `warnings`, `options.<x>.highestPrio` is unchanged (no `mkForce` over them), every file that
    defines them at base still does, and no file's count of definitions drops;
  - when the host moved, no clause but `absent` already held at base and one is new;
  - `just check-commit <sha> deploy-activate-<host>` where that check exists.
  One retry with the failing step's output. Pi changing nothing and stating no VERIFY is a decline: no retry.
- No configuration change: when the host's build is identical to base, the PR is a draft titled `<host>: no
  configuration change`, unless the request asks for a refactor (the word, not negated); a refactor request must leave
  the build identical.
- Evaluations keep import-from-derivation on: the desktop hosts' stylix base16 scheme needs it.
- Pass: pi-nix commits exactly Pi's gated tree, refuses to push a different tree, pushes through the normal hooks,
  reruns check-commit on that head and opens the PR as the owner (a draft when that check fails). It never merges or
  deploys. Fail: no PR; Pi's `pool/<id>` branches hold every attempt.
- Limit: the gate proves the VERIFY clauses hold and, when the host changed, that they did not hold before; it cannot
  judge whether they are the right test of the request. Each PR body says so; read the request against the diff.
  "Holds" is evaluation, not a running service (verify-service does that after a deploy). Residuals: a value an
  assertion reads, changed elsewhere, can weaken it unseen; flake checks that test assertion failures run only in the
  scheduled gate; the tripwire also refuses harmless changes near an assertion.
