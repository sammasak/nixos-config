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
  };
  dummy = "github_pat_assistantgithubvmdummy0000000000";
  tls =
    acerPkgs.runCommand "assistant-github-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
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
  gateway = acerPkgs.writers.writePython3 "assistant-github-vm-gateway" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-github-vm-gateway.py);
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-github-vm";
  globalTimeout = 1800;

  nodes.machine =
    { config, pkgs, ... }:
    let
      fixture = builtins.toJSON {
        mcpServers.github = {
          command = pkgs.lib.getExe pkgs.github-mcp-server;
          inherit (config.homelab.assistant.github) args;
          env.GITHUB_PERSONAL_ACCESS_TOKEN = dummy;
        };
      };
    in
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-github.nix
        ../modules/core/memory-budget.nix
        seed
      ];
      virtualisation = {
        memorySize = 3072;
        cores = 2;
        diskSize = 4096;
      };
      services.prometheus.exporters.node = {
        enable = true;
        extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
      };
      users.users.visitor.isNormalUser = true;
      systemd = {
        tmpfiles.rules = [
          "d /run/node-exporter-textfile 0755 root root -"
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
          "f /run/assistant-github.json 0400 root root - ${fixture}"
        ];
        services = {
          assistant = {
            after = [
              "assistant-vm-idp.service"
              "assistant-github-vm-gateway.service"
            ];
            requires = [ "assistant-vm-idp.service" ];
            environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
          };
          assistant-vm-idp = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${pkgs.writeText "people.json" (builtins.toJSON people)}";
          };
          assistant-github-vm-gateway = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${gateway} ${toString config.sam.fleet.listeners.gateway-api.port} /run/assistant-github-vm-gateway/requests.jsonl";
              RuntimeDirectory = "assistant-github-vm-gateway";
            };
          };
        };
      };
      homelab.assistant = {
        enable = true;
        inherit port;
        secretsFile = "/run/assistant-vm.env";
        github.configFile = "/run/assistant-github.json";
      };
      environment.systemPackages = [
        pkgs.jq
        signin
      ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };

  testScript =
    { nodes, ... }:
    let
      gh = nodes.machine.homelab.assistant.toolServers.github;
    in
    ''
      import json
      import re
      import shlex

      PORT = ${toString port}
      BASE = f"http://127.0.0.1:{PORT}"
      ORIGIN = "https://chat.sammasak.dev"
      MCP = "${gh.url}"
      GH_PORT = int(MCP.split(":")[2].split("/")[0])
      FUNCTIONS = ${builtins.toJSON gh.functions}
      DUMMY = "${dummy}"
      WRITE = re.compile(r"(^|_)(create|update|merge|delete|push|add|write|edit|assign|submit|fork|remove|dismiss|lock|unlock|close|reopen|set|star|unstar|mark|run|rerun|cancel|resolve)(_|$)")


      def show(unit, *props):
          out = machine.succeed(f"systemctl show {unit} " + " ".join(f"-p {p}" for p in props))
          return dict(line.split("=", 1) for line in out.strip().splitlines())


      def rpc(sid, body):
          head = f"-H 'Mcp-Session-Id: {sid}' -H 'MCP-Protocol-Version: 2025-06-18' " if sid else ""
          out = machine.succeed(
              f"curl -sS -m 60 -D /tmp/rpc.headers -H 'Content-Type: application/json' "
              f"-H 'Accept: application/json, text/event-stream' {head}-d {shlex.quote(json.dumps(body))} {MCP}"
          )
          return json.loads(out) if out.strip() else None


      def session():
          rpc(None, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
              "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "assistant-github-vm", "version": "1"}}})
          headers = machine.succeed("cat /tmp/rpc.headers")
          found = re.search(r"(?im)^mcp-session-id:\s*(\S+)", headers)
          assert found, f"assistant-github-vm: no MCP session id in {headers}"
          sid = found.group(1)
          rpc(sid, {"jsonrpc": "2.0", "method": "notifications/initialized"})
          return sid


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -m 300 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def chat(owner):
          status, text = api("POST", "/api/chat/completions", owner, {
              "model": "fake", "stream": False, "tool_ids": ["server:mcp:github"],
              "messages": [{"role": "user", "content": "hello"}]})
          assert status == 200, f"assistant-github-vm: plain chat failed: {status} {text}"
          reply = json.loads(text)["choices"][0]["message"]["content"]
          assert reply == "assistant-github-vm-reply", f"assistant-github-vm: plain chat failed: {text}"


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("assistant-github.service")
      machine.wait_for_open_port(GH_PORT)

      with subtest("the server listens on loopback only, as a dynamic user, with the token out of every environment"):
          listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{GH_PORT}'").strip().splitlines()]
          assert listen == [f"127.0.0.1:{GH_PORT}"], f"assistant-github-vm: not on loopback only: {listen}"
          unit = show("assistant-github.service", "DynamicUser", "Environment", "IPAddressDeny", "IPAddressAllow", "LoadCredential", "Slice", "OOMScoreAdjust")
          assert unit["DynamicUser"] == "yes", unit
          assert not [e for e in unit["Environment"].split() if "GITHUB" in e or "TOKEN" in e or "github_pat_" in e], unit
          assert unit["Slice"] == "assistant-github.slice" and unit["OOMScoreAdjust"] == "500", unit
          assert "192.168.0.0/16" in unit["IPAddressDeny"] and "10.0.0.0/8" in unit["IPAddressDeny"], unit
          assert "127.0.0.0/8" in unit["IPAddressAllow"], unit
          cred = machine.succeed("systemctl cat assistant-github.service | grep '^LoadCredential='").strip()
          assert cred == "LoadCredential=servers:/run/assistant-github.json", f"assistant-github-vm: the config is not the unit's credential: {cred}"
          machine.fail("runuser -u assistant -- cat /run/assistant-github.json")
          machine.fail("runuser -u assistant -- ls /run/credentials/assistant-github.service")
          machine.wait_for_unit("assistant.service")
          pid = show("assistant.service", "MainPID")["MainPID"]
          environ = machine.succeed(f"tr '\\0' '\\n' < /proc/{pid}/environ")
          assert DUMMY not in environ and DUMMY not in show("assistant.service", "Environment")["Environment"], (
              "assistant-github-vm: the token reached assistant.service's environment")
          proxy = show("assistant-github.service", "MainPID")["MainPID"]
          assert DUMMY not in machine.succeed(f"tr '\\0' '\\n' < /proc/{proxy}/environ"), (
              "assistant-github-vm: the token is in mcp-proxy's own environment")

      with subtest("only root and the assistant user open the port"):
          status, out = machine.execute(f"runuser -u visitor -- curl -sS -m 10 http://127.0.0.1:{GH_PORT}/status 2>&1")
          assert status == 7, f"assistant-github-vm: a local user reached the port: {status} {out}"
          machine.succeed(f"runuser -u assistant -- curl -fsS -m 10 http://127.0.0.1:{GH_PORT}/status")
          machine.succeed(f"curl -fsS -m 10 http://127.0.0.1:{GH_PORT}/status")

      with subtest("the server lists read-only tools only, and a call with a dead token is an error, not a crash"):
          sid = session()
          tools = rpc(sid, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
          names = sorted(t["name"] for t in tools)
          writes = sorted(t["name"] for t in tools if WRITE.search(t["name"]) or not t.get("annotations", {}).get("readOnlyHint"))
          assert writes == [], f"assistant-github-vm: a write tool is served: {writes}"
          assert set(FUNCTIONS) <= set(names), f"assistant-github-vm: a filtered function is not served: {FUNCTIONS} {names}"
          sent = [{"name": t["name"], "description": t.get("description"), "parameters": t.get("inputSchema")} for t in tools if t["name"] in FUNCTIONS]
          print(f"assistant-github-vm: {len(names)} tools served, {len(sent)} sent to the model, {len(json.dumps(sent))} schema characters: {names}")
          called = rpc(sid, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
              "name": "list_issues", "arguments": {"owner": "sammasak", "repo": "nixos-config"}}})
          assert called.get("error") or called["result"].get("isError"), f"assistant-github-vm: an offline call did not fail: {called}"
          machine.succeed(f"curl -fsS -m 10 http://127.0.0.1:{GH_PORT}/status")

      with subtest("the owner's chats carry the connection, and plain chat survives the server stopping"):
          machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
          status, text = api("GET", "/api/v1/configs/models/defaults", owner)
          assert "toolIds" not in json.loads(text)["DEFAULT_MODEL_METADATA"], f"assistant-github-vm: a tool server is preselected for every chat: {text}"
          status, text = api("GET", "/api/v1/tools/", owner)
          assert status == 200 and "server:mcp:github" in [t["id"] for t in json.loads(text)], f"assistant-github-vm: the owner has no github tool: {status} {text}"
          gateway_log = "/run/assistant-github-vm-gateway/requests.jsonl"
          machine.succeed(f"touch {gateway_log}")
          before = len(machine.succeed(f"cat {gateway_log}").splitlines())
          chat(owner)
          sent = [json.loads(line) for line in machine.succeed(f"cat {gateway_log}").splitlines()[before:]]
          assert len(sent) == 1 and sent[0]["tools"], (
              f"assistant-github-vm: a chat with a tool server selected is not one model request carrying its tools: {sent}")
          print(f"PASS: one model request with {len(sent[0]['tools'])} tools: {sent[0]['tools']}")
          print("MEASURED: assistant-github-vm memory", show("assistant-github.slice", "MemoryMax", "MemoryPeak"), show("assistant-github.service", "OOMScoreAdjust"), show("assistant.service", "MemoryMax", "MemoryPeak"))
          machine.succeed("systemctl stop assistant-github.service")
          since = machine.succeed("date +%s").strip()
          chat(owner)
          machine.wait_until_succeeds(f"journalctl -u assistant.service --since @{since} | grep -q \"Failed to connect to MCP server 'github'\"", timeout=60)
          print("assistant-github-vm: gateway requests", machine.succeed("cat /run/assistant-github-vm-gateway/requests.jsonl"))
          machine.succeed("systemctl start assistant-github.service")
          machine.wait_for_open_port(GH_PORT)
    '';
}
