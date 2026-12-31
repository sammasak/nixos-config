{
  acerPkgs,
  models,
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
    acerPkgs.runCommand "assistant-models-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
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
  gateway =
    acerPkgs.writers.writePython3 "assistant-models-vm-gateway" { flakeIgnore = [ "E501" ]; }
      ''
        import http.server
        import json
        import sys


        class Models(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = json.dumps({"object": "list", "data": [{"id": "local", "object": "model", "owned_by": "stub"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)


        http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Models).serve_forever()
      '';
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-models-vm";
  globalTimeout = 1200;

  nodes.machine =
    { config, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/memory-budget.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-models.nix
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
      systemd = {
        tmpfiles.rules = [
          "d /run/node-exporter-textfile 0755 root root -"
          "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
        ];
        services = {
          assistant-models-vm-gateway = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${gateway} ${toString config.sam.fleet.listeners.gateway-api.port}";
              DynamicUser = true;
            };
          };
          assistant = {
            after = [
              "assistant-vm-idp.service"
              "assistant-models-vm-gateway.service"
            ];
            requires = [ "assistant-vm-idp.service" ];
            environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
          };
          assistant-vm-idp = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
          };
        };
      };
      homelab.assistant = {
        enable = true;
        inherit port models;
        secretsFile = "/run/assistant-vm.env";
      };
      environment.systemPackages = [
        acerPkgs.sqlite
        acerPkgs.curl
        signin
      ];
      networking.hosts."127.0.0.1" = [ idp ];
      security.pki.certificateFiles = [ "${tls}/cert.pem" ];
    };

  testScript = ''
    import json
    import shlex

    PORT = ${toString port}
    BASE = f"http://127.0.0.1:{PORT}"
    DB = "/var/lib/assistant/data/webui.db"
    ORIGIN = "https://chat.sammasak.dev"
    DECLARED = ${builtins.toJSON (builtins.mapAttrs (_: m: m.name) models)}
    TOOLS = json.loads('${builtins.toJSON (builtins.mapAttrs (_: m: m.meta.toolIds or null) models)}')
    SCRATCH = "owner-scratch"


    def api(method, path, token, body=None):
        data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
        out = machine.succeed(f"curl -s -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}")
        text, _, status = out.rpartition("\n")
        return int(status), text


    def row(id):
        return machine.succeed(
            f"runuser -u assistant -- sqlite3 -json {DB} "
            f"\"SELECT id, name, is_active, meta, params, user_id FROM model WHERE id='{id}'\""
        ).strip()


    def picker(token):
        status, text = api("GET", "/api/models", token)
        assert status == 200, (status, text[:300])
        return {m["id"]: m["name"] for m in json.loads(text)["data"]}


    def serving():
        machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)


    def memory(label):
        peak = int(machine.succeed("systemctl show -P MemoryPeak assistant.service").strip())
        cap = int(machine.succeed("systemctl show -P MemoryMax assistant.service").strip())
        print(f"READING: assistant.service MemoryPeak {peak} bytes ({peak // 1048576}M) {label}, MemoryMax {cap // 1048576}M")
        assert peak < cap, f"assistant-models-vm: assistant.service peaked at its cap: {peak} {cap}"


    machine.start()
    machine.wait_for_unit("multi-user.target")
    serving()

    with subtest("the pre-start step created the declared presets, marked as the configuration's"):
        journal = machine.succeed("journalctl -u assistant.service -o cat | grep 'managed-models:' || true")
        print(f"assistant-models-vm: pre-start: {journal.strip()}")
        for id in DECLARED:
            got = json.loads(row(id) or "[{}]")[0]
            assert got and json.loads(got["meta"]).get("managed_by") == "open-webui-declarative" and got["is_active"] == 1, (
                f"assistant-models-vm: the picker lacks a declared preset: {id} {got}")
            assert json.loads(got["meta"]).get("toolIds") == TOOLS[id], (
                f"assistant-models-vm: a declared preset's stored toolIds differ: {id} {got}")

    with subtest("C1: a signed-in admin's model picker shows the declared presets"):
        owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
        shown = picker(owner)
        assert all(shown.get(id) == name for id, name in DECLARED.items()), (
            f"assistant-models-vm: the picker lacks a declared preset: {shown}")
        memory("after the first sign-in")

    with subtest("C2: an admin update or delete of a declared preset is refused and the row is unchanged"):
        for id in DECLARED:
            before = row(id)
            status, text = api("GET", f"/api/v1/models/model?id={id}", owner)
            assert status == 200, (status, text[:300])
            form = json.loads(text)
            form["name"] = "renamed by an admin"
            form["params"] = {"system": "changed"}
            attempts = [
                ("update", api("POST", "/api/v1/models/model/update", owner, form)),
                ("toggle", api("POST", f"/api/v1/models/model/toggle?id={id}", owner)),
                ("delete", api("POST", "/api/v1/models/model/delete", owner, {"id": id})),
                ("delete all", api("DELETE", "/api/v1/models/delete/all", owner)),
            ]
            for what, (status, text) in attempts:
                assert status == 403 and id in text, f"assistant-models-vm: an admin changed a declared preset: {what} {id} {status} {text[:300]}"
            assert row(id) == before, f"assistant-models-vm: an admin changed a declared preset: {id}\n{before}\n{row(id)}"

    with subtest("C3: an admin-created undeclared preset can be created, edited and deleted"):
        form = {"id": SCRATCH, "name": "Scratch", "base_model_id": "local", "meta": {}, "params": {"system": "scratch"}}
        status, text = api("POST", "/api/v1/models/create", owner, form)
        assert status == 200 and row(SCRATCH), f"assistant-models-vm: an undeclared preset was not created: {status} {text[:300]}"
        status, text = api("POST", "/api/v1/models/model/update", owner, {**form, "name": "Scratch, edited"})
        assert status == 200 and json.loads(row(SCRATCH))[0]["name"] == "Scratch, edited", (
            f"assistant-models-vm: an undeclared preset was not editable: {status} {text[:300]}")
        assert picker(owner).get(SCRATCH) == "Scratch, edited", picker(owner)
        status, text = api("POST", "/api/v1/models/model/delete", owner, {"id": SCRATCH})
        assert status == 200 and row(SCRATCH) == "", f"assistant-models-vm: an undeclared preset was not deleted: {status} {text[:300]}"

    with subtest("admins only: a user-role account's picker does not show the declared presets"):
        json.loads(machine.succeed(f"assistant-vm-signin stranger {PORT}"))
        machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"UPDATE user SET role='user' WHERE email='stranger@example.test'\"")
        stranger = json.loads(machine.succeed(f"assistant-vm-signin stranger {PORT}"))["token"]
        shown = picker(stranger)
        assert not set(DECLARED) & set(shown), f"assistant-models-vm: a user-role account sees a declared preset: {shown}"

    with subtest("a restart reapplies nothing and the presets stay"):
        machine.succeed("systemctl restart assistant.service")
        serving()
        machine.succeed("journalctl -u assistant.service -o cat | grep -q 'managed-models: no changes'")
        owner = json.loads(machine.succeed(f"assistant-vm-signin owner {PORT}"))["token"]
        assert all(picker(owner).get(id) == name for id, name in DECLARED.items()), picker(owner)
        memory("after a restart and sign-in")
  '';
}
