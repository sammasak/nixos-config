{
  config,
  lib,
  withSystem,
  ...
}:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  asus = config.flake.nixosConfigurations.asus-b460m.config;
  site = "artex.${acer.sam.fleet.domain}";
  artexEnv = asus.containers.artex.config.systemd.services.artex.environment;
  policy = lib.head (
    builtins.match ''.*header >Content-Security-Policy "([^"]*)".*''
      acer.services.caddy.virtualHosts.${site}.extraConfig
  );
  refused = lib.findFirst (
    r: !r.served && r.method == "GET"
  ) null (lib.importJSON ../modules/homelab/artex-routes.json).routes;
  expected = {
    url = "https://${site}";
    auth = "https://auth.${acer.sam.fleet.domain}/";
    inherit policy;
    provider = artexEnv.ARTEX_LLM_PROVIDER;
    baseUrl = artexEnv.ARTEX_LLM_BASE_URL;
    refused = lib.concatMapStringsSep "/" (s: if lib.hasPrefix "{" s then "1" else s) (
      lib.splitString "/" refused.path
    );
  };
in
{
  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    let
      artex =
        pkgs.writers.writePython3Bin "artex-live"
          {
            flakeIgnore = [
              "E501"
              "W503"
            ];
          }
          ''
            import http.client
            import json
            import os
            import pathlib
            import sys
            import urllib.parse

            E = json.loads(${builtins.toJSON (builtins.toJSON expected)})
            url = urllib.parse.urlsplit(os.environ.get("ARTEX_LIVE_URL", E["url"]))
            state = pathlib.Path(os.environ.get(
                "ARTEX_LIVE_STATE",
                pathlib.Path.home()
                / ".local/share/claude-playwright-login/state.json"))
            host = urllib.parse.urlsplit(E["url"]).hostname
            failed = []


            def say(ok, what):
                print(("PASS: " if ok else "FAIL: ") + what)
                if not ok:
                    failed.append(what)


            def get(path, cookie=None, token=None):
                kind = http.client.HTTPSConnection
                if url.scheme == "http":
                    kind = http.client.HTTPConnection
                conn = kind(url.netloc, timeout=20)
                headers = {"Host": host}
                if cookie:
                    headers["Cookie"] = cookie
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                try:
                    conn.request("GET", path, headers=headers)
                    r = conn.getresponse()
                    return r.status, r.headers, r.read()
                except OSError as e:
                    return None, {}, repr(e).encode()
                finally:
                    conn.close()


            def session():
                try:
                    saved = json.loads(state.read_text())
                except (OSError, ValueError):
                    return None, None
                jar = []
                for c in saved.get("cookies", []):
                    d = c.get("domain", "").lstrip(".")
                    if host == d or host.endswith("." + d):
                        jar.append(f"{c['name']}={c['value']}")
                token = next((c.split("=", 1)[1] for c in jar
                              if c.startswith("artex_token=")), None)
                for o in saved.get("origins", []):
                    if urllib.parse.urlsplit(o.get("origin", "")).hostname == host:
                        for item in o.get("localStorage", []):
                            if item.get("name") == "artex_token":
                                token = token or item.get("value")
                return "; ".join(jar) or None, token


            def body(raw):
                try:
                    return json.loads(raw)
                except ValueError:
                    return None


            status, headers, _ = get("/")
            where = headers.get("Location", "") if status else ""
            say(status == 302 and where.startswith(E["auth"]),
                f"signed out, / answers {status} to {where[:40]!r}")

            cookie, token = session()
            if not cookie:
                say(False, f"no signed-in session for {host} in {state}")
                sys.exit(1)

            status, headers, raw = get("/api/ready", cookie)
            say(status == 200 and body(raw) == {"ready": True},
                f"/api/ready answers {status}")
            csp = headers.get_all("Content-Security-Policy") if status else None
            say(csp == [E["policy"]],
                f"/api/ready carries one CSP, the edge's ({len(csp or [])} seen)")
            status, _, raw = get("/api/health", cookie)
            say(status == 200 and body(raw) == {"ok": True},
                f"/api/health answers {status}")
            status, _, _ = get(E["refused"], cookie)
            say(status == 404, f"refused GET {E['refused']} answers {status}")
            status, _, raw = get("/api/llm", cookie, token)
            llm = body(raw) if status == 200 else None
            llm = llm if isinstance(llm, dict) else {}
            got = {k: llm.get(k) for k in ("provider", "base_url")}
            say(llm.get("configured") is True
                and got == {"provider": E["provider"], "base_url": E["baseUrl"]},
                f"/api/llm answers {status}: {got}")
            sys.exit(1 if failed else 0)
          '';
    in
    {
      lenovo.factory-outcomes = pkgs.writeScriptBin "factory-outcomes" ''
        #!${lib.getExe pkgs.gawk} -f
        BEGIN { ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2 }
        $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
        $1 == "factory_outcomes_source_failed{source=\"nixos-config\"}" && $2 == 1 { bad = 1 }
        END { exit !(last != "" && systime() - last <= 900 && !bad) }
      '';
      acer-swift = { inherit artex; };
      asus-b460m = { inherit artex; };
    }
  );
}
