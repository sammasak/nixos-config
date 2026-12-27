{
  acerPkgs,
  seed ? { },
}:
let
  port = 8095;
  retired = [
    "/var/lib/private/open-webui"
    "/var/lib/open-webui"
    "/var/lib/open-webui-backup"
    "/var/lib/backup-metrics/open-webui-backup"
  ];
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-vm";
  globalTimeout = 1800;

  nodes.machine = {
    imports = [
      ../modules/core/fleet.nix
      ../modules/homelab/assistant.nix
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
    systemd.tmpfiles.rules = [
      "d /run/node-exporter-textfile 0755 root root -"
      "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
    ];
    homelab.assistant = {
      enable = true;
      inherit port;
      secretsFile = "/run/assistant-vm.env";
    };
    environment.systemPackages = [ acerPkgs.sqlite ];
  };

  testScript = ''
    import json
    import shlex

    PORT = ${toString port}
    BASE = f"http://127.0.0.1:{PORT}"
    RETIRED = ${builtins.toJSON retired}
    DB = "/var/lib/assistant/data/webui.db"
    OVERRIDES = {
        "ui.enable_signup": "true",
        "ui.enable_login_form": "true",
        "auth.enable_api_keys": "true",
    }


    def show(unit, *props):
        out = machine.succeed(f"systemctl show {unit} " + " ".join(f"-p {p}" for p in props))
        return dict(line.split("=", 1) for line in out.strip().splitlines())


    def effective_paths():
        unit = show("assistant.service", "StateDirectory", "RuntimeDirectory", "CacheDirectory",
                    "LogsDirectory", "ConfigurationDirectory", "DynamicUser", "User",
                    "WorkingDirectory", "ExecStartPre", "Environment")
        env = dict(kv.split("=", 1) for kv in shlex.split(unit.pop("Environment")))
        got = {**{"ExecStartPre": ""}, **unit, **{k: env.get(k) for k in ("DATA_DIR", "STATIC_DIR", "HOME")}}
        want = {
            "StateDirectory": "assistant", "RuntimeDirectory": "assistant", "CacheDirectory": "",
            "LogsDirectory": "", "ConfigurationDirectory": "", "DynamicUser": "no", "User": "assistant",
            "WorkingDirectory": "/var/lib/assistant", "ExecStartPre": "",
            "DATA_DIR": "/var/lib/assistant/data", "STATIC_DIR": "/run/assistant/static",
            "HOME": "/var/lib/assistant",
        }
        assert got == want, f"assistant-vm: retired path or wrong unit paths: {got}"
        assert not any(k.startswith("WEBUI_AUTH_TRUSTED_") or k.startswith("OLLAMA_") for k in env), env
        backup = show("assistant-backup.service", "StateDirectory", "User")
        assert backup == {"StateDirectory": "assistant-backup backup-metrics/assistant-backup", "User": "assistant"}, backup


    def snapshot():
        paths = " ".join(RETIRED)
        return machine.succeed(
            f"find {paths} -exec stat -c '%n %u %g %a %Y %Z %s' {{}} + | sort; "
            f"find {paths} -type f -exec sha256sum {{}} + | sort"
        )


    def code(method, path, body=None):
        data = f"-H 'Content-Type: application/json' -d '{json.dumps(body)}' " if body is not None else ""
        return machine.succeed(
            f"curl -s -o /dev/null -w '%{{http_code}}' -X {method} {data}{BASE}{path}"
        ).strip()


    def serving():
        machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
        assert json.loads(machine.succeed(f"curl -fsS {BASE}/health")) == {"status": True}
        listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{PORT}'").strip().splitlines()]
        assert listen == [f"127.0.0.1:{PORT}"], f"assistant-vm: not on loopback only: {listen}"
        assert code("GET", "/api/v1/chats/") == "401", code("GET", "/api/v1/chats/")
        assert code("GET", "/api/models") == "401", code("GET", "/api/models")
        account = {"name": "x", "email": "stranger@example.test", "password": "stranger-password"}
        assert code("POST", "/api/v1/auths/signup", account) == "403", "assistant-vm: password signup open"
        assert code("POST", "/api/v1/auths/signin", account) == "403", "assistant-vm: password sign-in open"
        config = json.loads(machine.succeed(f"curl -fsS {BASE}/api/config"))
        features = config["features"]
        got = {
            "version": config["version"],
            "providers": config["oauth"]["providers"],
            "enable_signup": features["enable_signup"],
            "enable_login_form": features["enable_login_form"],
            "auth_trusted_header": features["auth_trusted_header"],
        }
        want = {
            "version": "0.14.3",
            "providers": {"oidc": "Authentik"},
            "enable_signup": False,
            "enable_login_form": False,
            "auth_trusted_header": False,
        }
        assert got == want, f"assistant-vm: config from env does not hold: {got}"


    def rows():
        keys = ",".join(f"'{k}'" for k in OVERRIDES)
        out = machine.succeed(
            f"runuser -u assistant -- sqlite3 {DB} \"SELECT key, value FROM config WHERE key IN ({keys}) ORDER BY key\""
        )
        return dict(line.split("|", 1) for line in out.strip().splitlines())


    machine.start()
    machine.wait_for_unit("multi-user.target")

    with subtest("unit paths are the assistant's, none retired"):
        effective_paths()

    with subtest("first boot serves on loopback, closed to strangers"):
        serving()

    with subtest("seed retired paths and database overrides"):
        for p in RETIRED:
            machine.succeed(f"mkdir -p {p} && echo sentinel-{p.replace('/', '-')} > {p}/webui.db && touch -d '2026-01-02 03:04:05' {p}/webui.db {p}")
        machine.succeed("chmod 0700 /var/lib/private")
        machine.succeed("systemctl stop assistant.service")
        values = ",".join(f"('{k}','{v}',0)" for k, v in OVERRIDES.items())
        machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"INSERT OR REPLACE INTO config (key, value, updated_at) VALUES {values}\"")
        machine.succeed("runuser -u assistant -- sh -c 'echo kept > /var/lib/assistant/data/uploads/sentinel'")
        assert rows() == OVERRIDES, rows()
        before = snapshot()
        machine.succeed("systemctl start assistant.service")
        serving()

    with subtest("one backup restores into a scratch directory"):
        machine.succeed("systemctl start assistant-backup.service")
        machine.succeed("mkdir /tmp/restore && tar -xzf $(ls /var/lib/assistant-backup/assistant-*.tar.gz | head -1) -C /tmp/restore")
        assert machine.succeed("sqlite3 /tmp/restore/webui.db 'PRAGMA integrity_check'").strip() == "ok"
        restored = machine.succeed("sqlite3 /tmp/restore/webui.db \"SELECT value FROM config WHERE key='ui.enable_login_form'\"").strip()
        assert restored == "true", restored
        assert machine.succeed("cat /tmp/restore/uploads/sentinel").strip() == "kept"

    with subtest("second boot: state survives, env wins over the database, retired paths untouched"):
        machine.shutdown()
        machine.start()
        machine.wait_for_unit("multi-user.target")
        effective_paths()
        serving()
        assert rows() == OVERRIDES, rows()
        assert machine.succeed("cat /var/lib/assistant/data/uploads/sentinel").strip() == "kept"
        after = snapshot()
        assert after == before, f"assistant-vm: a retired path changed:\n{before}\n{after}"

    with subtest("without a session key the unit refuses to start and writes no key of its own"):
        good = machine.succeed("cat /run/assistant-vm.env")
        for env in ["OAUTH_CLIENT_SECRET=x\n", "WEBUI_SECRET_KEY=\nOAUTH_CLIENT_SECRET=x\n"]:
            machine.succeed("systemctl stop assistant.service")
            machine.succeed(f"printf %s {shlex.quote(env)} > /run/assistant-vm.env")
            since = machine.succeed("date +%s").strip()
            machine.succeed("systemctl start assistant.service")
            machine.wait_until_succeeds(
                f"journalctl -u assistant.service --since @{since} | grep -q 'WEBUI_SECRET_KEY is not set'"
                " || test -e /var/lib/assistant/.webui_secret_key",
                timeout=300,
            )
            keys = machine.succeed("find / -xdev -name .webui_secret_key").strip()
            assert keys == "", f"assistant-vm: Open WebUI wrote its own session key: {keys}"
            machine.fail(f"curl -fsS {BASE}/health")
        machine.succeed("systemctl stop assistant.service")
        machine.succeed(f"printf %s {shlex.quote(good)} > /run/assistant-vm.env")
        machine.succeed("systemctl start assistant.service")
        serving()
  '';
}
