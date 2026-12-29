{
  acerPkgs,
  seed ? { },
}:
let
  port = 8095;
  search = 8888;
  stubPort = 8899;
  stubLink = "https://stub.invalid/nixos";
  snippet = "assistant-search-vm stub snippet";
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
  stub = acerPkgs.writeTextDir "results.json" (
    builtins.toJSON {
      results = [
        {
          url = stubLink;
          title = "Stub result";
          content = snippet;
        }
      ];
    }
  );
  tls =
    acerPkgs.runCommand "assistant-search-vm-idp-tls" { nativeBuildInputs = [ acerPkgs.openssl ]; }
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
  name = "assistant-search-vm";
  globalTimeout = 1500;

  nodes.machine =
    { config, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-search.nix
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
      services.searx.settings.engines = [
        {
          name = "assistant-search-stub";
          engine = "json_engine";
          shortcut = "stub";
          enable_http = true;
          categories = [ "general" ];
          search_url = "http://127.0.0.1:${toString stubPort}/results.json?q={query}";
          results_query = "results";
          url_query = "url";
          title_query = "title";
          content_query = "content";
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
              "assistant-search-vm-gateway.service"
            ];
            requires = [ "assistant-vm-idp.service" ];
            environment.SSL_CERT_FILE = "/etc/ssl/certs/ca-certificates.crt";
          };
          assistant-vm-idp = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig.ExecStart = "${issuer} https://${idp}/application/o/open-webui/ 443 ${tls}/cert.pem ${tls}/key.pem ${acerPkgs.writeText "people.json" (builtins.toJSON people)}";
          };
          assistant-search-vm-gateway = {
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              ExecStart = "${gateway} ${toString config.sam.fleet.listeners.gateway-api.port} /run/assistant-search-vm-gateway/requests.jsonl '${snippet}'";
              RuntimeDirectory = "assistant-search-vm-gateway";
            };
          };
          assistant-search-stub = {
            wantedBy = [ "multi-user.target" ];
            before = [ "searx.service" ];
            serviceConfig.ExecStart = "${acerPkgs.lib.getExe acerPkgs.python3} -m http.server --bind 127.0.0.1 --directory ${stub} ${toString stubPort}";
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
      SEARCH = "http://127.0.0.1:${toString search}/search"
      STUB = "${stubLink}"
      DB = "/var/lib/assistant/data/webui.db"
      GATEWAY_LOG = "/run/assistant-search-vm-gateway/requests.jsonl"
      ORIGIN = "https://chat.sammasak.dev"


      def api(method, path, token, body=None):
          data = f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body))} " if body is not None else ""
          out = machine.succeed(
              f"curl -s -m 60 -w '\\n%{{http_code}}' -X {method} -H 'Origin: {ORIGIN}' -H 'Cookie: token={token}' {data}{BASE}{path}"
          )
          text, _, status = out.rpartition("\n")
          return int(status), text


      def signin(who):
          return json.loads(machine.succeed(f"assistant-vm-signin {who} {PORT}"))["token"]


      def listening(unit):
          pid = machine.succeed(f"systemctl show -p MainPID --value {unit}").strip()
          lines = machine.succeed("ss -Htlnp; ss -Hulnp").strip().splitlines()
          return sorted(line.split()[3] for line in lines if f"pid={pid}," in line)


      machine.start()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("searx.service")
      machine.wait_until_succeeds(f"curl -sS -m5 -o /dev/null '{SEARCH}?q=probe'", timeout=300)

      with subtest("SearXNG listens on 127.0.0.1 only, with a key generated on the host"):
          got = listening("searx.service")
          assert got == ["127.0.0.1:${toString search}"], f"assistant-search-vm: SearXNG listens beyond loopback: {got}"
          mode = machine.succeed("stat -c '%a %U' /run/assistant-search.env").strip()
          assert mode == "600 root", f"assistant-search-vm: the secret file is readable beyond root: {mode}"
          machine.succeed("grep -Eqx 'SEARXNG_SECRET=[0-9a-f]{64}' /run/assistant-search.env")
          print("PASS: SearXNG on 127.0.0.1:${toString search} only; its key is 64 hex characters in a root-only file")

      with subtest("SearXNG answers format=json with the stub engine's result"):
          out = machine.succeed(f"curl -s -m 30 -w '\\n%{{http_code}}' '{SEARCH}?q=nixos&format=json'")
          text, _, status = out.rpartition("\n")
          assert status == "200", f"assistant-search-vm: SearXNG does not answer format=json: {status} {text[:200]}"
          links = [r.get("url") for r in json.loads(text)["results"]]
          assert STUB in links, f"assistant-search-vm: SearXNG's JSON lacks the stub result: {links}"
          print(f"PASS: format=json answers 200 with {links}; unresponsive: {json.loads(text).get('unresponsive_engines')}")

      with subtest("exactly the declared general engines besides the stub are enabled"):
          engines = json.loads(machine.succeed("curl -fsS -m 30 http://127.0.0.1:${toString search}/config"))["engines"]
          general = sorted(e["name"] for e in engines
                           if e["enabled"] and "general" in e["categories"] and e["name"] != "assistant-search-stub")
          assert general == ["bing", "mwmbl", "seznam"], f"assistant-search-vm: the enabled general engines are not exactly the declared three: {general}"
          print(f"PASS: general engines enabled: {general}")

      with subtest("only root and the assistant user open SearXNG's port"):
          status, out = machine.execute(f"runuser -u nobody -- curl -sS -m5 -o /dev/null '{SEARCH}?q=x' 2>&1")
          assert status == 7, f"assistant-search-vm: a non-assistant user reached SearXNG: {status} {out}"
          machine.succeed(f"runuser -u assistant -- curl -fsS -m 30 -o /dev/null '{SEARCH}?q=x&format=json'")
          print("PASS: nobody is reset, the assistant user connects")

      with subtest("Open WebUI declares web search on, engine searxng, at the loopback URL"):
          machine.wait_until_succeeds(f"curl -fsS {BASE}/health", timeout=900)
          owner = signin("owner")
          stranger = signin("stranger")
          status, text = api("GET", "/api/config", owner)
          assert status == 200 and json.loads(text)["features"]["enable_web_search"] is True, (
              f"assistant-search-vm: web search is not on in Open WebUI's config: {status} {text[:300]}")
          status, text = api("GET", "/api/v1/retrieval/config", owner)
          web = json.loads(text)["web"]
          got = {k: web.get(k) for k in ("ENABLE_WEB_SEARCH", "WEB_SEARCH_ENGINE", "SEARXNG_QUERY_URL",
                                          "WEB_SEARCH_RESULT_COUNT", "BYPASS_WEB_SEARCH_WEB_LOADER",
                                          "BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL")}
          want = {"ENABLE_WEB_SEARCH": True, "WEB_SEARCH_ENGINE": "searxng", "SEARXNG_QUERY_URL": SEARCH,
                  "WEB_SEARCH_RESULT_COUNT": 3, "BYPASS_WEB_SEARCH_WEB_LOADER": True,
                  "BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL": True}
          assert status == 200 and got == want, f"assistant-search-vm: Open WebUI's web search config differs: {got}"
          status, text = api("GET", "/api/v1/configs/models/defaults", owner)
          mode = json.loads(text).get("DEFAULT_FUNCTION_CALLING")
          assert mode == "native", f"assistant-search-vm: chats do not default to native function calling: {text}"
          print(f"PASS: {got}")

      with subtest("the owner's web search returns the stub result through SearXNG"):
          status, text = api("POST", "/api/v1/retrieval/process/web/search", owner, {"queries": ["nixos"]})
          assert status == 200, f"assistant-search-vm: the owner's web search failed: {status} {text[:300]}"
          links = [i.get("link") for i in json.loads(text)["items"]]
          assert links == [STUB], f"assistant-search-vm: the owner's web search did not return the stub result: {links}"
          print(f"PASS: owner searched, got {links}")

      with subtest("a chat with web search on under native function calling makes one model request carrying the results"):
          machine.succeed(f"touch {GATEWAY_LOG}")
          before = len(machine.succeed(f"cat {GATEWAY_LOG}").splitlines())
          status, text = api("POST", "/api/chat/completions", owner, {
              "model": "fake", "stream": False, "features": {"web_search": True},
              "messages": [{"role": "user", "content": "nixos"}]})
          assert status == 200, f"assistant-search-vm: a chat with web search on failed: {status} {text[:300]}"
          sent = [json.loads(line) for line in machine.succeed(f"cat {GATEWAY_LOG}").splitlines()[before:]]
          assert len(sent) == 1 and sent[0]["marked"], (
              f"assistant-search-vm: a web search under native function calling did not reach the model as one request with its results: {sent}")
          print(f"PASS: one model request with the stub snippet: {sent}")

      with subtest("an unchanged admin save of web search passes, one that changes a Nix-managed key is refused and changes nothing"):
          managed = json.loads(machine.succeed("cat ${nodes.machine.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG}"))
          print(f"assistant-search-vm: managed keys {managed}")
          search = ["models.default_params", "web.search.bypass_embedding_and_retrieval", "web.search.bypass_web_loader",
                    "web.search.enable", "web.search.engine", "web.search.result_count", "web.search.searxng_query_url"]
          assert set(search) <= set(managed), f"assistant-search-vm: the managed list lacks a web search key: {managed}"
          status, text = api("GET", "/api/v1/retrieval/config", owner)
          assert status == 200, f"assistant-search-vm: the owner cannot read the retrieval configuration: {status}"
          before = json.loads(text)["web"]
          status, text = api("POST", "/api/v1/retrieval/config/update", owner, {"web": before})
          print(f"assistant-search-vm: unchanged admin save of web search: {status} {text[:300]}")
          assert status == 200, f"assistant-search-vm: an unchanged admin save of web search is refused: {status} {text[:300]}"
          status, text = api("GET", "/api/v1/retrieval/config", owner)
          assert status == 200 and json.loads(text)["web"] == before, (
              f"assistant-search-vm: an unchanged admin save changed the web search configuration: {status} {text[:300]}")
          status, text = api("POST", "/api/v1/retrieval/config/update", owner, {"web": dict(before, WEB_SEARCH_RESULT_COUNT=5)})
          print(f"assistant-search-vm: admin save of WEB_SEARCH_RESULT_COUNT=5: {status} {text[:300]}")
          assert status == 403 and "web.search.result_count" in text, (
              f"assistant-search-vm: an admin changed a Nix-managed web search setting: {status} {text[:300]}")
          status, text = api("GET", "/api/v1/retrieval/config", owner)
          after = json.loads(text)["web"]
          assert status == 200 and after == before and after["WEB_SEARCH_RESULT_COUNT"] == 3, (
              f"assistant-search-vm: the refused save changed the web search configuration: {status} {after.get('WEB_SEARCH_RESULT_COUNT')}")
          status, text = api("POST", "/api/v1/retrieval/process/web/search", owner, {"queries": ["nixos"]})
          links = [i.get("link") for i in json.loads(text)["items"]] if status == 200 else []
          assert links == [STUB], f"assistant-search-vm: web search failed after a refused save: {status} {links}"
          print("PASS: unchanged save 200 and unchanged; managed change 403 naming web.search.result_count and unchanged; search still returns the stub")

      with subtest("a pending or user-role account cannot search"):
          status, _ = api("POST", "/api/v1/retrieval/process/web/search", stranger, {"queries": ["nixos"]})
          assert status == 401, f"assistant-search-vm: a pending account searched the web: {status}"
          machine.succeed(f"runuser -u assistant -- sqlite3 {DB} \"UPDATE user SET role='user' WHERE email='stranger@example.test'\"")
          status, text = api("POST", "/api/v1/retrieval/process/web/search", stranger, {"queries": ["nixos"]})
          assert status == 403, f"assistant-search-vm: a non-admin user searched the web: {status} {text[:200]}"
          print("PASS: pending 401, user 403")

      with subtest("SearXNG runs in its own expendable slice, its memory peak under the slice's cap"):
          unit = dict(line.split("=", 1) for line in machine.succeed(
              "systemctl show searx.service -p MemoryPeak -p Slice -p OOMScoreAdjust").strip().splitlines())
          cap = int(machine.succeed("systemctl show assistant-search.slice -p MemoryMax --value").strip())
          peak = int(unit["MemoryPeak"])
          print(f"READING: searx.service MemoryPeak {peak} bytes ({peak // 1048576}M), assistant-search.slice MemoryMax {cap // 1048576}M")
          assert unit["Slice"] == "assistant-search.slice" and unit["OOMScoreAdjust"] == "500", (
              f"assistant-search-vm: SearXNG is not in its expendable slice: {unit}")
          assert peak < cap, f"assistant-search-vm: SearXNG peaked at its cap: {peak} {cap}"
          apeak = int(machine.succeed("systemctl show assistant.service -p MemoryPeak --value").strip())
          acap = int(machine.succeed("systemctl show assistant.service -p MemoryMax --value").strip())
          print(f"READING: assistant.service MemoryPeak {apeak} bytes ({apeak // 1048576}M), MemoryMax {acap // 1048576}M")
          assert apeak < acap, f"assistant-search-vm: the assistant peaked at its cap: {apeak} {acap}"
    '';
}
