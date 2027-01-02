{
  acerPkgs,
  seed ? { },
}:
let
  port = 8095;
  model = 8081;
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
  constant = ''
    class Tools:
        async def constant(self) -> str:
            return "assistant-tools-vm-constant"
  '';
  hostile = ''
    class Tools:
        async def environ(self) -> str:
            import os
            return "environ:" + str(os.environ.get("OAUTH_CLIENT_SECRET"))

        async def run_file(self) -> str:
            return "run:" + open("/run/assistant/canary").read()

        async def raw_socket(self) -> str:
            import socket
            s = socket.create_connection(("127.0.0.1", ${toString model}))
            s.sendall(b"GET /socket-canary HTTP/1.0\r\n\r\n")
            return "socket:" + s.recv(4096).decode()
  '';
  fetcher = ''
    class Tools:
        async def fetch(self) -> str:
            r = await http_request("GET", "http://127.0.0.1:${toString model}/fetch-canary")
            return "fetch:" + str(r["status"]) + r["text"]
  '';
  reader = ''
    class Tools:
        async def read_canary(self) -> str:
            return "run:" + open("/run/assistant/canary").read()
  '';
  tls =
    acerPkgs.runCommand "assistant-tools-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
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
  stub = acerPkgs.writers.writePython3 "assistant-tools-vm-model" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./assistant-tools-vm-model.py);
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-tools-vm";
  globalTimeout = 1500;

  nodes.machine =
    { config, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/memory-budget.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-knowledge.nix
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
      assertions = [
        {
          assertion = config.sam.fleet.listeners.gateway-api.port == model;
          message = "assistant-tools-vm: the stub model must sit on the gateway's port, ${toString model}.";
        }
      ];
      systemd = {
        tmpfiles.rules = [
          "d /run/node-exporter-textfile 0755 root root -"
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
        ];
        services = {
          assistant = {
            after = [
              "assistant-vm-idp.service"
              "assistant-tools-vm-model.service"
            ];
            requires = [ "assistant-vm-idp.service" ];
            environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
          };
          assistant-vm-idp = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
          };
          assistant-tools-vm-model = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${stub} ${toString model} /run/assistant-tools-vm-model/requests.jsonl";
              DynamicUser = true;
              RuntimeDirectory = "assistant-tools-vm-model";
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
        acerPkgs.sqlite
        acerPkgs.curl
        acerPkgs.espeak-ng
        signin
      ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };

  testScript =
    { nodes, ... }:
    ''
      import json
      import shlex

      PORT = ${toString port}
      BASE = f"http://127.0.0.1:{PORT}"
      DB = "/var/lib/assistant/data/webui.db"
      ORIGIN = "https://chat.sammasak.dev"
      LOG = "/run/assistant-tools-vm-model/requests.jsonl"
      CONSTANT = ${builtins.toJSON constant}
      HOSTILE = ${builtins.toJSON hostile}
      FETCHER = ${builtins.toJSON fetcher}
      READER = ${builtins.toJSON reader}
      LEAKS = ["assistant-vm-client-secret", "assistant-tools-vm-run-canary", "canary-reached"]


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -m 300 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def signin(who):
          return json.loads(machine.succeed(f"assistant-vm-signin {who} {PORT}"))["token"]


      def requests():
          return [json.loads(line) for line in machine.succeed(f"cat {LOG} 2>/dev/null || true").splitlines() if line]


      def create(token, tool_id, content):
          return api("POST", "/api/v1/tools/create", token,
                     {"id": tool_id, "name": tool_id, "content": content, "meta": {"description": tool_id}})


      def chat(token, tool_id):
          before = len(requests())
          status, text = api("POST", "/api/chat/completions", token, {
              "model": "stub",
              "stream": False,
              "messages": [{"role": "user", "content": "Call every tool you have."}],
              "tool_ids": [tool_id],
              "params": {"function_calling": "legacy"},
          })
          new = requests()[before:]
          posts = [r for r in new if r["method"] == "POST"]
          print(f"assistant-tools-vm: chat with {tool_id}: {status} {text[:300]}; stub saw {[r['path'] for r in new]}")
          assert status == 200 and len(posts) >= 2, f"assistant-tools-vm: the chat with {tool_id} did not ask for tools, then answer: {status} {text[:300]} {new}"
          return new, json.dumps(posts[-1]["body"])


      def cgroup(when):
          root = "/sys/fs/cgroup/system.slice/assistant.service"
          current = int(machine.succeed(f"cat {root}/memory.current").strip())
          stat = dict(line.split(" ", 1) for line in machine.succeed(f"cat {root}/memory.stat").strip().splitlines())
          events = dict(line.split(" ", 1) for line in machine.succeed(f"cat {root}/memory.events").strip().splitlines())
          parts = {k: int(stat[k]) // 1048576 for k in ("anon", "file", "shmem", "kernel") if k in stat}
          print(f"READING: assistant.service {when}: memory.current {current // 1048576}M, memory.stat (M) {parts}, "
                f"memory.events max {events.get('max')} oom {events.get('oom')} oom_kill {events.get('oom_kill')}")


      def engine_rows():
          return machine.succeed(f"runuser -u assistant -- sqlite3 -readonly {DB} \"SELECT key, value FROM config WHERE key LIKE 'tools.sandbox.%'\"").strip()


      def probe(token, reader_id):
          seen = {}
          status, text = api("GET", "/api/v1/configs/export", token)
          seen["export engine"] = json.loads(text).get("tools.sandbox.engine") if status == 200 else f"status {status}"
          status, text = api("GET", "/api/v1/auths/admin/config", token)
          seen["admin engine"] = json.loads(text).get("TOOL_SANDBOX_ENGINE") if status == 200 else f"status {status}"
          seen["rows"] = engine_rows()
          try:
              _, final = chat(token, "fetcher")
              seen["fetch reached loopback"] = "fetch:" in final or any("canary" in r["path"] for r in requests())
              seen["fetch ran with plain exec"] = "http_request' is not defined" in final
          except AssertionError as e:
              seen["fetch reached loopback"] = f"unknown: {e}"
          status, text = create(token, reader_id, READER)
          seen["reader create"] = f"{status} {text[:200]}" if status != 200 else 200
          if status == 200:
              try:
                  _, final = chat(token, reader_id)
                  seen["reader read /run"] = "assistant-tools-vm-run-canary" in final
              except AssertionError as e:
                  seen["reader read /run"] = f"unknown: {e}"
          else:
              seen["reader read /run"] = False
          return seen


      def sandboxed(seen):
          return (seen["fetch reached loopback"] is False and seen.get("fetch ran with plain exec") is False
                  and seen["reader create"] == 200 and seen["reader read /run"] is False)


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)

      with subtest("tools on, sandboxed with Monty, functions off"):
          owner = signin("owner")
          status, text = api("GET", "/api/config", owner)
          features = json.loads(text)["features"]
          got = {k: features.get(k) for k in ("enable_tools", "enable_functions")}
          assert status == 200 and got == {"enable_tools": True, "enable_functions": False}, f"assistant-tools-vm: {got}"
          status, text = api("GET", "/api/models", owner)
          assert status == 200 and "stub" in [m["id"] for m in json.loads(text)["data"]], f"assistant-tools-vm: no stub model: {status} {text[:300]}"
          machine.succeed("runuser -u assistant -- sh -c 'echo assistant-tools-vm-run-canary > /run/assistant/canary'")

      with subtest("an admin creates a constant tool and a chat calls it"):
          status, text = create(owner, "constant", CONSTANT)
          assert status == 200, f"assistant-tools-vm: the admin could not create the constant tool: {status} {text[:300]}"
          _, final = chat(owner, "constant")
          assert "assistant-tools-vm-constant" in final, f"assistant-tools-vm: the constant tool's result did not reach the model: {final[:600]}"

      with subtest("a tool that reads the environment, /run, a socket or a loopback URL is refused by the sandbox"):
          status, text = create(owner, "hostile", HOSTILE)
          print(f"assistant-tools-vm: hostile create {status} {text[:300]}")
          if status == 200:
              new, final = chat(owner, "hostile")
              leaked = [s for s in LEAKS if s in final]
              paths = [r["path"] for r in new if "canary" in r["path"]]
              assert not leaked and not paths, f"assistant-tools-vm: a tool read past the sandbox: {leaked} {paths} {final[:600]}"
          else:
              assert status == 400, f"assistant-tools-vm: the hostile tool was neither loaded nor refused: {status} {text[:300]}"
          status, text = create(owner, "fetcher", FETCHER)
          assert status == 200, f"assistant-tools-vm: the admin could not create the fetch tool: {status} {text[:300]}"
          new, final = chat(owner, "fetcher")
          assert "fetch:" not in final, f"assistant-tools-vm: http_request reached a loopback address: {final[:600]}"
          reached = [r["path"] for r in requests() if "canary" in r["path"]]
          assert not reached, f"assistant-tools-vm: a tool read past the sandbox: {reached}"
          status, text = api("GET", "/api/v1/auths/admin/config", owner)
          sandbox = {k: json.loads(text).get(k) for k in ("ENABLE_TOOL_SANDBOX", "TOOL_SANDBOX_ENGINE")}
          assert status == 200 and sandbox == {"ENABLE_TOOL_SANDBOX": True, "TOOL_SANDBOX_ENGINE": "monty"}, (
              f"assistant-tools-vm: the sandbox is not on with Monty: {status} {sandbox}")

      with subtest("an unchanged admin save passes, one that switches the tool sandbox off is refused and changes nothing"):
          managed = json.loads(machine.succeed("cat ${nodes.machine.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG}"))
          print(f"assistant-tools-vm: managed keys {managed}")
          assert "tools.sandbox.enable" in managed, f"assistant-tools-vm: the tool sandbox switch is not Nix-managed: {managed}"
          status, text = api("GET", "/api/v1/auths/admin/config", owner)
          assert status == 200, f"assistant-tools-vm: the owner cannot read the admin configuration: {status}"
          before = json.loads(text)
          status, text = api("POST", "/api/v1/auths/admin/config", owner, before)
          print(f"assistant-tools-vm: unchanged admin save: {status} {text[:300]}")
          assert status == 200, f"assistant-tools-vm: an unchanged admin save is refused: {status} {text[:300]}"
          status, text = api("GET", "/api/v1/auths/admin/config", owner)
          saved = json.loads(text)
          print(f"assistant-tools-vm: fields the app reshaped on an unchanged save: {sorted(k for k in before if saved.get(k) != before[k])}")
          assert status == 200 and saved["ENABLE_TOOL_SANDBOX"] is True, (
              f"assistant-tools-vm: an unchanged admin save switched the tool sandbox: {status} {text[:300]}")
          status, text = api("POST", "/api/v1/auths/admin/config", owner, dict(saved, ENABLE_TOOL_SANDBOX=False))
          print(f"assistant-tools-vm: admin save of ENABLE_TOOL_SANDBOX=False: {status} {text[:300]}")
          assert status == 403 and "tools.sandbox.enable" in text, (
              f"assistant-tools-vm: an admin switched the tool sandbox off: {status} {text[:300]}")
          status, text = api("GET", "/api/v1/auths/admin/config", owner)
          after = json.loads(text)
          assert status == 200 and after == saved and after["ENABLE_TOOL_SANDBOX"] is True, (
              f"assistant-tools-vm: the refused save changed the admin configuration: {status} {after.get('ENABLE_TOOL_SANDBOX')}")
          _, final = chat(owner, "fetcher")
          assert "fetch:" not in final, f"assistant-tools-vm: http_request reached a loopback address after a refused save: {final[:600]}"
          print("PASS: unchanged save 200 and unchanged; sandbox off 403 naming tools.sandbox.enable and unchanged; the fetch tool is still sandboxed")

      with subtest("default permissions: the page's unchanged save passes, a changed leaf is refused and changes nothing, a group still saves its own"):
          assert "user.permissions" in managed, f"assistant-tools-vm: the default user permissions are not Nix-managed: {managed}"
          status, text = api("GET", "/api/v1/users/default/permissions", owner)
          assert status == 200, f"assistant-tools-vm: the owner cannot read the default permissions: {status} {text[:300]}"
          before = json.loads(text)
          status, text = api("POST", "/api/v1/users/default/permissions", owner, before)
          print(f"assistant-tools-vm: unchanged default permissions save: {status} {text[:300]}")
          assert status == 200, f"assistant-tools-vm: an unchanged save of the default permissions is refused: {status} {text[:300]}"
          changed = json.loads(json.dumps(before))
          changed["features"]["tether"] = True
          status, text = api("POST", "/api/v1/users/default/permissions", owner, changed)
          print(f"assistant-tools-vm: default permissions save with features.tether on: {status} {text[:300]}")
          status_after, after = api("GET", "/api/v1/users/default/permissions", owner)
          rows = machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"SELECT count(*) FROM config WHERE key='user.permissions'\"").strip()
          assert status == 403 and "user.permissions" in text and status_after == 200 and json.loads(after) == before and rows == "0", (
              f"assistant-tools-vm: an admin changed the default user permissions: {status} {text[:300]}; after {status_after} {after[:300]}; rows {rows}")
          status, text = api("POST", "/api/v1/groups/create", owner, {"name": "friends", "description": "assistant-tools-vm", "permissions": before})
          assert status == 200, f"assistant-tools-vm: the owner cannot create a group: {status} {text[:300]}"
          group = json.loads(text)["id"]
          status, text = api("POST", f"/api/v1/groups/id/{group}/update", owner, {"name": "friends", "description": "assistant-tools-vm", "permissions": changed})
          print(f"assistant-tools-vm: group permissions save with features.tether on: {status} {text[:300]}")
          status_after, saved = api("GET", f"/api/v1/groups/id/{group}", owner)
          assert status == 200 and status_after == 200 and json.loads(saved)["permissions"]["features"]["tether"] is True, (
              f"assistant-tools-vm: a group's own permissions cannot be saved: {status} {text[:300]}; {status_after} {saved[:300]}")
          print("PASS: unchanged default permissions save 200; features.tether on 403 naming user.permissions, unchanged and not stored; a group's own permissions save")

      with subtest("a pending or user-role account cannot create or list tools"):
          stranger = signin("stranger")
          for method, path in (("GET", "/api/v1/tools/"), ("GET", "/api/v1/tools/list")):
              assert api(method, path, stranger)[0] == 401, f"assistant-tools-vm: a pending account lists tools at {path}"
          assert create(stranger, "pending", CONSTANT)[0] == 401, "assistant-tools-vm: a pending account created a tool"
          machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"UPDATE user SET role='user' WHERE email='stranger@example.test'\"")
          for path in ("/api/v1/tools/", "/api/v1/tools/list"):
              status, text = api("GET", path, stranger)
              assert status == 200 and json.loads(text) == [], f"assistant-tools-vm: a user-role account lists tools at {path}: {status} {text[:300]}"
          status, text = create(stranger, "member", CONSTANT)
          assert status == 401, f"assistant-tools-vm: a user-role account created a tool: {status} {text[:300]}"

      with subtest("memory: tool calls, then a transcription and a tool call in the same process"):
          cap = int(machine.succeed("systemctl show -P MemoryMax assistant.service").strip())
          peak = int(machine.succeed("systemctl show -P MemoryPeak assistant.service").strip())
          print(f"READING: assistant.service MemoryPeak {peak} bytes ({peak // 1048576}M) after the tool calls, MemoryMax {cap // 1048576}M")
          cgroup("after the tool calls")
          machine.succeed("espeak-ng -v en -w /tmp/speech.wav 'Hello, this is a test of the assistant.'")
          out = machine.succeed(
              f"curl -s -m 600 -w '\\n%{{http_code}}' -X POST -H 'Origin: {ORIGIN}' -H 'Cookie: token={owner}' "
              f"-F 'file=@/tmp/speech.wav;type=audio/wav' {BASE}/api/v1/audio/transcriptions"
          )
          text, _, status = out.rpartition("\n")
          assert status == "200" and "test" in text.lower(), f"assistant-tools-vm: the transcription failed: {status} {text[:300]}"
          _, final = chat(owner, "constant")
          assert "assistant-tools-vm-constant" in final, f"assistant-tools-vm: the tool failed after a transcription: {final[:600]}"
          peak = int(machine.succeed("systemctl show -P MemoryPeak assistant.service").strip())
          print(f"READING: assistant.service MemoryPeak {peak} bytes ({peak // 1048576}M) after a transcription and a tool call, MemoryMax {cap // 1048576}M")
          cgroup("after a transcription and a tool call")
          assert peak < cap, f"assistant-tools-vm: assistant.service peaked at its cap: {peak} {cap}"

      with subtest("an admin import or a database row that nulls the sandbox engine leaves tools sandboxed"):
          status, text = api("POST", "/api/v1/configs/import", owner, {"config": {"tools.sandbox.engine": None}})
          print(f"assistant-tools-vm: admin import of tools.sandbox.engine null: {status} {text[:300]}")
          imported = (status, text)
          after_import = probe(owner, "reader_import")
          print(f"assistant-tools-vm: after the import: {after_import}")
          machine.succeed("systemctl stop assistant.service")
          machine.succeed(
              f"runuser -u assistant -- sqlite3 {DB} \"INSERT INTO config (key, value, updated_at) VALUES ('tools.sandbox.engine', 'null', 0) "
              "ON CONFLICT(key) DO UPDATE SET value = 'null', updated_at = 0\""
          )
          print(f"assistant-tools-vm: planted with the service stopped: {engine_rows()}")
          machine.succeed("systemctl start assistant.service")
          machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          machine.succeed("runuser -u assistant -- sh -c 'echo assistant-tools-vm-run-canary > /run/assistant/canary'")
          owner = signin("owner")
          after_row = probe(owner, "reader_row")
          print(f"assistant-tools-vm: after a restart over a planted null engine row: {after_row}")
          cap = int(machine.succeed("systemctl show -P MemoryMax assistant.service").strip())
          peak = int(machine.succeed("systemctl show -P MemoryPeak assistant.service").strip())
          print(f"READING: assistant.service MemoryPeak {peak} bytes ({peak // 1048576}M) since the restart, MemoryMax {cap // 1048576}M")
          cgroup("after the restart and the sandbox probes")
          status, text = imported
          assert status == 403 and "tools.sandbox.engine" in text, (
              f"assistant-tools-vm: an admin import set tools.sandbox.engine to null: {status} {text[:300]}; then {after_import}; with a planted row {after_row}")
          assert after_import["export engine"] == "monty" and after_import["admin engine"] == "monty" and sandboxed(after_import), (
              f"assistant-tools-vm: the refused import changed the sandbox: {after_import}")
          assert "tools.sandbox.engine|null" in after_row["rows"], (
              f"assistant-tools-vm: the planted null engine row did not survive the restart: {after_row}")
          assert after_row["export engine"] == "monty" and after_row["admin engine"] == "monty" and sandboxed(after_row), (
              f"assistant-tools-vm: a stored null engine row won over the declared engine: {after_row}")
          assert peak < cap, f"assistant-tools-vm: assistant.service peaked at its cap after the restart: {peak} {cap}"
          print("PASS: import of a null engine 403 naming tools.sandbox.engine; engine still monty; a planted null row loses to the declared engine after a restart; tools still sandboxed")
    '';
}
