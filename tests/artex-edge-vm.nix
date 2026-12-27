{
  pkgs,
  lib,
  acer,
  routes,
}:
let
  domain = "artex.sammasak.dev";
  edgeAddress = "192.168.10.110";
  asusAddress = "192.168.10.113";
  clientAddress = "192.168.10.50";
  outsideEdge = "10.0.5.1";
  outsideClient = "10.0.5.2";
  port = 11541;
  ownerUidFixture = "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff";
  policy = lib.concatStringsSep "; " [
    "default-src 'self'"
    "script-src 'self' 'unsafe-inline'"
    "style-src 'self' 'unsafe-inline'"
    "img-src 'self' data:"
    "font-src 'self'"
    "connect-src 'self'"
    "frame-src 'none'"
    "object-src 'none'"
    "worker-src 'none'"
    "base-uri 'self'"
    "form-action 'self'"
    "frame-ancestors 'self'"
  ];
  instance =
    path:
    lib.concatMapStringsSep "/" (s: if lib.hasPrefix "{" s then "1" else s) (lib.splitString "/" path);
  plan = pkgs.writeText "artex-edge-plan.json" (
    builtins.toJSON {
      inherit policy;
      served = map (r: [
        r.method
        (instance r.path)
      ]) (lib.filter (r: r.served) routes);
      refused = map (r: [
        r.method
        (instance r.path)
      ]) (lib.filter (r: !r.served) routes);
    }
  );
  backend = pkgs.writers.writePython3 "artex-backend-fixture" { } ''
    import http.server


    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self):
            with open("/tmp/backend.log", "a") as seen:
                seen.write(f"{self.command} {self.path}\n")
            users = self.headers.get_all("X-Authentik-Username") or []
            with open("/tmp/backend-user.log", "a") as seen:
                seen.write(f"{self.path} {','.join(users)}\n")
            uids = self.headers.get_all("X-Authentik-Uid") or []
            with open("/tmp/backend-uid.log", "a") as seen:
                seen.write(f"{self.path} {','.join(uids)}\n")
            body = b"{}" if self.path.startswith("/api/") else b"<html></html>"
            self.send_response(200)
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = answer


    http.server.ThreadingHTTPServer(
        ("${asusAddress}", ${toString port}), Handler).serve_forever()
  '';
  authStub = pkgs.writers.writePython3 "authentik-stub" { } ''
    import http.server

    UID = "${ownerUidFixture}"


    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            cookie = self.headers.get("Cookie", "")
            if self.path.startswith("/outpost.goauthentik.io/auth/caddy"):
                if "authentik_proxy=nouser" in cookie:
                    self.send_response(200)
                elif "authentik_proxy=ok" in cookie:
                    self.send_response(200)
                    self.send_header("X-Authentik-Username", "owner")
                    self.send_header("X-Authentik-Uid", UID)
                else:
                    self.send_response(302)
                    self.send_header(
                        "Location",
                        "https://auth.sammasak.dev/application/o/authorize/")
            else:
                self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()


    http.server.HTTPServer(("127.0.0.1", 9000), Handler).serve_forever()
  '';
  prober = pkgs.writers.writePython3 "artex-edge-prober" { } ''
    import http.client
    import json
    import sys

    host = sys.argv[1]
    cookie = sys.argv[2]
    extra = json.loads(sys.argv[3]) if len(sys.argv) > 3 else []
    out = []
    for method, path in json.load(sys.stdin):
        conn = http.client.HTTPConnection(host, 80, timeout=10)
        conn.putrequest(method, path, skip_host=True,
                        skip_accept_encoding=True)
        conn.putheader("Host", "${domain}")
        if cookie:
            conn.putheader("Cookie", cookie)
        for name, value in extra:
            conn.putheader(name, value)
        conn.putheader("Content-Length", "0")
        conn.endheaders()
        r = conn.getresponse()
        r.read()
        out.append({
            "method": method,
            "path": path,
            "status": r.status,
            "csp": r.headers.get_all("Content-Security-Policy") or [],
            "location": r.headers.get("Location"),
        })
        conn.close()
    json.dump(out, sys.stdout)
  '';
  lan = vlans: addresses: {
    virtualisation.vlans = vlans;
    networking = {
      useDHCP = false;
      interfaces = lib.listToAttrs (
        lib.imap1 (
          i: a: lib.nameValuePair "eth${toString i}" { ipv4.addresses = lib.mkForce [ a ]; }
        ) addresses
      );
    };
  };
  edgeFirewall = acer.systemd.services.artex-edge-firewall;
