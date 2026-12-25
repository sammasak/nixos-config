{ config, lib, ... }:
let
  inherit (config.flake.liveChecks.acer-swift) artex;
  acer = config.flake.nixosConfigurations.acer-swift.config;
  site = "artex.${acer.sam.fleet.domain}";
  policy = lib.head (
    builtins.match ''.*header >Content-Security-Policy "([^"]*)".*''
      acer.services.caddy.virtualHosts.${site}.extraConfig
  );
  baseUrl =
    config.flake.nixosConfigurations.asus-b460m.config.containers.artex.config.systemd.services.artex.environment.ARTEX_LLM_BASE_URL;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      fixture = pkgs.writers.writePython3 "artex-site-fixture" { flakeIgnore = [ "E501" ]; } ''
        import http.server
        import json
        import sys

        mode = sys.argv[1]
        POLICY = ${builtins.toJSON policy}
        LLM = {"configured": True, "provider": "ollama", "base_url": ${builtins.toJSON baseUrl}}
        if mode == "other-model":
            LLM = {**LLM, "provider": "openai", "base_url": "https://api.openai.com/v1"}
        ANSWERS = {"/api/ready": {"ready": True}, "/api/health": {"ok": True}, "/api/llm": LLM}


        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, status, body=None, headers=()):
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if mode == "before":
                    self.reply(404)
                    return
                if "authentik_proxy" not in self.headers.get("Cookie", ""):
                    self.reply(302, headers=[("Location", "https://auth.sammasak.dev/flow")])
                    return
                csp = [("Content-Security-Policy", POLICY)]
                if self.path not in ANSWERS:
                    self.reply(404, headers=csp)
                elif self.path == "/api/llm" and self.headers.get("Authorization") != "Bearer fixture-token":
                    self.reply(401, {"error": "Unauthorized"}, csp)
                else:
                    self.reply(200, ANSWERS[self.path], csp)


        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        print(server.server_address[1], flush=True)
        server.serve_forever()
      '';
      state = pkgs.writeText "playwright-state.json" (
        builtins.toJSON {
          cookies = [
            {
              name = "authentik_proxy_fixture";
              value = "fixture";
              domain = ".sammasak.dev";
              path = "/";
            }
          ];
          origins = [
            {
              origin = "https://${site}";
              localStorage = [
                {
                  name = "artex_token";
                  value = "fixture-token";
                }
              ];
            }
          ];
        }
      );
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        artex-live-fixture = pkgs.runCommand "artex-live-fixture" { } ''
          run() {
            mode=$1 want=$2 st=$3
            ${fixture} "$mode" > port.$mode &
            pid=$!
            for _ in $(seq 50); do [ -s port.$mode ] && break; sleep 0.1; done
            set +e
            ARTEX_LIVE_URL=http://127.0.0.1:$(cat port.$mode) ARTEX_LIVE_STATE=$st \
              ${lib.getExe artex} acer-swift > out.$mode 2>&1
            rc=$?
            set -e
            kill $pid
            cat out.$mode
            if [ "$want" = pass ] && [ $rc -ne 0 ]; then echo "artex-live-fixture: $mode should pass" >&2; exit 1; fi
            if [ "$want" = fail ] && [ $rc -eq 0 ]; then echo "artex-live-fixture: $mode should fail" >&2; exit 1; fi
            echo "PASS: $mode exits $rc as expected ($want)"
          }
          run before fail ${state}
          run deployed pass ${state}
          run other-model fail ${state}
          run deployed fail /nonexistent
          touch $out
        '';
      };
    };
}
