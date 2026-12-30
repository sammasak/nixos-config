{
  acerPkgs,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  addresses = {
    acer-swift = "192.168.10.110";
    black-pi = "192.168.10.137";
  };
  node = name: extra: {
    imports = [
      ../modules/core/fleet.nix
      extra
    ];
    networking = {
      hostName = name;
      interfaces.eth1.ipv4.addresses = lib.mkForce [
        {
          address = addresses.${name};
          prefixLength = 24;
        }
      ];
    };
  };
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-prometheus-vm";
  globalTimeout = 900;

  nodes = {
    acer = node "acer-swift" {
      imports = [
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-fleet.nix
        ../modules/homelab/assistant-prometheus.nix
        ../modules/homelab/fleet-status.nix
        ../modules/core/memory-budget.nix
        seed
      ];
      services.openssh.enable = true;
      programs.ssh.knownHosts.acer-swift = {
        hostNames = [ addresses.acer-swift ];
        publicKey = (import "${acerPkgs.path}/nixos/tests/ssh-keys.nix" acerPkgs).snakeOilEd25519PublicKey;
      };
      services.prometheus.exporters.node = {
        enable = true;
        extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
      };
      systemd.tmpfiles.rules = [
        "d /run/node-exporter-textfile 0755 root root -"
        "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=x\\nOAUTH_CLIENT_SECRET=x\\n"
      ];
      homelab.assistant = {
        enable = true;
        secretsFile = "/run/assistant-vm.env";
      };
      systemd.services.assistant.serviceConfig.ExecStart =
        lib.mkForce "${lib.getExe acerPkgs.python3} -m http.server --bind 127.0.0.1 --directory /var/lib/assistant 8095";
      environment.systemPackages = [ acerPkgs.curl ];
    };
    blackpi = node "black-pi" {
      services.prometheus = {
        enable = true;
        port = 9090;
        extraFlags = [
          "--web.enable-remote-write-receiver"
          "--web.enable-otlp-receiver"
        ];
        globalConfig.scrape_interval = "1s";
        scrapeConfigs = [
          {
            job_name = "prometheus";
            static_configs = [ { targets = [ "127.0.0.1:9090" ]; } ];
          }
        ];
      };
      networking.firewall.allowedTCPPorts = [ 9090 ];
    };
  };

  testScript =
    { nodes, ... }:
    ''
      import json
      import urllib.parse

      URL = "http://127.0.0.1:${toString nodes.acer.homelab.assistant.fleet.port}/hooks"
      PROM = "http://127.0.0.1:9090/api/v1"


      def tool(path, method="GET"):
          status, out = acer.execute(
              f"runuser -u assistant -- curl -sS -m30 -X {method} -o /tmp/body -w '%{{http_code}}' '{URL}/{path}'; cat /tmp/body"
          )
          return out[:3], out[3:]


      def q(**params):
          return urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


      start_all()
      blackpi.wait_for_unit("prometheus.service")
      blackpi.wait_until_succeeds(f"curl -sf '{PROM}/query?query=up' | grep -q '\"1\"'", timeout=120)
      blackpi.wait_until_succeeds(f"curl -sf '{PROM}/query?{q(query='(up)[15m:1m]')}' | grep -q values", timeout=120)
      acer.wait_for_unit("webhook.service")
      acer.wait_for_unit("assistant-port-firewall.service")

      with subtest("an instant query answers what Prometheus answers"):
          query = 'prometheus_build_info{job="prometheus"}'
          code, out = tool("prometheus-query?" + q(query=query))
          got = json.loads(out)
          want = json.loads(blackpi.succeed(f"curl -sf '{PROM}/query?{q(query=query)}'"))
          assert code == "200" and got["status"] == "success", f"assistant-prometheus-vm: an instant query failed: {code} {out[:400]}"
          assert [r["metric"] for r in got["data"]["result"]] == [r["metric"] for r in want["data"]["result"]], (
              f"assistant-prometheus-vm: the tool's answer differs from Prometheus: {got} {want}")
          print(f"PASS: prometheus_query answered {got['data']['result'][0]['metric']['version']}, as Prometheus does")

      with subtest("a rate over a range selector up to 1h answers"):
          for selector in ("1h", "30m", "59m", "5m", "90s"):
              code, out = tool("prometheus-query?" + q(query=f"rate(prometheus_http_requests_total[{selector}])"))
              assert code == "200" and json.loads(out)["status"] == "success", f"assistant-prometheus-vm: a {selector} rate was refused: {code} {out[:200]}"
          print("PASS: rate(...) over [1h], [30m], [59m], [5m] and [90s] answers")

      with subtest("a range query answers a matrix ending now"):
          code, out = tool("prometheus-range?" + q(query="up", range="15m", step="1m"))
          got = json.loads(out)
          assert code == "200" and got["data"]["resultType"] == "matrix" and got["data"]["result"][0]["values"], (
              f"assistant-prometheus-vm: a range query failed: {code} {out[:400]}")
          print(f"PASS: prometheus_range answered {len(got['data']['result'][0]['values'])} points")

      with subtest("the series count is bounded"):
          code, out = tool("prometheus-query?" + q(query='{__name__=~".+"}'))
          got = json.loads(out)
          total = len(json.loads(blackpi.succeed(f"curl -sf '{PROM}/query?{q(query='{__name__=~\".+\"}')}'"))["data"]["result"])
          assert code == "200" and len(got["data"]["result"]) <= 100 < total, (
              f"assistant-prometheus-vm: a query answered more than 100 series: {len(got['data']['result'])} of {total}")
          print(f"PASS: {len(got['data']['result'])} of {total} series returned")

      with subtest("the result size is bounded"):
          pad = "x" * 900
          code, out = tool("prometheus-query?" + q(query=f'label_replace({{__name__=~".+"}}, "pad", "{pad}", "", "")'))
          assert code == "500" and len(out) < 65536 + 1024, (
              f"assistant-prometheus-vm: a large answer was not cut at 64 KiB: {code} {len(out)} {out[-300:]}")
          print(f"PASS: a large answer stopped at {len(out)} bytes with {code}")

      with subtest("a range, step or query outside the bounds is refused"):
          for params in (dict(query="up)[15d:1s] or (up", range="1h", step="1m"), dict(query="up", range="48h", step="1m"), dict(query="up", range="1h", step="1s"),
                         dict(query="up", range="1h"), dict(range="1h", step="1m")):
              code, out = tool("prometheus-range?" + q(**params))
              assert code == "400" and "status" not in out, f"assistant-prometheus-vm: a range over the bound answered: {params} {code} {out[:200]}"
          for params in (dict(query="x" * 1001), dict(), dict(query="up[15d:1s]"), dict(query="rate(up[2h])"), dict(query="rate(up[60m])"), dict(query="rate(up[99m])"), dict(query="rate(up[0m])"), dict(query="up[5m:]")):
              code, out = tool("prometheus-query?" + q(**params))
              assert code == "400" and "status" not in out, f"assistant-prometheus-vm: a query over the bound answered: {params} {code} {out[:200]}"
          print("PASS: a 48h range, a 1s step, a missing step or query, a 1001-character query, a subquery, an escaped range and a range selector over 1h are each refused with 400")

      with subtest("a write or admin path through the tool is refused"):
          for method, hook in (("POST", "prometheus-query"), ("POST", "prometheus-range"), ("PUT", "prometheus-query"), ("DELETE", "prometheus-range")):
              code, out = tool(f"{hook}?" + q(query="up", range="1h", step="1m"), method=method)
              assert code != "200" and "status" not in out, f"assistant-prometheus-vm: {method} answered: {code} {out[:200]}"
          for path in ("api/v1/admin/tsdb/delete_series?match[]=up", "api/v1/write", "api/v1/otlp/v1/metrics",
                       "admin", "prometheus-query/../api/v1/admin/tsdb/snapshot"):
              code, out = tool(path, method="POST")
              assert code in ("404", "405") and "status" not in out, f"assistant-prometheus-vm: {path} answered: {code} {out[:200]}"
              code, out = tool(path)
              assert code in ("400", "404") and "status" not in out, f"assistant-prometheus-vm: {path} answered: {code} {out[:200]}"
          series = json.loads(blackpi.succeed(f"curl -sf '{PROM}/query?query=count(up)'"))["data"]["result"][0]["value"][1]
          assert series == "1", f"assistant-prometheus-vm: a series went missing: {series}"
          print("PASS: POST, PUT and DELETE, and the admin, write and OTLP paths are each refused and every series is still there")

      with subtest("a stopped Prometheus answers an error within the timeout"):
          blackpi.succeed("systemctl stop prometheus.service")
          code, out = tool("prometheus-query?" + q(query="up"))
          assert code != "200" and "curl:" in out, f"assistant-prometheus-vm: a stopped Prometheus answered: {code} {out[:200]}"
          print(f"PASS: a stopped Prometheus answered {code} {out.strip()[:120]!r}")
    '';
}
