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
  idp = "auth.sammasak.dev";
  people = {
    owner = {
      sub = "0b1c5a8e-6f0d-4d47-9a51-1f7a2c3d4e5f";
      email = "owner@sammasak.dev";
      name = "Owner";
      preferred_username = "owner";
      groups = [ "assistant-owners" ];
    };
    friend = {
      sub = "7d2e9f40-1b3c-4a5d-8e6f-2a3b4c5d6e7f";
      email = "friend@example.test";
      name = "Friend";
      preferred_username = "friend";
      groups = [ "home-friends" ];
    };
    impostor = {
      sub = "e9a7b5c3-1f2d-4e6a-8b9c-0d1e2f3a4b5c";
      email = "owner@sammasak.dev";
      name = "Impostor";
      preferred_username = "impostor";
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
  tls = acerPkgs.runCommand "assistant-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; } ''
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
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-vm";
  globalTimeout = 1800;

  nodes.machine = {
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
    systemd = {
      tmpfiles.rules = [
        "d /run/node-exporter-textfile 0755 root root -"
        "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=assistant-vm-session-key\\nOAUTH_CLIENT_SECRET=assistant-vm-client-secret\\n"
      ];
      services.assistant = {
        after = [ "assistant-vm-idp.service" ];
        requires = [ "assistant-vm-idp.service" ];
        environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
      };
      services.assistant-vm-idp = {
        wantedBy = [ "multi-user.target" ];
        serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
      };
    };
    homelab.assistant = {
      enable = true;
      inherit port;
      secretsFile = "/run/assistant-vm.env";
    };
    environment.systemPackages = [
      acerPkgs.sqlite
      acerPkgs.espeak-ng
      signin
    ];
    networking.hosts."127.0.0.1" = [ idp ];
    security.pki.certificateFiles = [ "${tls}/cert.pem" ];
  };

  testScript = ''
    import json
    import shlex
    import time

    PORT = ${toString port}
    EMBED = 8116
    BASE = f"http://127.0.0.1:{PORT}"
    RETIRED = ${builtins.toJSON retired}
    DB = "/var/lib/assistant/data/webui.db"
    PEOPLE = ${builtins.toJSON people}
    BOOTSTRAP = "bootstrap@assistant.invalid"
    ORIGIN = "https://chat.sammasak.dev"
    ACTION_PROHIBITED = "The requested action has been restricted as a security measure."
    ACCESS_PROHIBITED = "You do not have permission to access this resource. Please contact your administrator for assistance."
    OVERRIDES = {
        "ui.enable_signup": "true",
        "ui.enable_login_form": "true",
        "auth.enable_api_keys": "true",
        "web.search.enable": "true",
        "image_generation.enable": "true",
        "subagents.enable": "true",
        "google_drive.enable": "true",
        "code_execution.enable": "false",
    }
    DECLARED = {
        "enable_web_search": False,
        "enable_image_generation": False,
        "enable_video_generation": False,
        "enable_subagents": False,
        "enable_google_drive_integration": False,
        "enable_onedrive_integration": False,
        "enable_tools": True,
        "enable_functions": False,
        "enable_tool_servers": True,
        "enable_code_execution": True,
        "tether": True,
        "enable_memories": True,
        "enable_notes": True,
        "enable_canvas": True,
        "enable_artifacts": True,
        "enable_calendar": True,
        "enable_automations": True,
        "enable_apps": True,
        "enable_channels": True,
        "enable_comments": True,
        "enable_tasks": True,
        "enable_context_compaction": True,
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


    def browser_post(path, body):
        out = machine.succeed(
            f"curl -s -w '\\n%{{http_code}}' -X POST -H 'Origin: {ORIGIN}' -H 'Content-Type: application/json' "
            f"-d '{json.dumps(body)}' {BASE}{path}"
        )
        text, _, status = out.rpartition("\n")
        return int(status), json.loads(text).get("detail") if text.startswith("{") else text


    def password_closed():
        env = dict(kv.split("=", 1) for kv in shlex.split(show("assistant.service", "Environment")["Environment"]))
        bootstrap = {"email": env["WEBUI_ADMIN_EMAIL"] or BOOTSTRAP, "password": env["WEBUI_ADMIN_PASSWORD"]}
        got = browser_post("/api/v1/auths/signin", bootstrap)
        assert got == (403, ACTION_PROHIBITED), f"assistant-vm: the bootstrap admin signs in with its password: {got}"
        got = browser_post("/api/v1/auths/ldap", {"user": bootstrap["email"], "password": bootstrap["password"]})
        assert got == (400, "LDAP authentication is not enabled"), f"assistant-vm: LDAP sign-in open: {got}"
        got = browser_post("/api/v1/auths/signup", {"name": "x", "email": "signup@example.test", "password": "signup-password"})
        assert got == (403, ACCESS_PROHIBITED), f"assistant-vm: password signup open: {got}"


    def serving():
        machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
        assert json.loads(machine.succeed(f"curl -fsS {BASE}/health")) == {"status": True}
        listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{PORT}'").strip().splitlines()]
        assert listen == [f"127.0.0.1:{PORT}"], f"assistant-vm: not on loopback only: {listen}"
        assert code("GET", "/api/v1/chats/") == "401", code("GET", "/api/v1/chats/")
        assert code("GET", "/api/models") == "401", code("GET", "/api/models")
        password_closed()
        config = json.loads(machine.succeed(f"curl -fsS {BASE}/api/config"))
        features = config["features"]
        got = {
            "version": config["version"],
            "providers": config["oauth"]["providers"],
            "enable_signup": features["enable_signup"],
            "enable_login_form": features["enable_login_form"],
            "auth_trusted_header": features["auth_trusted_header"],
            "auth_sessions": features["auth_sessions"],
        }
        want = {
            "version": "0.14.3",
            "providers": {"oidc": "Authentik"},
            "enable_signup": False,
            "enable_login_form": False,
            "auth_trusted_header": False,
            "auth_sessions": False,
        }
        assert got == want, f"assistant-vm: config from env does not hold: {got}"


    def rows():
        keys = ",".join(f"'{k}'" for k in OVERRIDES)
        out = machine.succeed(
            f"runuser -u assistant -- sqlite3 {DB} \"SELECT key, value FROM config WHERE key IN ({keys}) ORDER BY key\""
        )
        return dict(line.split("|", 1) for line in out.strip().splitlines())


    def users():
        out = machine.succeed(f"runuser -u assistant -- sqlite3 -json {DB} 'SELECT email, role, oauth FROM user'").strip()
        return {r["email"]: (r["role"], r["oauth"]) for r in json.loads(out or "[]")}


    def admins():
        return sorted(email for email, (role, _) in users().items() if role == "admin")


    def signin(who):
        return json.loads(machine.succeed(f"assistant-vm-signin {who} {PORT}"))


    def api(method, path, token, body=None, bearer=False):
        auth = f"Authorization: Bearer {token}" if bearer else f"Cookie: token={token}"
        data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
        out = machine.succeed(f"curl -s -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H '{auth}' {data}{BASE}{path}")
        text, _, status = out.rpartition("\n")
        return int(status), text


    def first_signins():
        friend = signin("friend")
        assert admins() == [BOOTSTRAP], f"assistant-vm: a non-owner became admin on an empty database: {users()}"
        assert friend["token"] is None and "error=" in friend["location"], f"assistant-vm: friend got in: {friend}"
        stranger = signin("stranger")
        assert users()[PEOPLE["stranger"]["email"]][0] == "pending", users()
        for path in ("/api/v1/chats/", "/api/models", "/api/v1/users/"):
            assert api("GET", path, stranger["token"])[0] == 401, f"assistant-vm: pending stranger reads {path}"
        owner = signin("owner")
        role, oauth = users()[PEOPLE["owner"]["email"]]
        assert role == "admin" and json.loads(oauth) == {"oidc": {"sub": PEOPLE["owner"]["sub"]}}, users()
        assert admins() == sorted([BOOTSTRAP, PEOPLE["owner"]["email"]]), users()
        before = users()
        impostor = signin("impostor")
        assert impostor["token"] is None and users() == before, f"assistant-vm: a new sub took the owner's email: {impostor} {users()}"
        return owner["token"], stranger["token"]


    def guarded(owner, stranger, chat):
        status, me = api("GET", "/api/v1/auths/", owner)
        assert status == 200 and json.loads(me)["role"] == "admin", (status, me)
        assert api("GET", "/api/v1/auths/", owner, bearer=True)[0] == 401, "assistant-vm: a session token works as a bearer"
        status, text = api("POST", "/api/v1/auths/api_key", owner)
        assert status == 403 and "not allowed" in text, f"assistant-vm: API keys are on: {status} {text}"
        bootstrap = machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"SELECT id FROM user WHERE email='{BOOTSTRAP}'\"").strip()
        assert api("GET", f"/api/v1/chats/list/user/{bootstrap}", owner)[0] == 401, "assistant-vm: admin chat access is on"
        status, text = api("GET", f"/api/v1/chats/{chat}", owner)
        assert status == 200 and json.loads(text)["title"] == "owner-only", (status, text)
        assert api("GET", f"/api/v1/chats/{chat}", stranger)[0] == 401, "assistant-vm: a non-owner reads the owner's chat"
        assert signin("friend")["token"] is None


    def prompt_cut(owner):
        status, text = api("GET", "/api/config", owner)
        features = json.loads(text)["features"]
        names = ["enable_follow_up_generation", "enable_tags_generation", "enable_code_interpreter"]
        got = {n: features.get(n) for n in names + ["enable_title_generation"]}
        assert status == 200 and got == {**dict.fromkeys(names, False), "enable_title_generation": True}, (
            f"assistant-vm: a chat feature that adds prompt tokens or requests is on: {got}")
        status, text = api("GET", "/api/v1/configs/models/defaults", owner)
        metadata = json.loads(text).get("DEFAULT_MODEL_METADATA")
        assert status == 200 and metadata == {"capabilities": {"builtin_tools": False, "file_context": True}}, (
            f"assistant-vm: built-in tools are not off or file context is not on by default: {status} {text}")
        machine.succeed("printf %s assistant-vm-attachment > /tmp/attachment.txt")
        out = machine.succeed(
            f"curl -s -X POST -H 'Origin: {ORIGIN}' -H 'Cookie: token={owner}' -F file=@/tmp/attachment.txt "
            f"'{BASE}/api/v1/files/?process_in_background=false'"
        )
        file_id = json.loads(out).get("id")
        row = machine.succeed(
            f"runuser -u assistant -- sqlite3 {DB} "
            f"\"SELECT json_extract(data, '$.status') || '|' || json_extract(data, '$.content') FROM file WHERE id='{file_id}'\""
        ).strip()
        assert row == "completed|assistant-vm-attachment", f"assistant-vm: an attached text file is not kept as text: {row} {out}"


    def declared(owner):
        status, text = api("GET", "/api/config", owner)
        config = json.loads(text)
        got = {n: config["features"].get(n) for n in DECLARED}
        got["code"] = config["code"]["engine"]
        got["audio"] = {k: config["audio"][k]["engine"] for k in ("stt", "tts")}
        want = {**DECLARED, "code": "pyodide", "audio": {"stt": "", "tts": ""}}
        assert status == 200 and got == want, f"assistant-vm: a setting differs from the declared environment: {got}"
        status, text = api("GET", "/api/v1/users/default/permissions", owner)
        assert status == 200 and json.loads(text)["features"]["tether"] is False, (
            f"assistant-vm: the user role may use Tether: {status} {text}")
        perms = json.loads(text)
        assert perms["workspace"]["knowledge"] is False and perms["chat"]["file_upload"] is False, (
            f"assistant-vm: the user role may open Knowledge or upload files: {text}")


    def signin_save(owner):
        status, text = api("GET", "/api/v1/auths/admin/config", owner)
        assert status == 200, f"assistant-vm: the owner cannot read the sign-in configuration: {status}"
        before = json.loads(text)
        status, text = api("GET", "/api/v1/auths/admin/config/ldap", owner)
        assert status == 200, f"assistant-vm: the owner cannot read the LDAP configuration: {status}"
        ldap = json.loads(text)["ENABLE_LDAP"]
        status, text = api("POST", "/api/v1/auths/admin/config/ldap", owner, {"enable_ldap": ldap})
        print(f"assistant-vm: unchanged admin save of LDAP sign-in: {status} {text[:300]}")
        assert status == 200, f"assistant-vm: an unchanged admin save of LDAP sign-in is refused: {status} {text[:300]}"
        status, text = api("GET", "/api/v1/auths/admin/config/oauth", owner)
        oauth = json.loads(text)
        assert status == 200 and oauth["ENABLE_OAUTH_PERSISTENT_CONFIG"] is False, (
            f"assistant-vm: the sign-in page would save OAuth settings: {status} {text[:300]}")
        status, text = api("POST", "/api/v1/auths/admin/config", owner, before)
        print(f"assistant-vm: unchanged admin save of sign-in: {status} {text[:300]}")
        assert status == 200, f"assistant-vm: an unchanged admin save of sign-in is refused: {status} {text[:300]}"
        status, text = api("GET", "/api/v1/auths/admin/config", owner)
        saved = json.loads(text)
        print(f"assistant-vm: sign-in fields the app reshaped on an unchanged save: {sorted(k for k in before if saved.get(k) != before[k])}")
        assert status == 200 and saved["DEFAULT_USER_ROLE"] == "pending" and saved["ENABLE_LOGIN_FORM"] is False, (
            f"assistant-vm: an unchanged admin save changed sign-in: {status} {text[:300]}")
        for path, body, key in (
            ("/api/v1/auths/admin/config", dict(saved, DEFAULT_USER_ROLE="user"), "ui.default_user_role"),
            ("/api/v1/auths/admin/config/ldap", {"enable_ldap": True}, "ldap.enable"),
            ("/api/v1/auths/admin/config/oauth", {"OAUTH_PROVIDER_NAME": "Elsewhere"}, "oauth.provider_name"),
        ):
            status, text = api("POST", path, owner, body)
            print(f"assistant-vm: admin save changing {key}: {status} {text[:300]}")
            assert status == 403 and key in text, (
                f"assistant-vm: an admin changed a Nix-managed sign-in setting: {key} {status} {text[:300]}")
        status, text = api("GET", "/api/v1/auths/admin/config", owner)
        assert status == 200 and json.loads(text) == saved, (
            f"assistant-vm: the refused save changed the sign-in configuration: {status} {text[:300]}")
        status, text = api("GET", "/api/v1/auths/admin/config/ldap", owner)
        assert status == 200 and json.loads(text)["ENABLE_LDAP"] is False, (
            f"assistant-vm: the refused save switched LDAP sign-in on: {status} {text[:300]}")
        status, text = api("GET", "/api/v1/auths/admin/config/oauth", owner)
        assert status == 200 and json.loads(text) == oauth, (
            f"assistant-vm: the refused save changed the OAuth configuration: {status} {text[:300]}")
        owner = signin("owner")
        assert owner["token"] and api("GET", "/api/v1/auths/", owner["token"])[0] == 200, (
            f"assistant-vm: the owner's OIDC sign-in fails after the sign-in saves: {owner}")
        assert signin("friend")["token"] is None, "assistant-vm: the friend signs in after the sign-in saves"
        return owner["token"]


    def retrieval_save(owner):
        status, text = api("GET", "/api/v1/retrieval/config", owner)
        assert status == 200, f"assistant-vm: the owner cannot read the retrieval configuration: {status}"
        before = json.loads(text)
        status, text = api("POST", "/api/v1/retrieval/config/update", owner, before)
        print(f"assistant-vm: unchanged admin save of retrieval: {status} {text[:300]}")
        assert status == 200, f"assistant-vm: an unchanged admin save of retrieval is refused: {status} {text[:300]}"
        status, text = api("GET", "/api/v1/retrieval/config", owner)
        saved = json.loads(text)
        print(f"assistant-vm: retrieval fields the app reshaped on an unchanged save: {sorted(k for k in before if saved.get(k) != before[k])}")
        assert status == 200 and saved["BYPASS_EMBEDDING_AND_RETRIEVAL"] is False, (
            f"assistant-vm: an unchanged admin save switched embedding and retrieval: {status} {text[:300]}")
        status, text = api("POST", "/api/v1/retrieval/config/update", owner, dict(saved, BYPASS_EMBEDDING_AND_RETRIEVAL=True))
        print(f"assistant-vm: admin save of BYPASS_EMBEDDING_AND_RETRIEVAL=True: {status} {text[:300]}")
        assert status == 403 and "rag.bypass_embedding_and_retrieval" in text, (
            f"assistant-vm: an admin changed a Nix-managed retrieval setting: {status} {text[:300]}")
        status, text = api("GET", "/api/v1/retrieval/config", owner)
        assert status == 200 and json.loads(text) == saved, (
            f"assistant-vm: the refused save changed the retrieval configuration: {status} {text[:300]}")


    def toggles_save(owner):
        env = machine.succeed("systemctl show -P Environment assistant.service").split()
        path = [e.split("=", 1)[1] for e in env if e.startswith("OPEN_WEBUI_MANAGED_CONFIG=")]
        managed = json.loads(machine.succeed(f"cat {path[-1]}")) if path else []
        print(f"assistant-vm: managed keys {managed}")
        assert {"memories.enable", "audio.stt.whisper_model"} <= set(managed), f"assistant-vm: the feature toggles are not Nix-managed: {managed}"
        refused = []
        for get, post, wrap in (("/api/v1/auths/admin/config", "/api/v1/auths/admin/config", None),
                                ("/api/v1/configs/banners", "/api/v1/configs/banners", "banners"),
                                ("/api/v1/configs/models", "/api/v1/configs/models", None),
                                ("/api/v1/configs/code_execution", "/api/v1/configs/code_execution", None),
                                ("/api/v1/configs/subagents", "/api/v1/configs/subagents", None),
                                ("/api/v1/system_model/config", "/api/v1/system_model/config/update", None),
                                ("/api/v1/images/config", "/api/v1/images/config/update", None),
                                ("/api/v1/videos/config", "/api/v1/videos/config/update", None),
                                ("/api/v1/chats/config", "/api/v1/chats/config", None),
                                ("/openai/config", "/openai/config/update", None),
                                ("/ollama/config", "/ollama/config/update", None),
                                ("/api/v1/audio/config", "/api/v1/audio/config/update", None)):
            status, text = api("GET", get, owner)
            assert status == 200, f"assistant-vm: the owner cannot read {get}: {status}"
            body = json.loads(text)
            status, text = api("POST", post, owner, {wrap: body} if wrap else body)
            print(f"assistant-vm: unchanged admin save of {post}: {status}")
            if status != 200:
                refused.append((post, status, text[:300]))
        assert not refused, f"assistant-vm: an unchanged admin save is refused: {refused}"
        for get, post, field, value, key in (("/api/v1/auths/admin/config", "/api/v1/auths/admin/config", None, "ENABLE_MEMORIES", "memories.enable"),
                                             ("/api/v1/audio/config", "/api/v1/audio/config/update", "stt", "WHISPER_MODEL", "audio.stt.whisper_model")):
            status, text = api("GET", get, owner)
            saved = json.loads(text)
            changed = json.loads(text)
            if field:
                changed[field][value] = "tiny"
            else:
                changed[value] = not changed[value]
            status, text = api("POST", post, owner, changed)
            print(f"assistant-vm: admin save changing {value} at {post}: {status} {text[:300]}")
            assert status == 403 and key in text, f"assistant-vm: an admin changed a Nix-managed feature setting: {post} {status} {text[:300]}"
            status, text = api("GET", get, owner)
            assert status == 200 and json.loads(text) == saved, (
                f"assistant-vm: the refused save changed {get}: {status} {text[:300]}")


    def cgroup(path, name):
        return dict(line.split(" ", 1) for line in machine.succeed(f"cat /sys/fs/cgroup/{path}/{name}").splitlines())


    def memory_reading(label):
        for unit, capped in (("assistant.service", "assistant.service"), ("llama-cpp.service", "assistant-embeddings.slice")):
            path = show(unit, "ControlGroup")["ControlGroup"].lstrip("/")
            peak = int(show(unit, "MemoryPeak")["MemoryPeak"])
            cap = int(show(capped, "MemoryMax")["MemoryMax"])
            stat = cgroup(path, "memory.stat")
            events = cgroup(path, "memory.events")
            mib = {k: int(stat[k]) >> 20 for k in ("anon", "file")}
            print(f"assistant-vm: {label}: {unit} MemoryPeak {peak >> 20} MiB of {cap >> 20} MiB ({capped}), now {mib} MiB, oom_kill {events['oom_kill']}")
            assert events["oom_kill"].strip() == "0" and peak < cap, f"assistant-vm: {label}: {unit} hit MemoryMax: {peak} {events}"


    def knowledge(owner, stranger, name):
        failed = "assistant-vm: knowledge retrieval failed offline"
        try:
            machine.wait_until_succeeds(f"curl -fsS http://127.0.0.1:{EMBED}/health", timeout=180)
        except Exception as e:
            raise AssertionError(f"{failed}: the embedding server on {EMBED} is not healthy: {e}")
        listen = [line.split()[3] for line in machine.succeed(f"ss -Htln 'sport = :{EMBED}'").strip().splitlines()]
        assert listen == [f"127.0.0.1:{EMBED}"], f"assistant-vm: the embedding server is not on loopback only: {listen}"
        refused, _ = machine.execute(f"runuser -u nobody -- curl -sS -o /dev/null --max-time 10 http://127.0.0.1:{EMBED}/health")
        assert refused == 7, f"assistant-vm: a local user other than root and assistant reached the embedding server: curl exit {refused}"
        machine.succeed(f"runuser -u assistant -- curl -fsS -o /dev/null --max-time 10 http://127.0.0.1:{EMBED}/health")
        status, text = api("POST", "/api/v1/knowledge/create", owner, {"name": name, "description": "assistant-vm"})
        assert status == 200, f"{failed}: create {status} {text}"
        kb = json.loads(text)["id"]
        paragraphs = [
            "The spare key to the garden shed hangs on a brass hook behind the blue door in the hallway. " * 6,
            "Sourdough needs a ripe starter, flour, water and salt, folded every half hour and baked hot. " * 6,
            "Cykelkedjan oljades i mars, och däcken ska pumpas till fyra och en halv bar innan långa turer. " * 6,
        ]
        machine.succeed(f"printf %s {shlex.quote((chr(10) * 2).join(paragraphs))} > /tmp/{name}.txt")
        start = time.monotonic()
        out = machine.succeed(
            f"curl -s -w '\\n%{{http_code}}' -X POST -H 'Origin: {ORIGIN}' -H 'Cookie: token={owner}' "
            f"-F file=@/tmp/{name}.txt '{BASE}/api/v1/files/?process_in_background=false'"
        )
        text, _, status = out.rpartition("\n")
        assert int(status) == 200, f"{failed}: upload {status} {text}"
        file_id = json.loads(text)["id"]
        status, text = api("POST", f"/api/v1/knowledge/{kb}/file/add", owner, {"file_id": file_id})
        assert status == 200, f"{failed}: add {status} {text}"
        embedded = time.monotonic() - start
        for query, want, other in (("Var hänger reservnyckeln till förrådet?", "spare key", "Sourdough"),
                                   ("What pressure do the bicycle tyres need?", "Cykelkedjan", "spare key")):
            status, text = api("POST", "/api/v1/retrieval/query/collection", owner,
                               {"collection_names": [kb], "query": query, "k": 1})
            result = json.loads(text) if text.startswith("{") else {"detail": text}
            top = (result.get("documents") or [[""]])[0]
            print(f"assistant-vm: knowledge {name}: embedded in {embedded:.1f} s, {query!r} -> {top} {result.get('distances')}")
            assert status == 200 and len(top) == 1 and want in top[0] and other not in top[0], (
                f"{failed}: {query!r} did not retrieve {want!r}: {status} {text}")
        for method, path, body in (("GET", "/api/v1/knowledge/", None), ("GET", f"/api/v1/knowledge/{kb}", None),
                                   ("POST", "/api/v1/retrieval/query/collection",
                                    {"collection_names": [kb], "query": "spare key"})):
            got = api(method, path, stranger, body)[0]
            assert got == 401, f"assistant-vm: a pending user reaches the owner's knowledge at {path}: {got}"


    def admin_write(owner):
        status, text = api("GET", "/api/v1/configs/subagents", owner)
        form = json.loads(text)
        assert status == 200 and form["ENABLE_SUBAGENTS"] is False, (status, text)
        iterations = form["SUBAGENTS_MAX_ITERATIONS"]
        status, text = api("POST", "/api/v1/configs/subagents", owner, {**form, "SUBAGENTS_MAX_ITERATIONS": (iterations or 10) + 1})
        assert status == 200 and json.loads(text)["SUBAGENTS_MAX_ITERATIONS"] == (iterations or 10) + 1, (status, text)
        stored = machine.succeed(
            f"runuser -u assistant -- sqlite3 {DB} \"SELECT count(*) FROM config WHERE key='subagents.max_iterations'\""
        ).strip()
        assert stored == "0", "assistant-vm: an admin write reached the database"
        machine.succeed("systemctl restart assistant.service")
        serving()
        owner = signin("owner")["token"]
        status, text = api("GET", "/api/v1/configs/subagents", owner)
        assert status == 200 and json.loads(text)["SUBAGENTS_MAX_ITERATIONS"] == iterations, (
            f"assistant-vm: an admin write outlived a restart: {status} {text}")
        declared(owner)
        return owner


    def speech_to_text(owner):
        got = {}
        texts: dict[str, str] = {}
        for lang, words in (("en", "Hello, this is a test of the assistant."), ("sv", "Hej, vi testar assistenten idag.")):
            machine.succeed(f"espeak-ng -v {lang} -w /tmp/speech-{lang}.wav {shlex.quote(words)}")
            seconds = int(machine.succeed(f"stat -c %s /tmp/speech-{lang}.wav")) / 44100
            start = time.monotonic()
            out = machine.succeed(
                f"curl -s -w '\\n%{{http_code}}' -X POST -H 'Origin: {ORIGIN}' -H 'Cookie: token={owner}' "
                f"-F 'file=@/tmp/speech-{lang}.wav;type=audio/wav' {BASE}/api/v1/audio/transcriptions"
            )
            elapsed = time.monotonic() - start
            text, _, status = out.rpartition("\n")
            body = json.loads(text) if text.startswith("{") else {"detail": text}
            texts[lang] = str(body.get("text", ""))
            got[lang] = {"status": int(status), "body": body, "audio_s": round(seconds, 1), "elapsed_s": round(elapsed, 1)}
        peak = show("assistant.service", "MemoryPeak")["MemoryPeak"]
        stat = machine.succeed("cat /sys/fs/cgroup/system.slice/assistant.service/memory.stat")
        memory: dict[str, int] = {}
        for line in stat.splitlines():
            key, value = line.split(" ", 1)
            if key in ("anon", "file"):
                memory[key] = int(value)
        print(f"assistant-vm: speech to text {got}, MemoryPeak {peak}, after {memory}")
        assert got["en"]["status"] == 200 and "test" in texts["en"].lower(), (
            f"assistant-vm: speech to text failed offline: {got}")


    machine.start()
    machine.wait_for_unit("multi-user.target")

    with subtest("unit paths are the assistant's, none retired"):
        effective_paths()

    with subtest("first boot serves on loopback, closed to strangers"):
        serving()

    with subtest("empty database: a non-owner signing in first gets no admin and no access, the owner gets admin"):
        owner, stranger = first_signins()
        knowledge(owner, stranger, "notes")
        memory_reading("knowledge after boot")
        prompt_cut(owner)
        declared(owner)
        owner = signin_save(owner)
        retrieval_save(owner)
        owner = admin_write(owner)
        speech_to_text(owner)
        toggles_save(owner)
        speech_to_text(owner)
        knowledge(owner, stranger, "notes-after-voice")
        memory_reading("knowledge after voice")
        status, text = api("POST", "/api/v1/chats/new", owner, {"chat": {"title": "owner-only", "messages": []}})
        assert status == 200, (status, text)
        chat = json.loads(text)["id"]
        guarded(owner, stranger, chat)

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
        declared(signin("owner")["token"])
        assert machine.succeed("cat /var/lib/assistant/data/uploads/sentinel").strip() == "kept"
        after = snapshot()
        assert after == before, f"assistant-vm: a retired path changed:\n{before}\n{after}"

    with subtest("wipe, then restore the backup: the owner keeps data and admin, non-owners still nothing"):
        kept = users()
        machine.succeed("systemctl stop assistant.service && rm -rf /var/lib/assistant/data")
        machine.succeed("systemctl start assistant.service")
        serving()
        first_signins()
        machine.succeed("systemctl stop assistant.service && rm -rf /var/lib/assistant/data")
        machine.succeed("install -d -o assistant -g assistant -m 0700 /var/lib/assistant/data")
        machine.succeed("tar -xzf $(ls /var/lib/assistant-backup/assistant-*.tar.gz | head -1) -C /var/lib/assistant/data")
        machine.succeed("chown -R assistant:assistant /var/lib/assistant/data")
        machine.succeed("systemctl start assistant.service")
        serving()
        assert users() == kept, f"assistant-vm: the restore changed users:\n{kept}\n{users()}"
        owner = signin("owner")["token"]
        stranger = signin("stranger")["token"]
        assert users()[PEOPLE["stranger"]["email"]][0] == "pending", users()
        guarded(owner, stranger, chat)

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
