{
  acerPkgs,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  provider = acerPkgs.writers.writePython3 "assistant-maps-vm-provider" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-maps-vm-provider.py);
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-maps-vm";
  globalTimeout = 900;

  nodes.machine = {
    imports = [
      ../modules/core/fleet.nix
      ../modules/homelab/assistant.nix
      ../modules/homelab/assistant-maps.nix
      ../modules/core/memory-budget.nix
      seed
    ];
    config = {
      virtualisation = {
        memorySize = 2048;
        cores = 2;
      };
      homelab.assistant = {
        enable = true;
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
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-maps-vm\\n"
        ];
        services = {
          assistant.wantedBy = lib.mkForce [ ];
          assistant-maps-vm-provider = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${provider} 9000 /run/assistant-maps-vm-provider/requests.jsonl";
              RuntimeDirectory = "assistant-maps-vm-provider";
            };
          };
        };
      };
      environment.systemPackages = [ acerPkgs.curl ];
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
      PORT = int(MCP.split(":")[2].split("/")[0])
      FUNCTIONS = ${builtins.toJSON server.functions}
      EXEC = ${builtins.toJSON unit.ExecStart}
      BASE = EXEC.rsplit(" --local-data ", 1)[0]
      DATA = EXEC.rsplit(" ", 1)[1]
      assert BASE != EXEC and DATA.startswith("/nix/store/"), f"assistant-maps-vm: the unit has no --local-data: {EXEC}"
      OFF = "Maps is not configured: no geocoding provider is set, so no place was looked up and nothing left the server."
      LOG = "/run/assistant-maps-vm-provider/requests.jsonl"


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

      with subtest("as on acer, local data: three cities get pins, two straight legs, outlines, and nothing is requested"):
          idle = int(machine.succeed(f"cat {SLICE}/memory.current").strip())
          tools = rpc("tools/list", {})["tools"]
          assert sorted(t["name"] for t in tools) == sorted(FUNCTIONS), f"assistant-maps-vm: tools {tools}"
          trip = call("plan_trip", {"trip": "Uppland", "stops": [{"place": "Stockholm"}, {"place": "Uppsala"}, {"place": "Gävle"}]})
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