in
pkgs.testers.runNixOSTest {
  name = "artex-edge-vm";
  globalTimeout = 1200;

  nodes = {
    edge = {
      imports = [
        (lan
          [
            1
            2
          ]
          [
            {
              address = edgeAddress;
              prefixLength = 24;
            }
            {
              address = outsideEdge;
              prefixLength = 24;
            }
          ]
        )
      ];
      networking.firewall.allowedTCPPorts = [ 80 ];
      environment.systemPackages = [
        pkgs.curl
        pkgs.nftables
      ];
      services.caddy = {
        enable = true;
        inherit (acer.services.caddy) package user extraConfig;
        virtualHosts."http://${domain}".extraConfig =
          acer.services.caddy.virtualHosts.${domain}.extraConfig;
      };
      systemd.services.authentik-stub = {
        wantedBy = [ "multi-user.target" ];
        before = [ "caddy.service" ];
        serviceConfig.ExecStart = authStub;
      };
      systemd.services.artex-edge-firewall = {
        inherit (edgeFirewall) description wantedBy reloadIfChanged;
        serviceConfig = {
          inherit (edgeFirewall.serviceConfig)
            Type
            RemainAfterExit
            ExecStart
            ExecReload
            ExecStop
            ;
        };
      };
    };

    asus = {
      imports = [
        (lan
          [ 1 ]
          [
            {
              address = asusAddress;
              prefixLength = 24;
            }
          ]
        )
      ];
      networking.firewall.allowedTCPPorts = [ port ];
      systemd.services.artex-backend = {
        wantedBy = [ "multi-user.target" ];
        serviceConfig = {
          ExecStart = backend;
          Restart = "on-failure";
          RestartSec = 1;
        };
      };
    };

    client = {
      imports = [
        (lan
          [
            1
            2
          ]
          [
            {
              address = clientAddress;
              prefixLength = 24;
            }
            {
              address = outsideClient;
              prefixLength = 24;
            }
          ]
        )
      ];
    };

  };

  testScript = ''
    import json
    import os

    os.chdir(os.environ.get("TMPDIR", "/tmp"))

    plan = json.loads(open("${plan}").read())
    policy = plan["policy"]
    served = plan["served"]
    refused = plan["refused"]
    signed = "authentik_proxy=ok"


    def probe(requests, cookie=signed, host="${edgeAddress}", headers=()):
        with open("req.json", "w") as f:
            json.dump(requests, f)
        client.copy_from_host(os.path.abspath("req.json"), "/tmp/req.json")
        extra = json.dumps(list(headers))
        return json.loads(client.succeed(
            f"${prober} {host} '{cookie}' '{extra}' < /tmp/req.json"))


    def backend_log():
        return asus.succeed("cat /tmp/backend.log 2>/dev/null || true").splitlines()


    def variants(method, path):
        head, _, tail = path.rpartition("/")
        return [
            [method, f"{head}%2F{tail}"],
            [method, path.replace("/api/", "/api//", 1)],
            [method, "/api/zz/.." + path[len("/api"):]],
            [method, path + "/"],
            [method, path.upper()],
        ]


    start_all()
    asus.wait_for_unit("artex-backend.service")
    asus.wait_for_open_port(${toString port}, "${asusAddress}")
    edge.wait_for_unit("artex-edge-firewall.service")
    edge.wait_for_unit("authentik-stub.service")
    edge.wait_for_unit("caddy.service")
    edge.wait_for_open_port(80)
    client.wait_until_succeeds("ping -c1 -W1 ${edgeAddress}")

    with subtest("signed out, every request is sent to Authentik and the backend sees nothing"):
        sample = [["GET", "/"], ["GET", "/api/ready"], ["POST", "/api/tasks"]] + refused[:5]
        got = probe(sample, cookie="")
        wrong = [r for r in got if r["status"] != 302 or not (r["location"] or "").startswith("https://auth.sammasak.dev/")]
        assert not wrong, wrong
        assert backend_log() == [], backend_log()
        print(f"PASS: {len(got)} signed-out requests answer 302 to Authentik, backend log empty")

    with subtest("signed in, each served route's instance reaches the backend as sent"):
        ui = [["GET", "/"], ["GET", "/dashboard"], ["GET", "/_next/static/x.js"]]
        sent = served + ui
        got = probe(sent)
        wrong = [r for r in got if r["status"] != 200]
        assert not wrong, wrong
        assert backend_log() == [f"{m} {p}" for m, p in sent], backend_log()
        asus.succeed("rm -f /tmp/backend.log")
        print(f"PASS: {len(served)} served routes and {len(ui)} UI paths reach the backend verbatim")

    with subtest("refused routes and five variants answer 404 at the edge"):
        sent = []
        for m, p in refused:
            sent += [[m, p]] + variants(m, p)
        for m, p in served:
            sent += variants(m, p)
        got = probe(sent)
        wrong = [r for r in got if r["status"] != 404]
        assert not wrong, wrong[:20]
        assert backend_log() == [], backend_log()[:20]
        print(f"PASS: {len(refused)} refused routes, their variants and the served routes' variants, {len(got)} requests, all 404, backend log empty")

    with subtest("exactly one Content-Security-Policy, the amendment's, on a UI page and an API answer"):
        got = probe([["GET", "/"], ["GET", "/api/ready"], ["DELETE", "/api/tasks/1"]])
        wrong = [r for r in got if r["csp"] != [policy]]
        assert not wrong, wrong
        asus.succeed("rm -f /tmp/backend.log")
        print("PASS: one CSP header with the exact value on /, /api/ready and a refused route's 404")

    with subtest("a source outside the LAN is refused"):
        got = probe([["GET", "/"], ["GET", "/api/ready"]], host="${outsideEdge}")
        assert [r["status"] for r in got] == [403, 403], got
        assert backend_log() == [], backend_log()
        print("PASS: requests from ${outsideClient} answer 403, backend log empty")

    with subtest("on the edge only Caddy's user opens the artex-ui listener"):
        url = "http://${asusAddress}:${toString port}/api/ready"
        edge.fail(f"curl -sf -m5 {url}")
        edge.fail(f"runuser -u nobody -- curl -sf -m5 {url}")
        assert backend_log() == [], backend_log()
        edge.succeed(f"runuser -u ${acer.services.caddy.user} -- curl -sf -m5 {url}")
        assert backend_log() == ["GET /api/ready"], backend_log()
        print("PASS: root and nobody are reset on the edge, ${acer.services.caddy.user} reaches the listener")

    with subtest("the upstream gets the outpost's X-Authentik-Username, never the browser's"):
        asus.succeed("rm -f /tmp/backend.log /tmp/backend-user.log")
        forged = [["X-Authentik-Username", "claude-coordinator"],
                  ["x-authentik-username", "sammasak"],
                  ["X-AUTHENTIK-USERNAME", "sammasak"]]
        status = [["GET", "/api/auth/status"]]
        got = probe(status, headers=forged) + probe(status, cookie="authentik_proxy=nouser", headers=forged)
        assert [r["status"] for r in got] == [200, 200], got
        seen = asus.succeed("cat /tmp/backend-user.log").splitlines()
        assert seen == ["/api/auth/status owner", "/api/auth/status "], seen
        asus.succeed("rm -f /tmp/backend.log /tmp/backend-user.log")
        got = probe(status + [["GET", "/"]], cookie="", headers=forged)
        wrong = [r for r in got if r["status"] != 302 or not (r["location"] or "").startswith("https://auth.sammasak.dev/")]
        assert not wrong, wrong
        assert backend_log() == [], backend_log()
        print("PASS: a forged X-Authentik-Username in any case never reaches the upstream: signed in it carries the "
              "outpost's value alone, with none from the outpost it carries none, signed out it is a 302 to Authentik")

    with subtest("the upstream gets the outpost's X-Authentik-Uid, never the browser's"):
        asus.succeed("rm -f /tmp/backend.log /tmp/backend-user.log /tmp/backend-uid.log")
        forged = [["X-Authentik-Uid", "a" * 64],
                  ["x-authentik-uid", "b" * 64],
                  ["X-AUTHENTIK-UID", "c" * 64]]
        status = [["GET", "/api/auth/status"]]
        got = probe(status, headers=forged) + probe(status, cookie="authentik_proxy=nouser", headers=forged)
        assert [r["status"] for r in got] == [200, 200], got
        seen = asus.succeed("cat /tmp/backend-uid.log").splitlines()
        assert seen == ["/api/auth/status ${ownerUidFixture}", "/api/auth/status "], seen
        asus.succeed("rm -f /tmp/backend.log /tmp/backend-user.log /tmp/backend-uid.log")
        got = probe(status + [["GET", "/"]], cookie="", headers=forged)
        wrong = [r for r in got if r["status"] != 302 or not (r["location"] or "").startswith("https://auth.sammasak.dev/")]
        assert not wrong, wrong
        assert backend_log() == [], backend_log()
        print("PASS: a forged X-Authentik-Uid in any case never reaches the upstream: signed in it carries the "
              "outpost's uid alone, with none from the outpost it carries none, signed out it is a 302 to Authentik")
  '';
}
