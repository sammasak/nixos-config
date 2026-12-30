{
  acerPkgs,
  notes,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  port = 8095;
  strangerAddress = "192.168.10.200";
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
  directory = {
    options.homelab.assistant.notes.directory = lib.mkOption {
      type = lib.types.package;
      default = notes;
      readOnly = true;
      description = "The notes directory, declared here as modules/homelab/assistant-notes.nix declares it on every host.";
    };
  };
  lan = address: {
    networking.interfaces.eth1.ipv4.addresses = lib.mkForce [
      {
        inherit address;
        prefixLength = 24;
      }
    ];
  };
  fleetNode =
    name:
    { config, ... }:
    {
      imports = [ ../modules/core/fleet.nix ];
      config = lib.mkMerge [
        (lan config.sam.fleet.hosts.${name}.address)
        { networking.hostName = name; }
      ];
    };
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-notes-vm";
  globalTimeout = 2400;

  nodes = {
    assistant =
      { config, pkgs, ... }:
      {
        imports = [
          (fleetNode "acer-swift")
          ../modules/homelab/assistant.nix
          ../modules/homelab/assistant-notes-tool.nix
          ../modules/core/memory-budget.nix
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

    notes =
      { config, ... }:
      let
        listener = config.sam.fleet.listeners.assistant-notes;
        inherit (config.sam.fleet) hosts;
      in
      {
        imports = [
          (fleetNode "lenovo-21CB001PMX")
          ../modules/homelab/assistant-notes-server.nix
          ../modules/core/memory-budget.nix
          directory
          seed
        ];
        virtualisation.memorySize = 1024;
        homelab.assistant.notes.serve = true;
        networking.firewall = {
          inherit
            ((import ../lib/firewall.nix lib).mkDualBackendFirewall {
              nftComment = "assistant-notes: ${toString listener.from}";
              sources = lib.concatMap (h: [ hosts.${h}.address ] ++ hosts.${h}.extraAddresses) listener.from;
              ports = [ listener.port ];
              interfaces = [ ];
              inherit (config.networking.firewall) backend;
            })
            extraInputRules
            extraCommands
            ;
        };
      };

    stranger = {
      imports = [ (lan strangerAddress) ];
      virtualisation.memorySize = 512;
    };
  };

  testScript =
    { nodes, ... }:
    let
      server = nodes.assistant.homelab.assistant.toolServers.notes;
      inherit (nodes.assistant.sam.fleet) hosts;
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
      LENOVO = "${hosts.lenovo-21CB001PMX.address}"
      ACER = "${hosts.acer-swift.address}"
      NOTES = "${notes}"
      FUNCTIONS = ${builtins.toJSON server.functions}
      WRITES = ["write_file", "edit_file", "move_file", "create_directory", "copy_file", "append_file"]
      ADR = f"{NOTES}/nixos-config/docs/adr/0102-authentik-opt-in-remember-me.md"
      GATEWAY_LOG = "/run/assistant-notes-vm-gateway/requests.jsonl"


      def show(node, unit, *props):
          out = node.succeed(f"systemctl show {unit} " + " ".join(f"-p {p}" for p in props))
          return dict(line.split("=", 1) for line in out.strip().splitlines())


      def rpc(sid, body):
          head = f"-H 'Mcp-Session-Id: {sid}' -H 'MCP-Protocol-Version: 2025-06-18' " if sid else ""
          out = assistant.succeed(
              f"curl -sS -m 60 -D /tmp/rpc.headers -H 'Content-Type: application/json' "
              f"-H 'Accept: application/json, text/event-stream' {head}-d {shlex.quote(json.dumps(body))} {MCP}"
          )
          if out.startswith("event:") or "\ndata:" in out or out.startswith("data:"):
              out = "\n".join(line[5:] for line in out.splitlines() if line.startswith("data:"))
          return json.loads(out) if out.strip() else None


      def session():
          rpc(None, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
              "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "assistant-notes-vm", "version": "1"}}})
          found = re.search(r"(?im)^mcp-session-id:\s*(\S+)", assistant.succeed("cat /tmp/rpc.headers"))
          sid = found.group(1) if found else None
          rpc(sid, {"jsonrpc": "2.0", "method": "notifications/initialized"})
          return sid


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = assistant.succeed(
              f"curl -s -m 300 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def chat(token):
          return api("POST", "/api/chat/completions", token, {
              "model": "fake", "stream": False, "tool_ids": ["server:mcp:notes"],
              "messages": [{"role": "user", "content": "hello"}]})


      def model_requests(action):
          assistant.succeed(f"touch {GATEWAY_LOG}")
          before = len(assistant.succeed(f"cat {GATEWAY_LOG}").splitlines())
          result = action()
          return result, [json.loads(line) for line in assistant.succeed(f"cat {GATEWAY_LOG}").splitlines()[before:]]


      def refused(node, user=None):
          run = f"runuser -u {user} -- " if user else ""
          status, out = node.execute(f"{run}curl -sS -m 10 -o /dev/null -w '%{{http_code}}' {MCP} 2>&1")
          return status, out


      assistant.start()
      stranger.start()
      assistant.wait_for_unit("multi-user.target")

      with subtest("the notes node down: the assistant starts, plain chat answers without the notes tool"):
          assistant.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          owner = json.loads(assistant.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
          since = assistant.succeed("date +%s").strip()
          (status, text), sent = model_requests(lambda: chat(owner))
          assert status == 200 and json.loads(text)["choices"][0]["message"]["content"] == "assistant-github-vm-reply", (
              f"assistant-notes-vm: plain chat failed with the notes node down: {status} {text}")
          assistant.wait_until_succeeds(f"journalctl -u assistant.service --since @{since} | grep -q \"Failed to connect to MCP server 'notes'\"", timeout=60)
          print(f"OBSERVED: notes node down, chat answered {status}, model requests carried tools {[r['tools'] for r in sent]}")

      notes.start()
      notes.wait_for_unit("assistant-notes.service")
      notes.wait_until_succeeds(f"ss -Htln 'sport = :{NOTES_PORT}' | grep -q '{LENOVO}:{NOTES_PORT}'", timeout=120)

      with subtest("the notes node: dynamic user, its own slice, on its LAN address, the kernel admits acer alone"):
          unit = show(notes, "assistant-notes.service", "DynamicUser", "IPAddressDeny", "IPAddressAllow", "Slice", "OOMScoreAdjust")
          sandbox = {**unit, "IPAddressDeny": sorted(unit["IPAddressDeny"].split()), "IPAddressAllow": sorted(unit["IPAddressAllow"].split())}
          assert sandbox == {"DynamicUser": "yes", "IPAddressDeny": ["0.0.0.0/0", "::/0"], "IPAddressAllow": [f"{ACER}/32"], "Slice": "assistant-notes.slice", "OOMScoreAdjust": "500"}, (
              f"assistant-notes-vm: the unit's sandbox differs: {unit}")
          listen = [line.split()[3] for line in notes.succeed(f"ss -Htln 'sport = :{NOTES_PORT}'").strip().splitlines()]
          assert listen == [f"{LENOVO}:{NOTES_PORT}"], f"assistant-notes-vm: not on the LAN address only: {listen}"
          print(show(notes, "assistant-notes.slice", "MemoryMax"))

      with subtest("who reaches 8098: the assistant user and root on acer; not lukas on acer, not the stranger, not the notes host itself"):
          print(assistant.succeed("nft list table inet assistant-port"))
          status, out = refused(assistant, "assistant")
          assert status == 0, f"assistant-notes-vm: the assistant user cannot reach the notes server: {status} {out}"
          status, out = refused(assistant, "lukas")
          assert status == 7, f"assistant-notes-vm: lukas on the assistant host reached the notes server: {status} {out}"
          status, out = refused(stranger)
          assert status != 0, f"assistant-notes-vm: the stranger reached the notes server: {status} {out}"
          print(f"OBSERVED: the stranger at {stranger.succeed('ip -4 -o addr show eth1').split()[3]}: curl exit {status} {out}")
          status, out = refused(notes)
          assert status != 0, f"assistant-notes-vm: the notes host's own address reached the notes server: {status} {out}"
          print(f"OBSERVED: the notes host itself: curl exit {status} {out}")

      with subtest("read-only tools only, a write fails, the notes read, across the two nodes"):
          sid = session()
          tools = rpc(sid, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
          names = sorted(t["name"] for t in tools)
          assert not set(WRITES) & set(names), f"assistant-notes-vm: a write tool is served: {names}"
          assert set(FUNCTIONS) <= set(names), f"assistant-notes-vm: a filtered function is not served: {names}"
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
          artex = notes.succeed(f"find {NOTES} -ipath '*artex*'").strip()
          assert artex == "", f"assistant-notes-vm: ARTEX paths are in the notes: {artex}"
          read = rpc(sid, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
              "name": "read_text_file", "arguments": {"path": ADR}}})
          assert not read["result"].get("isError") and "remember" in json.dumps(read).lower(), f"assistant-notes-vm: ADR 0102 does not read: {read}"

      with subtest("the owner's chat carries the notes tools from the other node; the notes node down again, chat still answers"):
          status, text = api("GET", "/api/v1/configs/banners", owner)
          assert status == 200 and [b["id"] for b in json.loads(text)] == ["night"], f"assistant-notes-vm: no night banner: {status} {text}"
          status, text = api("GET", "/api/v1/configs/models/defaults", owner)
          assert "toolIds" not in json.loads(text)["DEFAULT_MODEL_METADATA"], f"assistant-notes-vm: a tool server is preselected for every chat: {text}"
          status, text = api("GET", "/api/v1/tools/", owner)
          assert status == 200 and "server:mcp:notes" in [t["id"] for t in json.loads(text)], f"assistant-notes-vm: the owner has no notes tool: {status} {text}"
          status, text = api("GET", "/api/v1/tools/id/server:mcp:notes/specs", owner)
          assert status == 200 and "read_text_file" in [s["name"] for s in json.loads(text)["specs"]], (
              f"assistant-notes-vm: the owner's per-connection call does not reach the notes server: {status} {text}")
          (status, text), sent = model_requests(lambda: chat(owner))
          assert status == 200 and json.loads(text)["choices"][0]["message"]["content"] == "assistant-github-vm-reply", (status, text)
          assert len(sent) == 1 and {f"notes_{f}" for f in FUNCTIONS} <= set(sent[0]["tools"]), (
              f"assistant-notes-vm: the owner's chat is not one model request carrying the notes tools: {sent}")
          print(f"OBSERVED: one model request with the tools {sent[0]['tools']}")
          print("MEASURED: assistant-notes-vm memory", show(notes, "assistant-notes.slice", "MemoryMax", "MemoryPeak"), show(assistant, "assistant.service", "MemoryMax", "MemoryPeak"))
          notes.crash()
          since = assistant.succeed("date +%s").strip()
          (status, text), sent = model_requests(lambda: chat(owner))
          assert status == 200 and json.loads(text)["choices"][0]["message"]["content"] == "assistant-github-vm-reply", (
              f"assistant-notes-vm: plain chat failed with the notes node crashed: {status} {text}")
          print(f"OBSERVED: notes node crashed, chat answered {status}, model requests carried tools {[r['tools'] for r in sent]}")
          notes.start()
          notes.wait_until_succeeds(f"ss -Htln 'sport = :{NOTES_PORT}' | grep -q '{LENOVO}:{NOTES_PORT}'", timeout=300)

      with subtest("a second account, role user, gets no notes tool: none listed, the connection refused per call, no notes in its chat"):
          stranger_token = json.loads(assistant.succeed(f"assistant-vm-signin stranger {PORT}"))["token"]
          status, text = api("GET", "/api/v1/users/", owner)
          users = json.loads(text)["users"] if status == 200 else []
          uid = next(u["id"] for u in users if u["email"] == "stranger@example.test")
          status, text = api("POST", f"/api/v1/users/{uid}/update", owner, {"role": "user"})
          assert status == 200 and json.loads(text)["role"] == "user", (status, text)
          status, text = api("GET", "/api/v1/tools/", stranger_token)
          assert status != 200 or "server:mcp:notes" not in [t["id"] for t in json.loads(text)], (
              f"assistant-notes-vm: a role-user account lists the notes tool: {status} {text}")
          since = assistant.succeed("date +%s").strip()
          status, text = api("GET", "/api/v1/tools/id/server:mcp:notes/specs", stranger_token)
          assert status == 404 and "read_text_file" not in text, (
              f"assistant-notes-vm: a role-user account reached the notes server: {status} {text}")
          assistant.wait_until_succeeds(
              f"journalctl -u assistant.service --since @{since} | grep -q 'Access denied to MCP server notes for user {uid}'", timeout=60)
          status, text = chat(stranger_token)
          print(f"assistant-notes-vm: the role-user chat: {status} {text[:300]}")
          assert "remember" not in text.lower(), f"assistant-notes-vm: a role-user reply holds notes content: {text}"
    '';
}
