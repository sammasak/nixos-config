{
  acerPkgs,
  notes,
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
    acerPkgs.runCommand "assistant-notes-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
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
  name = "assistant-notes-vm";
  globalTimeout = 1800;

  nodes.machine =
    { config, pkgs, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-notes-server.nix
        ../modules/core/memory-budget.nix
        seed
      ];
      options.homelab.assistant.notes.directory = acerPkgs.lib.mkOption {
        type = acerPkgs.lib.types.package;
        default = notes;
        readOnly = true;
        description = "acer's notes directory, declared here as modules/homelab/assistant-notes.nix declares it on every host.";
      };
      config = {
        virtualisation = {
          memorySize = 3072;
          cores = 2;
          diskSize = 4096;
        };
        services.prometheus.exporters.node = {
          enable = true;
          extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
        };
        users.users.lukas.isNormalUser = true;
        systemd = {
          tmpfiles.rules = [
            "d /run/node-exporter-textfile 0755 root root -"
            "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
          ];
          services = {
            assistant = {
              after = [
                "assistant-vm-idp.service"
                "assistant-notes-vm-gateway.service"
              ];
              requires = [ "assistant-vm-idp.service" ];
              environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
            };
            assistant-vm-idp = {
              wantedBy = [ "multi-user.target" ];
              serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${pkgs.writeText "people.json" (builtins.toJSON people)}";
            };
            assistant-notes-vm-gateway = {
              wantedBy = [ "multi-user.target" ];
              serviceConfig = {
                ExecStart = "${gateway} ${toString config.sam.fleet.listeners.gateway-api.port} /run/assistant-notes-vm-gateway/requests.jsonl";
                RuntimeDirectory = "assistant-notes-vm-gateway";
              };
            };
          };
        };
        homelab.assistant = {
          enable = true;
          inherit port;
          secretsFile = "/run/assistant-vm.env";
        };
        environment.systemPackages = [
          signin
          pkgs.nftables
        ];
        networking.hosts."127.0.0.1" = [ idp ];
        security.pki.certificateFiles = [ "${tls}/cert.pem" ];
      };
    };

  testScript =
    { nodes, ... }:
    let
      server = nodes.machine.homelab.assistant.toolServers.notes;
    in
    ''
      import json
      import re
      import shlex

      PORT = ${toString port}
      BASE = f"http://127.0.0.1:{PORT}"
      ORIGIN = "https://chat.sammasak.dev"
      MCP = "${server.url}"
      NOTES_PORT = int(MCP.split(":")[2].split("/")[0])
      NOTES = "${notes}"
      FUNCTIONS = ${builtins.toJSON server.functions}
      WRITES = ["write_file", "edit_file", "move_file", "create_directory", "copy_file", "append_file"]
      ADR = f"{NOTES}/nixos-config/docs/adr/0102-authentik-opt-in-remember-me.md"


      def show(unit, *props):
          out = machine.succeed(f"systemctl show {unit} " + " ".join(f"-p {p}" for p in props))
          return dict(line.split("=", 1) for line in out.strip().splitlines())


      def rpc(sid, body):
          head = f"-H 'Mcp-Session-Id: {sid}' -H 'MCP-Protocol-Version: 2025-06-18' " if sid else ""
          out = machine.succeed(
              f"curl -sS -m 60 -D /tmp/rpc.headers -H 'Content-Type: application/json' "
              f"-H 'Accept: application/json, text/event-stream' {head}-d {shlex.quote(json.dumps(body))} {MCP}"
          )
          if out.startswith("event:") or "\ndata:" in out or out.startswith("data:"):
              out = "\n".join(line[5:] for line in out.splitlines() if line.startswith("data:"))
          return json.loads(out) if out.strip() else None


      def session():
          rpc(None, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
              "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "assistant-notes-vm", "version": "1"}}})
          found = re.search(r"(?im)^mcp-session-id:\s*(\S+)", machine.succeed("cat /tmp/rpc.headers"))
          sid = found.group(1) if found else None
          rpc(sid, {"jsonrpc": "2.0", "method": "notifications/initialized"})
          return sid


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -m 300 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def chat(token):
          return api("POST", "/api/chat/completions", token, {
              "model": "fake", "stream": False, "tool_ids": ["server:mcp:notes"],
              "messages": [{"role": "user", "content": "hello"}]})


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("assistant-notes.service")
      machine.wait_for_open_port(NOTES_PORT)

      with subtest("acceptance 3: dynamic user, loopback egress only, port for root and assistant only"):
          unit = show("assistant-notes.service", "DynamicUser", "IPAddressDeny", "IPAddressAllow", "Slice", "OOMScoreAdjust")
          sandbox = {**unit, "IPAddressDeny": sorted(unit["IPAddressDeny"].split()), "IPAddressAllow": sorted(unit["IPAddressAllow"].split())}
          assert sandbox == {"DynamicUser": "yes", "IPAddressDeny": ["0.0.0.0/0", "::/0"], "IPAddressAllow": ["127.0.0.0/8", "::1/128"], "Slice": "assistant-notes.slice", "OOMScoreAdjust": "500"}, (
              f"assistant-notes-vm: the unit's sandbox differs: {unit}")
          listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{NOTES_PORT}'").strip().splitlines()]
          assert listen == [f"127.0.0.1:{NOTES_PORT}"], f"assistant-notes-vm: not on loopback only: {listen}"
          print(machine.succeed("nft list table inet assistant-port"))
          status, out = machine.execute(f"runuser -u lukas -- curl -sS -m 10 {MCP} 2>&1")
          assert status == 7, f"assistant-notes-vm: lukas reached the port: {status} {out}"
          status, out = machine.execute(f"runuser -u assistant -- curl -sS -m 10 -o /dev/null -w '%{{http_code}}' {MCP}")
          assert status == 0, f"assistant-notes-vm: the assistant user cannot reach the port: {status} {out}"

      with subtest("acceptance 5: read-only tools only, a write fails, the notes read"):
          sid = session()
          tools = rpc(sid, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
          names = sorted(t["name"] for t in tools)
          assert not set(WRITES) & set(names), f"assistant-notes-vm: a write tool is served: {names}"
          assert set(FUNCTIONS) <= set(names), f"assistant-notes-vm: a filtered function is not served: {names}"
          sent = [{"name": t["name"], "description": t.get("description"), "parameters": t.get("inputSchema")} for t in tools if t["name"] in FUNCTIONS]
          print(f"assistant-notes-vm: {len(names)} tools served, {len(sent)} sent to the model, {len(json.dumps(sent))} schema characters: {names}")
          wrote = rpc(sid, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
              "name": "write_file", "arguments": {"path": f"{NOTES}/x.md", "content": "x"}}})
          assert wrote.get("error") or wrote["result"].get("isError"), f"assistant-notes-vm: write_file succeeded: {wrote}"
          listed = rpc(sid, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
              "name": "list_directory", "arguments": {"path": NOTES}}})
          text = json.dumps(listed)
          for name in ["nixos-config", "llm-gateway", "factum", "herman", "pi-harness", "nix-audit", "skills", "devenv-platform"]:
              assert name in text, f"assistant-notes-vm: {name} is not in the notes: {text}"
          allowed = rpc(sid, {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
              "name": "list_allowed_directories", "arguments": {}}})
          dirs = [line.strip() for line in allowed["result"]["content"][0]["text"].split("\n\n")[0].splitlines()[1:] if line.strip()]
          assert dirs == [NOTES], f"assistant-notes-vm: the server allows more than the notes directory: {dirs} {allowed}"
          artex = machine.succeed(f"find {NOTES} -ipath '*artex*'").strip()
          assert artex == "", f"assistant-notes-vm: ARTEX paths are in the notes: {artex}"
          read = rpc(sid, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
              "name": "read_text_file", "arguments": {"path": ADR}}})
          assert not read["result"].get("isError") and "remember" in json.dumps(read).lower(), f"assistant-notes-vm: ADR 0102 does not read: {read}"

      with subtest("acceptance 7 and the attachment: the night banner, the owner's chats carry notes, plain chat survives the server stopping"):
          machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
          status, text = api("GET", "/api/v1/configs/banners", owner)
          assert status == 200 and [b["id"] for b in json.loads(text)] == ["night"], f"assistant-notes-vm: no night banner: {status} {text}"
          status, text = api("GET", "/api/v1/configs/models/defaults", owner)
          assert "toolIds" not in json.loads(text)["DEFAULT_MODEL_METADATA"], f"assistant-notes-vm: a tool server is preselected for every chat: {text}"
          status, text = api("GET", "/api/v1/tools/", owner)
          assert status == 200 and "server:mcp:notes" in [t["id"] for t in json.loads(text)], f"assistant-notes-vm: the owner has no notes tool: {status} {text}"
          status, text = chat(owner)
          assert status == 200 and json.loads(text)["choices"][0]["message"]["content"] == "assistant-github-vm-reply", (status, text)
          print("MEASURED: assistant-notes-vm memory", show("assistant-notes.slice", "MemoryMax", "MemoryPeak"), show("assistant-notes.service", "OOMScoreAdjust"), show("assistant.service", "MemoryMax", "MemoryPeak"))
          machine.succeed("systemctl stop assistant-notes.service")
          since = machine.succeed("date +%s").strip()
          status, text = chat(owner)
          assert status == 200 and json.loads(text)["choices"][0]["message"]["content"] == "assistant-github-vm-reply", (
              f"assistant-notes-vm: plain chat failed with the notes server stopped: {status} {text}")
          machine.wait_until_succeeds(f"journalctl -u assistant.service --since @{since} | grep -q \"Failed to connect to MCP server 'notes'\"", timeout=60)
          machine.succeed("systemctl start assistant-notes.service")
          machine.wait_for_open_port(NOTES_PORT)

      with subtest("acceptance 4: a second account, role user, gets no notes tool: none listed, the connection refused per call, no notes in its chat"):
          stranger = json.loads(machine.succeed(f"assistant-vm-signin stranger {PORT}"))["token"]
          status, text = api("GET", "/api/v1/users/", owner)
          users = json.loads(text)["users"] if status == 200 else []
          sid = next(u["id"] for u in users if u["email"] == "stranger@example.test")
          status, text = api("POST", f"/api/v1/users/{sid}/update", owner, {"role": "user"})
          assert status == 200 and json.loads(text)["role"] == "user", (status, text)
          status, text = api("GET", "/api/v1/tools/", stranger)
          assert status != 200 or "server:mcp:notes" not in [t["id"] for t in json.loads(text)], (
              f"assistant-notes-vm: a role-user account lists the notes tool: {status} {text}")
          status, text = api("GET", "/api/v1/tools/id/server:mcp:notes/specs", owner)
          assert status == 200 and "read_text_file" in [s["name"] for s in json.loads(text)["specs"]], (
              f"assistant-notes-vm: the owner's per-connection call does not reach the notes server: {status} {text}")
          since = machine.succeed("date +%s").strip()
          status, text = api("GET", "/api/v1/tools/id/server:mcp:notes/specs", stranger)
          assert status == 404 and "read_text_file" not in text, (
              f"assistant-notes-vm: a role-user account reached the notes server: {status} {text}")
          machine.wait_until_succeeds(
              f"journalctl -u assistant.service --since @{since} | grep -q 'Access denied to MCP server notes for user {sid}'", timeout=60)
          status, text = chat(stranger)
          print(f"assistant-notes-vm: the role-user chat: {status} {text[:300]}")
          assert "remember" not in text.lower(), f"assistant-notes-vm: a role-user reply holds notes content: {text}"
    '';
}
