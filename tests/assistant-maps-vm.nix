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
      import shlex
      import time

      MCP = "${server.url}"
      PORT = int(MCP.split(":")[2].split("/")[0])
      FUNCTIONS = ${builtins.toJSON server.functions}
      EXEC = ${builtins.toJSON unit.ExecStart}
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


      def providers(url):
          machine.succeed(
              "mkdir -p /run/systemd/system/assistant-maps.service.d && "
              f"printf '[Service]\\nExecStart=\\nExecStart=%s --geocoder %s --router %s\\n' {shlex.quote(EXEC)} {url} {url} "
              "> /run/systemd/system/assistant-maps.service.d/vm.conf && systemctl daemon-reload && systemctl restart assistant-maps.service"
          )
          machine.wait_for_open_port(PORT)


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

      with subtest("as on acer: the tools are listed, both searches answer not configured, nothing is requested, no tiles"):
          idle = int(machine.succeed(f"cat {SLICE}/memory.current").strip())
          tools = rpc("tools/list", {})["tools"]
          assert sorted(t["name"] for t in tools) == sorted(FUNCTIONS), f"assistant-maps-vm: tools {tools}"
          trip = call("plan_trip", {"trip": "Synthetic", "stops": [{"place": "Synthetic Square"}, {"place": "Synthetic Harbour"}]})
          assert text(trip) == OFF and trip["_meta"]["map"]["pins"] == [], f"assistant-maps-vm: plan_trip off: {trip}"
          found = call("search_places", {"query": "Synthetic Square"})
          assert text(found) == OFF, f"assistant-maps-vm: search_places off: {found}"
          assert text(call("get_itinerary", {})) == "Saved trips: none"
          app = rpc("resources/read", {"uri": "ui://maps/map.html"})["contents"][0]
          assert 'const tiles = "";' in app["text"] and "openstreetmap.org/" not in app["text"], "assistant-maps-vm: the map app names a tile host"
          assert not app.get("_meta", {}).get("ui", {}).get("csp", {}).get("resourceDomains"), f"assistant-maps-vm: the app's CSP admits a domain: {app.get('_meta')}"
          assert requests() == [], f"assistant-maps-vm: the off server sent requests: {requests()}"
          print(f"assistant-maps-vm: idle memory.current {idle} bytes, service peak after the off calls {peak(SLICE + '/assistant-maps.service')} bytes")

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
          print(f"assistant-maps-vm: MEMORY idle current {idle} bytes; service peak after stubbed plan_trip {service} bytes ({service / 1048576:.1f} MiB); slice peak {peak(SLICE)} bytes")
    '';
}
