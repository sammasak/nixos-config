# 0105: The assistant reads project notes through a read-only MCP filesystem server; the calendar waits for one owner step

## Status

Proposed (27 December 2026), nixos-config#2279, epic #2150. Slice 1 is built by `modules/homelab/assistant-notes.nix` (the notes directory, every host) and `modules/homelab/assistant-notes-server.nix` (the server, where the assistant runs), and checked by `flake-modules/assistant-notes-check.nix` (acceptance 3, 4, 5 and 7 offline; 1, 2 and 6 live); slice 2 is design only. Slice 1 needs no
credential and can be built after this merges; slice 2 is built only after the owner has done the steps below.
Source read: the installed Open WebUI 0.14.3 on acer (module names below are inside its `open_webui` package) and the
pinned nixpkgs (rev 23bf328, its narHash matches flake.lock).

## Context

The owner asked: "how do i make this my internal assistant with calendar and project notes etc?". Constraints from
#2279: local model only; nothing of the owner's leaves the LAN; no credential of the owner's becomes reachable by
another user (visitors stay off, #2187's per-user isolation holds); read-only first.

Facts that decide the mechanism:

- Knowledge (RAG) needs an embedding model. The default engine is an in-process SentenceTransformer,
  `sentence-transformers/all-MiniLM-L6-v2` (`open_webui.config` lines 1034 to 1050). With `OFFLINE_MODE=True`, pinned
  in modules/homelab/assistant.nix, Hugging Face is offline and auto-update is off, so it is never downloaded: acer's
  journal shows `Error loading SentenceTransformer: Cannot find an appropriate cached snapshot folder` at each start on
  27 December (10:13 and 12:17 UTC). Knowledge does not work today. Making it work means fetching a model from the
  internet into the state directory, packaging one (a new platform piece, rule 11), or an embeddings endpoint the
  llm-gateway does not have. Ingest is through the UI or the API (`ENABLE_API_KEYS=False` is pinned), so no deploy can
  refresh it, and the content lands in Open WebUI's database. And #2287 notes that Knowledge attached to a model is
  ignored under native function calling while built-in tools are off, unless
  the fork's native-function-calling commit on homelab (sammasak/open-webui#2) pastes it as legacy did (applied since the native switch, #2150).
- Tool servers are configured from the environment: `TOOL_SERVER_CONNECTIONS` (`open_webui.config` lines 366 to 375),
  type `openapi` or `mcp`; the MCP client speaks Streamable HTTP only (`open_webui.utils.mcp.client`). With
  persistent config off, the environment value is what every read returns (`open_webui.models.config`, `Config.get`).
  A connection with no `access_grants` is admin-only (`open_webui.utils.access_control`, `has_connection_access`,
  lines 150 to 178), checked again on every call (`open_webui.utils.tools`, `connect_mcp_server`, line 252).
  `config.function_name_filter_list` trims the tools sent to the model (same function, lines 288 to 295). A model's
  `meta.toolIds` attach a tool to every browser chat (`open_webui.utils.middleware` lines 2451 to 2453, 3078 to 3079),
  so `DEFAULT_MODEL_METADATA` could carry it; since 28 Dec it carries none, see the Web Search row of `docs/pi.md`.
- nixpkgs carries `mcp-server-filesystem` 2.6.0 (the official modelcontextprotocol server). It serves Streamable HTTP
  on `HOST` (default 127.0.0.1) and `PORT` at `/mcp`, rejects non-localhost Origins, takes its directories on the
  command line only (no client Roots over HTTP), and `--read-only` serves only its ten read-only tools. Its
  `search_files` matches names, never content. `mcpo` is not in nixpkgs; `mcp-proxy` 0.13.0 is, but is not needed.
- acer's budget (modules/core/memory-budget.nix) sums every MemoryMax with about 40M to spare. assistant.service is
  capped at 1920M; its MemoryPeak since its last start read 1006M (1055297536 bytes) on 27 December.

## Decision

**Slice 1, project notes, no credential.** One read-only directory built by Nix from what the deploy already has:
the `.md` files under nixos-config's docs (the ADRs included) and its top-level README.md, vision.md and goals.md,
plus `docs/` and the top-level `.md` files of the owner's own pinned inputs: llm-gateway, factum, herman,
pi-harness, nix-audit, skills, devenv-platform. Forks (paddock, paddock-serve) are left out; ARTEX is the owner's
call, and until then no path naming ARTEX is in the notes (`docs/artex/` and ADR 0100 are filtered out). Each deploy rebuilds it. GitHub issues are not in slice 1.

It is served by `mcp-server-filesystem --transport streamable-http --read-only <dir>` as a DynamicUser unit on a new
loopback listener, with `IPAddressDeny=any`, `IPAddressAllow=localhost`, `ProtectSystem=strict`, `ProtectHome=true`,
`PrivateTmp`, `PrivateDevices`, no capabilities, no state directory, and its own expendable slice at
144M with OOMScoreAdjust 500, outside the counted budget, so assistant.service keeps its 1920M (as built; the first draft
took 128M from assistant.service's cap). An nftables rule in the pattern of
modules/homelab/assistant-port.nix lets only root and the `assistant` user open that port. Open WebUI gets one
pinned `TOOL_SERVER_CONNECTIONS` entry: type `mcp`, id `notes`, `auth_type` `none`, `forward_cookies` false, no
`access_grants`, `function_name_filter_list` `list_directory,search_files,read_text_file`. The server is not
preselected: under legacy function calling a preselected server costs every message a second model call (measured
7.86 s against 1.47 s to first content), so the admin selects notes per chat. An assertion beside the pinned one fails
evaluation if a connection gains `access_grants`, a forwarding auth type (`session`, `system_oauth`) or cookies.
Expected added input: the three tool schemas, about 700 tokens per request in a chat where the admin selects Notes (measured in `assistant-notes-vm`: 3,228 schema characters, about 800 tokens).

Rejected: Knowledge, for the four reasons above. A custom tool server, because a packaged one exists.

**Isolation.** Only the Authentik group `assistant-owners`, which is the owner and the coordinator's operator login `claude-coordinator`, signs in, as admin
(`OAUTH_ADMIN_ROLES`); password and signup are off and visitors are off. A second account would be role user or
pending, and an MCP connection with no grants is admin-only, checked per call. The server reads one store directory
of already-committed docs; `/nix/store` is world-readable, and acer's only login account is the owner's. It has no
write tool, a read-only filesystem, no egress beyond loopback, and receives no token or cookie.

**Night window.** `WEBUI_BANNERS` (`open_webui.config` lines 2328 to 2345) is one setting: a pinned `info` banner
saying the model sleeps from 21:00 to 08:30. It is static, so it shows all day; it is added with slice 1.

**Slice 2, calendar, design only.** A secret iCal address (Google: Settings, the calendar, Integrate calendar, Secret
address in iCal format) is the smallest credential: one calendar, read-only by construction, revoked by resetting it.
Google's CalDAV and Calendar API both need an OAuth client and a refresh token (`calendar.readonly` at best); an
app-password CalDAV server (iCloud, Fastmail) grants a whole account. A timer unit runs nixpkgs' `vdirsyncer` 0.21.0
(its read-only `http` storage) and `khal` 0.14.1 to write a plain agenda of the next weeks into a directory a second
read-only `mcp-server-filesystem` instance serves, wired as above. That timer is the only piece with egress, to the
calendar host only; it carries no owner data out, and the model stays local. The address lives in a new sops file
with recipients the personal key and acer-swift (the rule of `homelab/assistant.yaml` in secrets/.sops.yaml), read
through a root-owned sops template by the sync unit alone (LoadCredential), never by Open WebUI or a tool server.
The owner's flow is a new `calendar` entry in scripts/rotate-secret.py (`just rotate-secret calendar`): it pages the
link, reads the address hidden, checks its shape, writes it with `sops set --value-file`, prints nothing.

GitHub issues, a later slice: a fine-grained token with Issues read and Metadata read on the chosen repositories, in
its own sops file for acer, behind nixpkgs' `github-mcp-server` 1.14.0 in read-only mode, the same wiring.

## Consequences

- No full-text search: the model finds a file by name or listing, then reads it. If acceptance 1 fails for that
  reason, add one generated index of first headings to the directory.
- Notes are as fresh as acer's last deploy. Private input docs enter acer's store, readable by any local account.

## Amendment, 29 December: the server runs on lenovo

acer's expendable assistant slices would sum 1632M against the 1536M line once the GitHub tool server's 128M slice is
declared (`assistant-expendable-budget`), so the notes server moved to lenovo (nixos-config#2150). It is the same unit
and slice, enabled by `homelab.assistant.notes.serve` in modules/homelab/assistant-notes-server.nix, listening on
lenovo's LAN address at `sam.fleet.listeners.assistant-notes` (`from` acer only). `IPAddressAllow` is acer's address
instead of localhost. modules/homelab/assistant-notes-tool.nix registers the connection on acer, and
modules/homelab/assistant-port.nix resets every acer user but root and `assistant` that opens lenovo's port. The hop
is cleartext HTTP on the LAN with no key; the server checks no Host header, only refuses a non-localhost `Origin`.
Notes are now as fresh as lenovo's last deploy, and the private input docs sit in lenovo's store too. With lenovo
down the notes tool fails per call and chat keeps answering (`assistant-notes-vm`, three nodes).

## Acceptance tests

Slice 1, each PASS or FAIL:

1. Ask a question answered only in docs/adr/0102-authentik-opt-in-remember-me.md (the remember-me offset): the
   answer is correct and names that file.
2. The gateway journal for that request: every `gateway_token_usage` line with `"project":"assistant"` has `model`
   starting `asus-paddock/`, and the answer's line has `tool_calls` above 0.
3. `systemctl show` of the notes unit prints `IPAddressDeny=0.0.0.0/0 ::/0`, `IPAddressAllow=127.0.0.0/8 ::1/128`,
   `DynamicUser=yes`; `nft list table inet` of its rule shows only root and assistant admitted; a connect as `lukas`
   to the port is reset.
4. In the assistant VM check, a second account (role user) gets no notes tool: the call logs `Access denied to MCP
   server notes` and the reply holds no notes content.
5. A JSON-RPC `tools/list` to the server lists no `write_file`, `edit_file`, `move_file`, `create_directory`,
   `copy_file` or `append_file`; a `tools/call` of `write_file` fails.
6. A new one-line question's answer call reads under 2000 input tokens in the gateway journal.
7. Each page shows the night banner.

Slice 2, the same shape: an event-only question answered with its date (1, 2, 6), the agenda server's properties
and nftables rule (3, 4, 5), and: `stat` of the decrypted secret and its template shows root, mode 0400;
`sudo -u assistant cat` of each fails; neither assistant.service's environment nor its EnvironmentFile list names it.

## Open questions for the owner

1. Which calendar: Google (which calendars) or another provider? Is a secret iCal address acceptable?
2. Vault rooms, by top-level name only. Candidates: architecture, decisions, dev, homelab, workflows, and
   tech-radar.md. Never: personal, whoami, fitness, company, sweden-company, sessions, archive. Ask: content.
3. ARTEX's docs in the notes, yes or no?
4. Is a static all-day night banner enough, or should the UI say it only while the model is down?
5. GitHub issues as a later slice, and on which repositories?
