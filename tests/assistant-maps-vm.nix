{
  acerPkgs,
  seed ? { },
}:
let
  port = 8095;
  idp = "auth.sammasak.dev";
  people = {
    owner = {
      sub = "0b1c5a8e-6f0d-4d47-9a51-1f7a2c3d4e5f";
      email = "owner@sammasak.dev";
      name = "Owner";
      preferred_username = "owner";
      groups = [ "assistant-owners" ];
    };
    stranger = {
      sub = "c4f8a2b6-3d5e-4f70-9182-a3b4c5d6e7f8";
      email = "stranger@example.test";
      name = "Stranger";
      preferred_username = "stranger";
      groups = [ ];
    };
  };
  tls =
    acerPkgs.runCommand "assistant-maps-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
      ''
        mkdir $out
        openssl req -x509 -newkey rsa:2048 -nodes -days 36500 -subj /CN=${idp} \
          -addext subjectAltName=DNS:${idp} -keyout $out/key.pem -out $out/cert.pem
      '';
  issuer = acerPkgs.writers.writePython3 "assistant-vm-idp" {
    libraries = [ acerPkgs.python3Packages.joserfc ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-idp.py);
  signin = acerPkgs.writers.writePython3Bin "assistant-vm-signin" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-vm-signin.py);
  stub = acerPkgs.writers.writePython3 "assistant-maps-vm-model" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-maps-vm-model.py);
  provider = acerPkgs.writers.writePython3 "assistant-maps-vm-provider" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-maps-vm-provider.py);
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-maps-vm";
  globalTimeout = 1800;

  nodes.machine =
    { config, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-maps.nix
        ../modules/core/memory-budget.nix
        seed
      ];
      config = {
        virtualisation = {
          memorySize = 3072;
          cores = 2;
          diskSize = 4096;
        };
        homelab.assistant = {
          enable = true;
          inherit port;
          secretsFile = "/run/assistant-vm.env";
        };
        services.prometheus.exporters.node = {
          enable = true;
          extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
        };
        users.users.probe.isNormalUser = true;
        systemd = {
          tmpfiles.rules = [
            "d /run/node-exporter-textfile 0755 root root -"
            "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-maps-vm\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
          ];
          services = {
            assistant = {
              after = [
                "assistant-vm-idp.service"
                "assistant-maps-vm-model.service"
              ];
              requires = [ "assistant-vm-idp.service" ];
              environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
            };
            assistant-vm-idp = {
              wantedBy = [ "multi-user.target" ];
              serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
            };
            assistant-maps-vm-model = {
              wantedBy = [ "multi-user.target" ];
              serviceConfig = {
                ExecStart = "${stub} ${toString config.sam.fleet.listeners.gateway-api.port} /run/assistant-maps-vm-model/requests.jsonl";
                DynamicUser = true;
                RuntimeDirectory = "assistant-maps-vm-model";
              };
            };
            assistant-maps-vm-provider = {
              wantedBy = [ "multi-user.target" ];
              serviceConfig = {
                ExecStart = "${provider} 9000 /run/assistant-maps-vm-provider/requests.jsonl";
                RuntimeDirectory = "assistant-maps-vm-provider";
              };
            };
          };
        };
        environment.systemPackages = [
          acerPkgs.curl
          signin
        ];
        networking.hosts."127.0.0.1" = [ idp ];
        security.pki.certificateFiles = [ "${tls}/cert.pem" ];
      };
    };

  testScript =
    { nodes, ... }:
    let
      server = nodes.machine.homelab.assistant.toolServers.maps;
      unit = nodes.machine.systemd.services.assistant-maps.serviceConfig;
    in
    ''
      import json
      import math
      import re
      import shlex
      import time
      from itertools import pairwise

      MCP = "${server.url}"
      PORT_WEBUI = ${toString port}
      PORT = int(MCP.split(":")[2].split("/")[0])
      FUNCTIONS = ${builtins.toJSON server.functions}
      EXEC = ${builtins.toJSON unit.ExecStart}
      BASE = EXEC.rsplit(" --local-data ", 1)[0]
      DATA = EXEC.rsplit(" ", 1)[1]
      assert BASE != EXEC and DATA.startswith("/nix/store/"), f"assistant-maps-vm: the unit has no --local-data: {EXEC}"
      OFF = "Maps is not configured: no geocoding provider is set, so no place was looked up and nothing left the server."
      LOG = "/run/assistant-maps-vm-provider/requests.jsonl"
      WEBUI = "http://127.0.0.1:${toString port}"
      ORIGIN = "https://chat.sammasak.dev"
      MODEL_LOG = "/run/assistant-maps-vm-model/requests.jsonl"
      UPPLAND = {"trip": "Uppland", "stops": [{"place": "Stockholm"}, {"place": "Uppsala"}, {"place": "Gävle"}]}


      def rpc(method, params, timeout=60):
          body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
          out = machine.succeed(
              f"curl -sS -m {timeout} -H 'Content-Type: application/json' "
              f"-H 'Accept: application/json, text/event-stream' -H 'MCP-Protocol-Version: 2025-06-18' "
              f"-d {shlex.quote(json.dumps(body))} {MCP}"
          )
          reply = json.loads(out)
          assert "result" in reply, f"assistant-maps-vm: {method} failed: {out}"
          return reply["result"]


      def call(name, args, timeout=60):
          return rpc("tools/call", {"name": name, "arguments": args}, timeout)


      def text(result):
          return result["content"][0]["text"]


      def requests():
          return [json.loads(line) for line in machine.succeed(f"cat {LOG} 2>/dev/null || true").splitlines()]


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -m 300 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{WEBUI}{path}"
          )
          body, _, status = out.rpartition("\n")
          return int(status), body


      def model_posts():
          lines = machine.succeed(f"cat {MODEL_LOG} 2>/dev/null || true").splitlines()
          return [r for r in map(json.loads, lines) if r["method"] == "POST"]


      def ask(token, name, args):
          before = len(model_posts())
          status, body = api("POST", "/api/chat/completions", token, {
              "model": "stub", "stream": False, "tool_ids": ["server:mcp:maps"],
              "params": {"function_calling": "legacy"},
              "messages": [{"role": "user", "content": json.dumps({"tool_calls": [{"name": f"maps_{name}", "parameters": args}]}, ensure_ascii=False)}],
          })
          posts = model_posts()[before:]
          print(f"assistant-maps-vm: chat {name}: {status} {body[:200]}; the model saw {len(posts)} requests")
          assert status == 200 and len(posts) >= 2, f"assistant-maps-vm: the chat calling {name} did not ask for tools, then answer: {status} {body[:300]} {posts}"
          offered = posts[0]["body"]["messages"][0]["content"]
          assert f'"maps_{name}"' in offered, f"assistant-maps-vm: the chat did not offer maps_{name}: {offered[:600]}"
          return json.dumps(posts[-1]["body"], ensure_ascii=False)


      def peak(path):
          return int(machine.succeed(f"cat {path}/memory.peak").strip())


      def restart(args):
          machine.succeed(
              "mkdir -p /run/systemd/system/assistant-maps.service.d && "
              f"printf '[Service]\\nExecStart=\\nExecStart=%s\\n' {shlex.quote(' '.join([BASE, *args]))} "
              "> /run/systemd/system/assistant-maps.service.d/vm.conf && systemctl daemon-reload && systemctl restart assistant-maps.service"
          )
          machine.wait_for_open_port(PORT)


      def providers(url):
          restart(["--geocoder", url, "--router", url])


      def km(a, b):
          p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
          h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
          return 2 * 6371.0088 * math.asin(math.sqrt(h))


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("assistant-maps.service")
      machine.wait_for_unit("assistant-maps-vm-provider.service")
      machine.wait_for_open_port(PORT)
      machine.wait_for_open_port(9000)
      SLICE = "/sys/fs/cgroup" + machine.succeed("systemctl show -P ControlGroup assistant-maps.slice").strip()

      with subtest("the unit runs under its hardening, in its slice, egress denied"):
          out = machine.succeed("systemctl show assistant-maps.service -p DynamicUser -p IPAddressDeny -p IPAddressAllow -p Slice -p OOMScoreAdjust -p MemoryDenyWriteExecute -p ActiveState")
          props = dict(line.split("=", 1) for line in out.strip().splitlines())
          sandbox = {**props, "IPAddressDeny": sorted(props["IPAddressDeny"].split()), "IPAddressAllow": sorted(props["IPAddressAllow"].split())}
          assert sandbox == {"DynamicUser": "yes", "IPAddressDeny": ["0.0.0.0/0", "::/0"], "IPAddressAllow": ["127.0.0.0/8", "::1/128"],
                           "Slice": "assistant-maps.slice", "OOMScoreAdjust": "500", "MemoryDenyWriteExecute": "yes", "ActiveState": "active"}, (
              f"assistant-maps-vm: the unit's sandbox differs: {sandbox}")
          print(f"assistant-maps-vm: slice MemoryMax {machine.succeed('systemctl show -P MemoryMax assistant-maps.slice').strip()}")

      with subtest("only root and the assistant user open the port"):
          listing = shlex.quote(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}))
          probe = f"curl -sSf -m 10 -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d {listing} {MCP}"
          assert "plan_trip" in machine.succeed(probe)
          assert "plan_trip" in machine.succeed(f"runuser -u assistant -- {probe}")
          status, out = machine.execute(f"runuser -u probe -- {probe}")
          assert status != 0 and "plan_trip" not in out, f"assistant-maps-vm: a non-assistant user reached the maps port: {status} {out}"
          print(f"assistant-maps-vm: the probe user's call: rc {status} {out.strip()[:120]}")

      with subtest("as admin through the assistant: plan_trip saves Stockholm, Uppsala, Gävle and get_itinerary returns it"):
          machine.wait_until_succeeds(f"curl -fsS {WEBUI}/health", timeout=900)
          owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT_WEBUI}"))["token"]
          status, body = api("GET", "/api/v1/tools/", owner)
          assert status == 200 and "server:mcp:maps" in [t["id"] for t in json.loads(body)], f"assistant-maps-vm: the admin has no maps tool: {status} {body[:300]}"
          final = ask(owner, "plan_trip", UPPLAND)
          assert all(f"{c}, SE" in final for c in ("Stockholm", "Uppsala", "Gävle")) and "straight line, no road route" in final, (
              f"assistant-maps-vm: the plan_trip result did not reach the model: {final[:800]}")
          saved = text(call("get_itinerary", {"trip": "Uppland"}))
          assert all(f"{c}, SE" in saved for c in ("Stockholm", "Uppsala", "Gävle")), f"assistant-maps-vm: the assistant's plan_trip saved no Uppland trip: {saved}"
          final = ask(owner, "get_itinerary", {"trip": "Uppland"})
          assert all(f"{c}, SE" in final for c in ("Stockholm", "Uppsala", "Gävle")), f"assistant-maps-vm: get_itinerary through the assistant: {final[:800]}"
          assert requests() == [], f"assistant-maps-vm: the assistant's calls sent provider requests: {requests()}"

      with subtest("a role-user account gets no maps tool through the assistant"):
          stranger = json.loads(machine.succeed(f"assistant-vm-signin stranger {PORT_WEBUI}"))["token"]
          status, body = api("GET", "/api/v1/users/", owner)
          uid = next(u["id"] for u in json.loads(body)["users"] if u["email"] == "stranger@example.test")
          status, body = api("POST", f"/api/v1/users/{uid}/update", owner, {"role": "user"})
          assert status == 200 and json.loads(body)["role"] == "user", (status, body)
          status, body = api("GET", "/api/v1/tools/", stranger)
          assert status != 200 or "server:mcp:maps" not in [t["id"] for t in json.loads(body)], f"assistant-maps-vm: a role-user lists the maps tool: {status} {body[:300]}"
          status, body = api("GET", "/api/v1/tools/id/server:mcp:maps/specs", stranger)
          assert status == 404 and "plan_trip" not in body, f"assistant-maps-vm: a role-user reached the maps server: {status} {body[:300]}"
          machine.wait_until_succeeds(f"journalctl -u assistant.service | grep -q 'Access denied to MCP server maps for user {uid}'", timeout=60)
          before = len(model_posts())
          status, body = api("POST", "/api/chat/completions", stranger, {
              "model": "stub", "stream": False, "tool_ids": ["server:mcp:maps"], "params": {"function_calling": "legacy"},
              "messages": [{"role": "user", "content": json.dumps({"tool_calls": [{"name": "maps_get_itinerary", "parameters": {"trip": "Uppland"}}]})}],
          })
          posts = model_posts()[before:]
          seen = json.dumps(posts, ensure_ascii=False)
          offered = [str(p["body"]["messages"][0].get("content", "")) for p in posts if p["body"].get("messages")]
          print(f"assistant-maps-vm: the role-user chat with the maps tool: {status} {body[:200]}")
          assert "Stockholm, SE" not in seen and "Stockholm, SE" not in body and not any(o.startswith("Available Tools:") and "maps_" in o for o in offered), (
              f"assistant-maps-vm: a role-user chat reached the maps tools: {status} {body[:300]} {seen[:600]}")

      with subtest("as on acer, local data: three cities get pins, two straight legs, outlines, and nothing is requested"):
          idle = int(machine.succeed(f"cat {SLICE}/memory.current").strip())
          tools = rpc("tools/list", {})["tools"]
          assert sorted(t["name"] for t in tools) == sorted(FUNCTIONS), f"assistant-maps-vm: tools {tools}"
          trip = call("plan_trip", UPPLAND)
          shown = trip["_meta"]["map"]
          assert [(p["n"], p["name"]) for p in shown["pins"]] == [(1, "Stockholm"), (2, "Uppsala"), (3, "Gävle")], f"assistant-maps-vm: pins {trip}"
          assert "straight line, no road route" in text(trip) and " min" not in text(trip), f"assistant-maps-vm: the legs read as a route: {text(trip)}"
          assert shown["legend"] == "Lines: straight line, no road route" and shown["route"], f"assistant-maps-vm: map {shown}"
          legs = [float(d) for d in re.findall(r"\d->\d ([0-9.]+) km", text(trip))]
          hand = [km(a, b) for a, b in pairwise(shown["pins"])]
          assert len(legs) == 2 and all(abs(leg - h) <= h / 100 for leg, h in zip(legs, hand)), f"assistant-maps-vm: legs {legs} against {hand}"
          saved = text(call("get_itinerary", {"trip": "Uppland"}))
          assert all(f"{c}, SE" in saved for c in ("Stockholm", "Uppsala", "Gävle")), f"assistant-maps-vm: get_itinerary {saved}"
          assert "Uppland" in text(call("get_itinerary", {})), "assistant-maps-vm: the local trip was not listed"
          assert text(call("search_places", {"query": "Uppsala"})).startswith("1. Uppsala, SE"), "assistant-maps-vm: search_places Uppsala"
          missing = call("plan_trip", {"trip": "Nowhere", "stops": [{"place": "Stockholm"}, {"place": "Synthetic Nowhere"}]})
          assert "NOT FOUND" in text(missing) and len(missing["_meta"]["map"]["pins"]) == 1, f"assistant-maps-vm: unknown place {missing}"
          app = rpc("resources/read", {"uri": "ui://maps/map.html"})["contents"][0]
          assert '"FeatureCollection"' in app["text"] and "GeoNames, CC BY 4.0" in app["text"] and 'const tiles = "";' in app["text"], (
              "assistant-maps-vm: the map app lacks its outlines or attribution, or names tiles")
          assert len(app["text"].encode()) <= 5_000_000, "assistant-maps-vm: the map app is over 5 MB"
          assert not app.get("_meta", {}).get("ui", {}).get("csp", {}).get("resourceDomains"), f"assistant-maps-vm: the app's CSP admits a domain: {app.get('_meta')}"
          assert requests() == [], f"assistant-maps-vm: the local server sent requests: {requests()}"
          local = peak(SLICE + "/assistant-maps.service")
          print(f"assistant-maps-vm: LOCAL legs {legs} km, hand {[round(h, 2) for h in hand]} km; page {len(app['text'].encode())} bytes")
          print(f"assistant-maps-vm: LOCAL data {machine.succeed(f'stat -c %n:%s {DATA}/places.db {DATA}/countries.geojson').strip()}")
          print(f"assistant-maps-vm: LOCAL idle memory.current {idle} bytes; service peak after the local calls {local} bytes ({local / 1048576:.1f} MiB)")

      with subtest("with no local data flag: both searches answer not configured, nothing is requested, no tiles"):
          restart([])
          trip = call("plan_trip", {"trip": "Synthetic", "stops": [{"place": "Synthetic Square"}, {"place": "Synthetic Harbour"}]})
          assert text(trip) == OFF and trip["_meta"]["map"]["pins"] == [], f"assistant-maps-vm: plan_trip off: {trip}"
          found = call("search_places", {"query": "Synthetic Square"})
          assert text(found) == OFF, f"assistant-maps-vm: search_places off: {found}"
          saved = text(call("get_itinerary", {}))
          assert sorted(saved.removeprefix("Saved trips: ").split(", ")) == ["Nowhere", "Uppland"], f"assistant-maps-vm: the trips did not survive a restart: {saved}"
          app = rpc("resources/read", {"uri": "ui://maps/map.html"})["contents"][0]
          assert 'const tiles = "";' in app["text"] and "openstreetmap.org/" not in app["text"], "assistant-maps-vm: the map app names a tile host"
          assert not app.get("_meta", {}).get("ui", {}).get("csp", {}).get("resourceDomains"), f"assistant-maps-vm: the app's CSP admits a domain: {app.get('_meta')}"
          assert requests() == [], f"assistant-maps-vm: the off server sent requests: {requests()}"
          print(f"assistant-maps-vm: service peak after the off calls {peak(SLICE + '/assistant-maps.service')} bytes")

      with subtest("a provider off the loopback is denied by the kernel, not only by the code"):
          lan = machine.succeed("ip -4 -o addr show eth1 | awk '{print $4}' | cut -d/ -f1").strip()
          providers(f"http://{lan}:9000")
          machine.succeed(f"curl -sf -m 5 'http://{lan}:9000/search?q=probe' > /dev/null")
          before = len(requests())
          body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_places", "arguments": {"query": "Synthetic Square"}}}
          out = machine.succeed(f"curl -sS -m 60 -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d {shlex.quote(json.dumps(body))} {MCP}")
          assert "Synthetic Square, Testland" not in out, f"assistant-maps-vm: a LAN provider answered through the deny: {out}"
          assert len(requests()) == before, f"assistant-maps-vm: the LAN provider was reached: {requests()[before:]}"
          print(f"assistant-maps-vm: LAN provider call result: {out[:300]}")

      with subtest("stubbed loopback providers: plan_trip from the stub, a router 400 keeps the trip"):
          providers("http://127.0.0.1:9000")
          trip = call("plan_trip", {"trip": "Synthetic", "stops": [{"place": "Synthetic Square"}, {"place": "Synthetic Harbour", "day": 2}]})
          assert "Synthetic Harbour, Testland" in text(trip) and "Route: 3.0 km, 10 min" in text(trip), f"assistant-maps-vm: plan_trip: {trip}"
          assert [p["n"] for p in trip["_meta"]["map"]["pins"]] == [1, 2] and trip["_meta"]["map"]["route"] == "_p~iF~ps|U_ulLnnqC"
          island = call("plan_trip", {"trip": "Island", "stops": [{"place": "Synthetic Square"}, {"place": "Synthetic Island"}]})
          assert "No route: 127.0.0.1 answered 400 NoRoute" in text(island) and len(island["_meta"]["map"]["pins"]) == 2, (
              f"assistant-maps-vm: a router 400 dropped the trip: {island}")
          assert "Island" in text(call("get_itinerary", {})), "assistant-maps-vm: the trip with a router 400 was not saved"
          agents = {r["agent"] for r in requests()[before:]}
          assert agents == {"open-webui-maps/0.1 (+https://github.com/sammasak/open-webui)"}, agents

      with subtest("clients that give up while waiting on the 1 s spacing do not wedge later calls"):
          searched = len([r for r in requests() if r["path"] == "/search"])
          for i in range(4):
              body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_places", "arguments": {"query": f"Synthetic Waiter {i}"}}}
              machine.execute(f"curl -s -m 1.2 -o /dev/null -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d {shlex.quote(json.dumps(body))} {MCP} &")
          machine.sleep(6)
          waited = len([r for r in requests() if r["path"] == "/search"])
          start = time.monotonic()
          later = call("search_places", {"query": "Synthetic Harbour", "limit": 3}, timeout=20)
          print(f"assistant-maps-vm: {waited - searched} of 4 abandoned waiters reached the provider; a later uncached call answered in {time.monotonic() - start:.1f} s")
          assert text(later).startswith("1. Synthetic Harbour"), f"assistant-maps-vm: later call: {later}"
          assert len([r for r in requests() if r["path"] == "/search"]) == waited + 1, "assistant-maps-vm: the later call did not reach the provider"

      with subtest("memory"):
          service = peak(SLICE + "/assistant-maps.service")
          print(f"assistant-maps-vm: MEMORY idle current {idle} bytes; local service peak {local} bytes; service peak after stubbed plan_trip {service} bytes ({service / 1048576:.1f} MiB); slice peak {peak(SLICE)} bytes")
          cap = int(machine.succeed("systemctl show -P MemoryMax assistant-maps.slice").strip())
          assert peak(SLICE) <= cap * 9 // 10, f"assistant-maps-vm: the slice peak {peak(SLICE)} is over 90% of its cap {cap}"
    '';
}
