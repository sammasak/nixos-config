# 0109: Open WebUI runs from our fork; extensions are tool servers, and maps is the first

## Status

Accepted (28 December 2026), epic nixos-config#2367, fork pattern #2055.

## Context

The owner asked on 28 December 2026: "i want us to fork it and extend it using a plugin like system so that we can easily keeping it up to date with its upstream. i want us to add "maps" festure so that i can do all in one travel planning".

Open WebUI 0.14.3 (`dd63cdd`) already renders MCP Apps. A tool whose `_meta.ui.resourceUri` names a `ui://` resource has its HTML, up to 5 MB, shown in the chat in a sandboxed iframe with an opaque origin (`open_webui.utils.mcp.apps`, `MCPApp.svelte`). The tool's arguments and its raw result, including `_meta`, go to the iframe. The model gets only the text content, plus `structuredContent` when that differs from the text (`MCPClient.normalize_tool_result`). The resource's `_meta.ui.csp` sets the iframe's CSP. Open WebUI advertises the extension `io.modelcontextprotocol/ui` when it connects.

Inline HTML from an OpenAPI tool is the other route. It needs a content type that aiohttp happens to parse as JSON before the model gets a short context. With a plain `text/html` reply, the model has to make a second call. Functions (pipes, filters, actions) are off here and would run inside upstream's process.

## Decision

- `sammasak/open-webui`: `main` only fast-forwards from upstream. `homelab` starts at the release tag we run and carries our commits. `PATCHES.md` on `homelab` lists every commit that touches an upstream file. The flake input `open-webui` pins one `homelab` rev, and its overlay gives both `open-webui` and `open-webui-maps` (`flake-modules/overlays.nix`). Nothing private goes into the fork.
- The plugin system is `extensions/` on `homelab`. Each extension is a standalone package, built by the fork's flake from the same rev, run as its own unit and registered through `homelab.assistant.toolServers`. It imports nothing from `open_webui`, so maps adds **zero** lines to upstream files.
- A loader for backend routers and frontend panels waits until an extension needs something MCP Apps cannot do. The hooks are known: about 2 lines after the last `include_router` in `open_webui/main.py`, and about 3 in a layout using `import.meta.glob`.
- Maps v1 (`extensions/maps`) is an MCP server on loopback port 8099 with three tools:
  - `plan_trip(trip, stops, mode)` geocodes, routes, saves and shows the trip in one call.
  - `search_places(query, near)` shows search results as pins.
  - `get_itinerary(trip)` shows a saved trip.
- Each tool returns a short text for the model. The pins and the simplified route polyline go in `_meta.map` for the iframe only, so one map answer costs one tool call and few tokens.
- Every public map provider is off. The coordinator ruled on 29 December 2026: "No user location or query leaves the LAN to a public provider until sammasak/open-webui#16 is closed." The server takes `--geocoder`, `--router` and `--tiles`, each unset by default, and acer sets none. Without `--local-data` (below) `plan_trip` and `search_places` then answer that maps is not configured and send no request, `get_itinerary` reads the local store, and the app draws no tile layer and its CSP lists no domain, so the browser fetches no tile.
- When a provider is set later, the server keeps the operators' usage rules (Nominatim, FOSSGIS OSRM, the OSM tile policy): each host gets at most one request per second, serialised in-process; every answer is cached in SQLite; the User-Agent is `open-webui-maps/0.1 (+https://github.com/sammasak/open-webui)`, with no person's name or email. The opaque-origin iframe sends no Referer, which the tile rules must be checked against (#16). Leaflet 1.9.4 is pinned by hash and inlined into the app, so no CDN is involved.
- Amended 1 January 2027 (#2485): acer runs the local-only mode of fork PR sammasak/open-webui#40 (`--local-data DIR`), because no public provider may be used while #16 is open and a self-hosted Nominatim and OSRM does not fit acer's memory. `DIR` is built in a derivation by the package's `open-webui-maps-build-local` from two pinned files: GeoNames `cities500.zip` (CC BY 4.0) and Natural Earth 1:50m admin 0 countries (public domain, at a pinned commit of `nvkelso/natural-earth-vector`). `search_places` and `plan_trip` resolve towns and cities worldwide from the SQLite gazetteer, most populous first; a name whose second match has at least a tenth of the first one's population is listed as candidates, not placed. Legs are great-circle lines with distances, labelled "straight line, no road route", with no travel time. The country outlines are inlined in the app under the pins with the GeoNames and Natural Earth attribution; there is no tile layer and the CSP still lists no domain. `--geocoder`, `--router` and `--tiles` stay unset, and the server refuses them together with `--local-data`. Road routes, street search and tiles come back only through #16.
- GeoNames publishes only the current daily dump, at a fixed URL, so the fetch's hash pins the dump of 1 January 2027 (the Wayback Machine answers nix's fetchers with 429). Once that URL serves a newer dump, a builder that has neither the fetched file nor the built data directory fails with a hash mismatch; the fix is a dated copy of the pinned file under the same hash, or a new hash. Natural Earth uses integer coordinates in a few places, which the fork's builder does not accept, so the derivation rewrites each whole number as a float first (#2657).
- Trips are saved by name in `/var/lib/assistant-maps/maps.db`. Only admins use the tool: the owner and the operator account.
- Egress: the unit sets `IPAddressDeny=any` and `IPAddressAllow=localhost`, so the kernel refuses every destination but loopback; the code's allowlist is the set of configured provider hosts, empty on acer. A provider on another host needs both a flag and a wider `IPAddressAllow`.
- The unit runs as a DynamicUser with `MemoryDenyWriteExecute` in `assistant-maps.slice` (144M: the VM's measured peak of 92 MiB, page cache included, times 1.5; with local data the VM's slice peak is about 102 MiB, 71% of the cap, so the cap stayed (#2485); OOMScoreAdjust 500, expendable). Only root and the assistant user open its port (`modules/homelab/assistant-port.nix`). It has no access grants, so only an admin gets its tools.
- Keyless. If the public services' limits bite, the keyed alternative is an OpenRouteService API key for routing and geocoding. That is the owner's credential, for the one credentials list.

## Consequences

- A sync merges upstream's next tag into `homelab`. It conflicts only in files `PATCHES.md` lists, and today it lists none.
- The three `use_builtin_tools` gates of #2365 are one-line edits at three sites in `middleware.py`. One hook cannot replace them, because forcing `function_calling` to `legacy` changes tool calling too. When they move to the fork, they become one listed commit of about 3 lines.
- Trips are keyed by name, not by chat. Per-chat keys need a `headers` field on tool server connections (`{{CHAT_ID}}` is templated upstream).
- The trip database is not in the SQLite backups. The cache can be rebuilt, and a trip can be re-planned from its chat.
