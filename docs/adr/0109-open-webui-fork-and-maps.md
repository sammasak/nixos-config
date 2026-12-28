# 0109: Open WebUI runs from our fork; extensions are tool servers, and maps is the first

## Status

Accepted (28 December 2026), epic nixos-config#2367, fork pattern #2055.

## Context

The owner asked on 28 December 2026: "i want us to fork it and extend it using a plugin like system so that we can easily keeping it up to date with its upstream. i want us to add "maps" festure so that i can do all in one travel planning".

Open WebUI 0.14.3 (`dd63cdd`) already renders MCP Apps. A tool whose `_meta.ui.resourceUri` names a `ui://` resource has its HTML, up to 5 MB, shown in the chat in a sandboxed iframe with an opaque origin (`open_webui.utils.mcp.apps`, `MCPApp.svelte`). The tool's arguments and its raw result, including `_meta`, go to the iframe. The model gets only the text content, plus `structuredContent` when that differs from the text (`MCPClient.normalize_tool_result`). The resource's `_meta.ui.csp` sets the iframe's CSP. Open WebUI advertises the extension `io.modelcontextprotocol/ui` when it connects.

Inline HTML from an OpenAPI tool is the other route. It needs a content type that aiohttp happens to parse as JSON before the model gets a short context. With a plain `text/html` reply, the model has to make a second call. Functions (pipes, filters, actions) are off here and would run inside upstream's process.

## Decision

- `sammasak/open-webui`: `main` only fast-forwards from upstream. `homelab` starts at the release tag we run and carries our commits. `PATCHES.md` on `homelab` lists every commit that touches an upstream file. `pkgs/open-webui` fetches one pinned `homelab` rev. Nothing private goes into the fork.
- The plugin system is `extensions/` on `homelab`. Each extension is a standalone package, built here from the same rev, run as its own unit and registered through `homelab.assistant.toolServers`. It imports nothing from `open_webui`, so maps adds **zero** lines to upstream files.
- A loader for backend routers and frontend panels waits until an extension needs something MCP Apps cannot do. The hooks are known: about 2 lines after the last `include_router` in `open_webui/main.py`, and about 3 in a layout using `import.meta.glob`.
- Maps v1 (`extensions/maps`) is an MCP server on loopback port 8099 with three tools:
  - `plan_trip(trip, stops, mode)` geocodes, routes, saves and shows the trip in one call.
  - `search_places(query, near)` shows search results as pins.
  - `get_itinerary(trip)` shows a saved trip.
- Each tool returns a short text for the model. The pins and the simplified route polyline go in `_meta.map` for the iframe only, so one map answer costs one tool call and few tokens.
- Geocoding uses Nominatim and routing uses FOSSGIS OSRM (`routing.openstreetmap.de`, car, bike or foot), as the operators' usage policies allow:
  - each host gets at most one request per second, serialised in-process;
  - every answer is cached in SQLite;
  - the User-Agent is `open-webui-maps/0.1 (+https://github.com/sammasak/open-webui)`, with no person's name or email.
- The browser loads tiles from `tile.openstreetmap.org`, the only resource domain in the app's CSP, and the map shows the attribution. A browser request with no Referer, which is what the opaque-origin iframe sends, got 200 on 28 December. Leaflet 1.9.4 is pinned by hash and inlined into the app, so no CDN is involved.
- Trips are saved by name in `/var/lib/assistant-maps/maps.db`. The only user of the tool is the admin, the owner.
- Egress allowlist: `nominatim.openstreetmap.org:443` and `routing.openstreetmap.de:443`. It lives in the code (`open_webui_maps.osm.EGRESS`), and every request is checked against it, with a test. The unit cannot filter by name: acer's resolver is a LAN address, so an IP deny list would cut DNS.
- The unit runs as a DynamicUser in `assistant-maps.slice` (160M, OOMScoreAdjust 500, expendable). Only root and the assistant user open its port (`modules/homelab/assistant-port.nix`). It has no access grants, so only an admin gets its tools.
- Keyless. If the public services' limits bite, the keyed alternative is an OpenRouteService API key for routing and geocoding. That is the owner's credential, for the one credentials list.

## Consequences

- A sync merges upstream's next tag into `homelab`. It conflicts only in files `PATCHES.md` lists, and today it lists none.
- The three `use_builtin_tools` gates of #2365 are one-line edits at three sites in `middleware.py`. One hook cannot replace them, because forcing `function_calling` to `legacy` changes tool calling too. When they move to the fork, they become one listed commit of about 3 lines.
- Trips are keyed by name, not by chat. Per-chat keys need a `headers` field on tool server connections (`{{CHAT_ID}}` is templated upstream).
- The trip database is not in the SQLite backups. The cache can be rebuilt, and a trip can be re-planned from its chat.
