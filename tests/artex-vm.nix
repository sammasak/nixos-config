{
  pkgs,
  asus,
  rules,
}:
let
  inherit (pkgs) lib;
  deployed = lib.mapAttrs (_: lib.mkForce) (
    removeAttrs asus.containers.artex [
      "config"
      "pkgs"
      "nixpkgs"
      "specialArgs"
      "flake"
    ]
  );
  vmOnly = {
    virtualisation = {
      memorySize = 2048;
      cores = 2;
      useNixStoreImage = true;
      writableStore = false;
    };
    boot.kernel.sysctl."net.ipv4.ip_forward" = 1;
    systemd.tmpfiles.rules = [ "f /nix/var/nix/db/db.sqlite 0644 root root" ];
    services.openssh = {
      enable = true;
      openFirewall = false;
    };
  };
  asusAddress = "192.168.10.113";
  edgeAddress = "192.168.10.110";
  otherAddress = "192.168.10.235";
  prometheusAddress = "192.168.10.137";
  guest = "10.234.0.2";
  hostEnd = "10.234.0.1";
  stem = (import ../modules/homelab/paddock-arms.nix).served.stem;
  inherit (asus.homelab.artex) edgeUsers;
  paddockFixture = pkgs.writers.writePython3 "paddock-fixture" { } ''
    import http.server
    import json

    MODEL = "${stem}"
    MODELS = {"object": "list", "data": [{"id": MODEL, "object": "model"}]}
    REPLY = {
        "id": "fixture",
        "object": "chat.completion",
        "created": 0,
        "model": MODEL,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": "OK"},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1,
                  "total_tokens": 2},
    }


    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def record(self):
            with open("/tmp/paddock-fixture.log", "a") as log:
                log.write(
                    f"{self.client_address[0]} {self.command} {self.path}\n")

        def do_GET(self):
            self.record()
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self.answer(MODELS)

        def do_POST(self):
            self.record()
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            self.answer(REPLY)


    http.server.HTTPServer(("${asusAddress}", 11540), Handler).serve_forever()
  '';
  sink = name: listen: {
    description = "Sink ${name}: logs any packet it receives";
    wantedBy = [ "multi-user.target" ];
    serviceConfig.ExecStart = "${lib.getExe pkgs.socat} -d -d -u ${listen},fork,reuseaddr OPEN:/tmp/sink-${name},creat,append";
  };
  lan = address: {
    virtualisation.vlans = [ 1 ];
    networking = {
      useDHCP = false;
      interfaces.eth1.ipv4.addresses = lib.mkForce address;
    };
  };
in
pkgs.testers.runNixOSTest {
  name = "artex-vm";
  globalTimeout = 1500;

  nodes.asus =
    { lib, ... }:
    {
      imports = [
        ../modules/core/fleet.nix
        ../modules/core/network.nix
        ../modules/homelab/artex.nix
        (lan [
          {
            address = asusAddress;
            prefixLength = 24;
          }
        ])
        vmOnly
      ];
      options.sam = {
        profile.hostname = lib.mkOption { type = lib.types.str; };
        desktop.enable = lib.mkEnableOption "desktop";
      };
      config = {
        sam.profile.hostname = "asus-b460m";
        networking.networkmanager.enable = lib.mkForce false;
        homelab.artex.enable = true;
        containers.artex = deployed;
        environment.systemPackages = with pkgs; [
          curl
          dig
          iputils
          jq
          nftables
        ];
        systemd.services = {
          paddock-fixture = {
            description = "A fake OpenAI-compatible model endpoint at Paddock's listener";
            wantedBy = [ "multi-user.target" ];
            after = [ "network-online.target" ];
            wants = [ "network-online.target" ];
            unitConfig.StartLimitIntervalSec = 0;
            serviceConfig = {
              ExecStart = paddockFixture;
              Restart = "on-failure";
              RestartSec = 1;
            };
          };
          artex-run-fixture = {
            description = "A later per-run container's unit, as far as its Conflicts";
            conflicts = [ "container@artex.service" ];
            serviceConfig = {
              Type = "oneshot";
              RemainAfterExit = true;
              ExecStart = "${pkgs.coreutils}/bin/true";
            };
          };
          sink-tcp = sink "tcp" "TCP-LISTEN:9100";
          sink-udp = sink "udp" "UDP-RECVFROM:53";
        };
      };
    };

  nodes.edge = {
    imports = [
      (lan [
        {
          address = edgeAddress;
          prefixLength = 24;
        }
        {
          address = otherAddress;
          prefixLength = 24;
        }
        {
          address = prometheusAddress;
          prefixLength = 24;
        }
      ])
    ];
    networking.firewall.enable = false;
    environment.systemPackages = [ pkgs.curl ];
    systemd.services = {
      sink-tcp = sink "tcp" "TCP-LISTEN:80";
      sink-udp = sink "udp" "UDP-RECVFROM:53";
    };
  };

  testScript = ''
    import difflib
    import json
    import re
    from datetime import timedelta

    T = timedelta(seconds=60)
    GUEST = "${guest}"
    HOST_END = "${hostEnd}"
    ASUS = "${asusAddress}"
    EDGE = "${edgeAddress}"
    OTHER = "${otherAddress}"
    PROM = "${prometheusAddress}"
    CURL = "${lib.getExe pkgs.curl}"
    DIG = "${lib.getExe' pkgs.dig "dig"}"
    PING = "${lib.getExe' pkgs.iputils "ping"}"
    IP = "${lib.getExe' pkgs.iproute2 "ip"}"
    SS = "${lib.getExe' pkgs.iproute2 "ss"}"


    UNIT_ENV = {
        "ARTEX_EDGE_PEERS", "ARTEX_EDGE_USERS", "ARTEX_EDGE_USER_HEADER",
        "ARTEX_INTENT_BUDGET_TOKENS", "ARTEX_INTENT_BUDGET_TURNS",
        "ARTEX_JWT_KEY_DIR", "ARTEX_LLM_BASE_URL", "ARTEX_LLM_MODEL",
        "ARTEX_LLM_PROVIDER", "ARTEX_METRICS_ADDR", "ARTEX_PG_DSN",
        "ARTEX_SKILL_DIR", "ARTEX_TASK_BUDGET_TOKENS",
        "ARTEX_TASK_BUDGET_TURNS", "LOCALE_ARCHIVE", "NORMA_DISABLE_RIPGREP",
        "PATH", "TZDIR",
    }
    MANAGER_ENV = {"LANG", "LOCALE_ARCHIVE", "PATH", "TZDIR"}
    ALLOWED_ENV = UNIT_ENV | MANAGER_ENV | {
        "HOME", "LOGNAME", "USER", "SHELL", "INVOCATION_ID", "JOURNAL_STREAM",
        "SYSTEMD_EXEC_PID", "STATE_DIRECTORY", "MEMORY_PRESSURE_WATCH",
        "MEMORY_PRESSURE_WRITE", "IO_PRESSURE_WATCH", "IO_PRESSURE_WRITE",
        "ARTEX_SEALED_FD",
    }
    NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


    def inside(cmd, **kw):
        return asus.execute(
            f"nixos-container run artex -- {cmd}", timeout=T, **kw)


    def sinks_empty():
        for m in (asus, edge):
            for s in ("tcp", "udp"):
                out = m.succeed(f"cat /tmp/sink-{s} 2>/dev/null || true")
                assert out == "", (m.name, s, out)
            j = m.succeed("journalctl -u sink-tcp -u sink-udp -o cat")
            assert "accepting connection" not in j, (m.name, j)
            assert "received packet" not in j, (m.name, j)


    def no_table():
        status, out = asus.execute("nft list table inet artex 2>&1", timeout=T)
        assert status == 1 and "No such file" in out, (status, out)


    def drops():
        rules = json.loads(asus.succeed("nft -j list table inet artex"))
        return sum(
            e["counter"]["packets"]
            for r in rules["nftables"] if "rule" in r
            for e in r["rule"]["expr"] if "counter" in e)


    start_all()
    edge.wait_for_unit("multi-user.target")
    asus.wait_for_unit("paddock-fixture.service")

    with subtest("the container starts only with the table loaded"):
        asus.wait_for_unit("container@artex.service", timeout=300)
        asus.succeed("systemctl is-active artex-firewall.service")
        asus.succeed("systemctl stop artex-firewall.service", timeout=T)
        no_table()
        st = asus.succeed(
            "systemctl show -p ActiveState --value container@artex").strip()
        assert st in ("inactive", "failed"), st
        asus.succeed(
            "mkdir -p /run/systemd/system/artex-firewall.service.d && "
            "printf '[Service]\\nExecStartPre=/run/current-system/sw/bin/false\\n'"
            " > /run/systemd/system/artex-firewall.service.d/fail.conf && "
            "systemctl daemon-reload")
        asus.fail("systemctl start container@artex.service", timeout=T)
        no_table()
        st = asus.succeed(
            "systemctl show -p ActiveState --value container@artex").strip()
        assert st in ("inactive", "failed"), st
        asus.succeed(
            "rm -r /run/systemd/system/artex-firewall.service.d && "
            "systemctl daemon-reload && systemctl reset-failed")
        asus.succeed("systemctl start container@artex.service", timeout=300)
        asus.succeed("nft list table inet artex")
        print("PASS: the container starts only with the table loaded")

    with subtest("/api/ready answers from the host side"):
        asus.wait_until_succeeds(
            f"{CURL} --fail --max-time 5 http://{GUEST}:8787/api/ready",
            timeout=300)
        print("PASS: /api/ready answers from the host side")

    with subtest("the edge reaches the UI through artex-ui, no other host"):
        edge.wait_until_succeeds(
            f"curl --fail --max-time 5 --interface {EDGE} "
            f"http://{ASUS}:11541/api/ready", timeout=120)
        status, out = edge.execute(
            f"curl --silent --max-time 5 --interface {OTHER} "
            f"http://{ASUS}:11541/api/ready", timeout=T)
        assert status == 28, (status, out)
        print("PASS: the edge reaches the UI through artex-ui, no other host")

    with subtest("black-pi reads GET /metrics through artex-metrics, no other host"):
        url = f"http://{ASUS}:11542"
        edge.wait_until_succeeds(
            f"curl --fail --max-time 5 --interface {PROM} {url}/metrics", timeout=120)
        out = edge.succeed(
            f"curl --fail --silent --max-time 5 --interface {PROM} {url}/metrics")
        series = set(re.findall(r"(?m)^(artex_[a-z_]+)", out))
        assert "artex_metrics_database_up" in series and "artex_build_info" in series, out
        code = edge.succeed(
            f"curl --silent --output /dev/null --write-out '%{{http_code}}' --max-time 5 "
            f"--interface {PROM} -X POST {url}/metrics").strip()
        assert code == "405", code
        status, root = edge.execute(
            f"curl --silent --write-out '\\n%{{http_code}}' --max-time 5 "
            f"--interface {PROM} {url}/", timeout=T)
        body, _, code = root.rpartition("\n")
        assert status == 0 and code == "404", (status, root)
        _, ui = edge.execute(
            f"curl --silent --max-time 5 --interface {EDGE} http://{ASUS}:11541/", timeout=T)
        assert body != ui and "<html" not in body.lower(), body
        for source in (EDGE, OTHER):
            status, out = edge.execute(
                f"curl --silent --max-time 5 --interface {source} {url}/metrics", timeout=T)
            assert status == 28, (source, status, out)
        print(f"PASS: black-pi reads GET /metrics through artex-metrics ({len(series)} artex series), "
              "POST is 405, / is not the UI, no other host")

    with subtest("edge identity is on, no setup token; the guest journal stays in the guest"):
        LINE = "edge identity sign-in is on"
        status, out = inside(f"journalctl -u artex -o cat --grep '{LINE}'")
        assert status == 0 and LINE in out, out
        status, out = inside("journalctl -u artex -o cat --grep 'Setup token'")
        assert status == 1, out
        host_log = asus.succeed("journalctl -m -o cat --no-pager")
        assert LINE not in host_log, "the guest journal reached the host's journal"
        on_disk = asus.succeed(
            "find /var/log/journal /var/lib/nixos-containers/artex/var/log "
            "-name '*.journal' -newer /etc/machine-id 2>/dev/null | "
            f"xargs -r grep -l '{LINE}' || true")
        assert on_disk.strip() == "", on_disk
        print("PASS: edge identity is on, no setup token; the guest journal holds the start line, "
              "the host journal and every journal file on disk do not")

    with subtest("through artex-ui the edge's username signs in; another path does not"):
        STATUS = f"http://{ASUS}:11541/api/auth/status"

        def via_edge(user=None, fail=True):
            h = f"-H 'X-Authentik-Username: {user}' " if user is not None else ""
            flag = "--fail " if fail else ""
            return edge.succeed(
                f"curl {flag}--silent --max-time 10 "
                f"--interface {EDGE} {h}{STATUS}", timeout=T)

        signed = {u: json.loads(via_edge(u)) for u in ${builtins.toJSON edgeUsers}}
        for user, got in signed.items():
            assert got.get("initialized") is True and got.get("token"), (user, got)
        jwt = signed["claude-coordinator"]["token"]
        assert via_edge("mallory", fail=False) == '{"error":"This user may not sign in to ARTEX"}\n'
        stock = json.loads(via_edge())
        assert stock == {"initialized": False}, stock
        tasks = edge.succeed(
            f"curl --fail --silent --max-time 10 --interface {EDGE} "
            f"-H 'Authorization: Bearer {jwt}' http://{ASUS}:11541/api/tasks", timeout=T)
        assert tasks.lstrip().startswith(("[", "{")), tasks
        skills = edge.succeed(
            f"curl --silent --write-out '\\n%{{http_code}}' --max-time 10 --interface {EDGE} "
            f"-H 'Authorization: Bearer {jwt}' http://{ASUS}:11541/api/skills", timeout=T)
        body, _, code = skills.rpartition("\n")
        assert code == "200" and json.loads(body) == {"skills": []}, skills
        for forged in ("", f"-H 'X-Forwarded-For: {HOST_END}' -H 'Forwarded: for={HOST_END}' "):
            status, out = inside(
                f"{CURL} --fail --silent --max-time 10 "
                f"-H 'X-Authentik-Username: claude-coordinator' {forged}"
                f"http://{GUEST}:8787/api/auth/status")
            assert status == 0 and json.loads(out) == {"initialized": False}, (forged, out)
        root = json.loads(asus.succeed(
            f"{CURL} --fail --silent --max-time 10 "
            f"-H 'X-Authentik-Username: claude-coordinator' "
            f"http://{GUEST}:8787/api/auth/status", timeout=T))
        assert root.get("token"), root
        metrics_status = edge.succeed(
            f"curl --silent --write-out '\\n%{{http_code}}' --max-time 10 --interface {PROM} "
            f"-H 'X-Authentik-Username: claude-coordinator' http://{ASUS}:11542/api/auth/status", timeout=T)
        body, _, code = metrics_status.rpartition("\n")
        assert code == "404" and "token" not in body, metrics_status
        _, artex_log = inside("journalctl -u artex -o cat --no-pager")
        host_log = asus.succeed("journalctl -m -o cat --no-pager")
        for got in signed.values():
            assert got["token"] not in artex_log and got["token"] not in host_log
        for user in signed:
            assert user not in artex_log, user
        print("PASS: the edge's username signs in through artex-ui, an unlisted one gets 403, "
              "no header is stock; from inside the container, forged hops included, no session; "
              "root on asus shares the proxy's address; the metrics socket answers 404; no token or username in a journal")

    with subtest("ARTEX's connection test reaches the Paddock fixture"):
        req = json.dumps({"provider": "ollama", "model": "${stem}",
                          "base_url": f"http://{ASUS}:11540/v1",
                          "streaming": False})
        out = json.loads(asus.succeed(
            f"{CURL} --fail --max-time 40 -H 'Content-Type: application/json' "
            f"-H 'Authorization: Bearer {jwt}' -d '{req}' "
            f"http://{GUEST}:8787/api/llm/test"))
        assert out.get("ok") is True, out
        seen = asus.succeed("cat /tmp/paddock-fixture.log")
        assert f"{GUEST} POST /v1/chat/completions" in seen, seen
        print("PASS: ARTEX's connection test reaches the Paddock fixture")

    with subtest("on asus, no local user reaches the UI listener or the API"):
        for user in ("nobody", "root"):
            status, out = asus.execute(
                f"su -s /bin/sh {user} -c '{CURL} --silent --max-time 5 "
                f"http://{ASUS}:11541/api/ready'", timeout=T)
            assert status == 7, (user, status, out)
            status, out = asus.execute(
                f"su -s /bin/sh {user} -c '{CURL} --silent --max-time 5 "
                f"http://{ASUS}:11542/metrics'", timeout=T)
            assert status == 7, (user, status, out)
        for port, path in ((8787, "api/ready"), (8789, "metrics")):
            status, out = asus.execute(
                f"su -s /bin/sh nobody -c '{CURL} --silent --max-time 5 "
                f"http://{GUEST}:{port}/{path}'", timeout=T)
            assert status == 28, (port, status, out)
        edge.succeed(
            f"curl --fail --max-time 5 --interface {EDGE} "
            f"http://{ASUS}:11541/api/ready", timeout=T)
        print("PASS: on asus, no local user reaches the UI listener or the API")

    with subtest("from inside, everything but Paddock fails"):
        asus.succeed("systemctl stop firewall.service", timeout=T)
        asus.succeed("ss -Hltn 'sport = :22' | grep -q LISTEN")
        status, _ = inside(
            f"{CURL} --fail --max-time 5 http://{ASUS}:11540/v1/models")
        assert status == 0, "control: Paddock must answer the container"
        inside(f"{IP} route replace default via {HOST_END} dev artex0")
        before = drops()
        for url in (f"http://{ASUS}:9100/", f"http://{HOST_END}:9100/",
                    f"http://{ASUS}:11541/", f"http://{ASUS}:11542/",
                    f"http://{ASUS}:5000/",
                    f"http://{HOST_END}:11540/", f"http://{EDGE}:80/",
                    f"http://{ASUS}:22/", f"http://{HOST_END}:22/"):
            status, out = inside(f"{CURL} --silent --max-time 5 {url}")
            assert status == 28, (url, status, out)
        for server in (HOST_END, ASUS, EDGE):
            status, out = inside(
                f"{DIG} +time=2 +tries=1 @{server} example.org")
            assert status != 0, (server, out)
            status, out = inside(f"{PING} -c1 -W2 {server}")
            assert status != 0, (server, out)
        status, out = inside(
            f"{CURL} --silent --max-time 5 -6 http://[fe80::1%artex0]/")
        assert status != 0, out
        assert drops() > before
        sinks_empty()
        inside(f"{IP} route del default")
        asus.succeed("systemctl start firewall.service", timeout=T)
        print("PASS: from inside, everything but Paddock fails")

    with subtest("IPv6 is off inside, the daemon socket absent, users mapped"):
        _, v6 = inside("cat /proc/sys/net/ipv6/conf/all/disable_ipv6")
        assert v6.strip() == "1", v6
        asus.succeed("test -S /nix/var/nix/daemon-socket/socket")
        asus.succeed("test -e /nix/var/nix/db/db.sqlite")
        status, _ = inside("test -e /nix/var/nix/daemon-socket/socket")
        assert status == 1
        status, _ = inside("test -e /nix/var/nix/db/db.sqlite")
        assert status == 1
        status, out = inside("grep -c nameserver /etc/resolv.conf")
        assert out.strip() in ("", "0"), out
        _, uidmap = inside("cat /proc/self/uid_map")
        inner, outer, _ = uidmap.split()
        assert inner == "0" and int(outer) >= 65536, uidmap
        owner = asus.succeed(
            "stat -c %u /var/lib/nixos-containers/artex/var/lib/artex/keys")
        assert int(owner) >= int(outer), (owner, outer)
        print("PASS: IPv6 is off inside and the daemon socket absent; "
              f"root inside is host uid {outer}, ARTEX's keys host uid {owner.strip()}")

    with subtest("listening sockets and environment are exactly the expected ones"):
        _, socks = inside(f"{SS} -Hlntu")
        local = sorted(line.split()[4] for line in socks.splitlines())
        assert local == [f"{GUEST}:8787", f"{GUEST}:8789"], socks
        for port in (11541, 11542):
            host = asus.succeed(f"ss -Hlnt 'sport = :{port}'")
            assert f"{ASUS}:{port}" in host, host
        _, envs = inside("systemctl show artex -p Environment --value")
        assert "PATH=/var/empty" in envs and "ARTEX_TASK_BUDGET_TURNS=80" in envs
        unit = set(re.findall(r"(?:^|[\s\"'])([A-Za-z_][A-Za-z0-9_]*)=", envs))
        assert unit == UNIT_ENV, f"unit Environment names {sorted(unit ^ UNIT_ENV)}"
        _, files = inside(
            "systemctl show artex -p EnvironmentFiles -p PassEnvironment --value")
        assert files.strip() == "", "EnvironmentFiles or PassEnvironment is set"
        _, manager = inside("systemctl show-environment")
        mgr = set(re.findall(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)=", manager))
        assert mgr <= MANAGER_ENV, f"manager environment names {sorted(mgr - MANAGER_ENV)}"
        _, pid = inside("systemctl show artex -p MainPID --value")
        status, names = inside(
            f"sh -c 'tr \\\\0 \\\\n < /proc/{pid.strip()}/environ | sed -n s/=.*//p'")
        assert status == 0 and names.split(), status
        seen = set(names.split())
        odd = [n for n in seen if not NAME.fullmatch(n)]
        extra = sorted(seen - ALLOWED_ENV - set(odd))
        assert not extra and not odd, (
            f"ARTEX's process environment: names outside the list {extra}, "
            f"{len(odd)} entries that are not names")
        print(f"ARTEX's process environment: {len(seen)} names, all listed")
        print("PASS: listening sockets and environment are exactly the expected ones")

    with subtest("the table has no set and forwards nothing for artex0"):
        reviewed = json.loads(${builtins.toJSON (builtins.toJSON rules)})
        users = {asus.succeed(f"id -u {u}").strip(): u for u in ("root", "artex-ui", "artex-metrics")}

        def named(m):
            return "meta skuid { " + ", ".join(
                users.get(x.strip(), x.strip()) for x in m.group(1).split(",")) + " }"

        loaded, chain = [], None
        for line in asus.succeed("nft list table inet artex").splitlines():
            line = " ".join(line.split())
            if line.startswith("chain "):
                chain = line.split()[1]
            elif chain and line and not line.startswith("}"):
                line = re.sub(r"counter packets \d+ bytes \d+", "counter", line)
                loaded.append(chain + ": " + re.sub(r"meta skuid \{ ([^}]*) \}", named, line))
        assert loaded == reviewed, "\n".join(
            difflib.unified_diff(reviewed, loaded, "reviewed", "loaded", lineterm=""))
        objs = json.loads(asus.succeed("nft -j list table inet artex"))["nftables"]
        assert not [o for o in objs if "set" in o or "map" in o], objs
        forward = [o["rule"]["expr"] for o in objs
                   if "rule" in o and o["rule"]["chain"] == "forward"]
        for expr in forward:
            if any("accept" in e for e in expr):
                names = [e["match"] for e in expr if "match" in e
                         and "meta" in e["match"]["left"]
                         and e["match"]["left"]["meta"]["key"] in ("iifname", "oifname")]
                assert names and all(m["op"] == "!=" and m["right"] == "artex0"
                                     for m in names), expr

        def forward_drops():
            rules = json.loads(asus.succeed("nft -j list chain inet artex forward"))
            return sum(e["counter"]["packets"]
                       for r in rules["nftables"] if "rule" in r
                       for e in r["rule"]["expr"] if "counter" in e)

        asus.succeed("sysctl -n net.ipv4.ip_forward | grep -qx 1")
        inside(f"{IP} route replace default via {HOST_END} dev artex0")
        before = forward_drops()
        status, out = inside(f"{CURL} --silent --max-time 5 http://{EDGE}:80/")
        assert status == 28, (status, out)
        assert forward_drops() > before, (before, forward_drops())
        sinks_empty()
        inside(f"{IP} route del default")
        print("PASS: the table has no set and forwards nothing for artex0")

    with subtest("the container's links are exactly lo and artex0"):
        _, links = inside(f"{IP} -o link")
        names = sorted(
            line.split(":")[1].strip().split("@")[0] for line in links.splitlines())
        assert names == ["artex0", "lo"], links
        print("PASS: the container's links are exactly lo and artex0")

    with subtest("the guest's address has no path off artex0"):
        def hits(chain, rule):
            out = " ".join(asus.succeed(f"nft list chain inet artex {chain}").split())
            m = re.search(re.escape(rule) + r" counter packets (\d+)", out)
            assert m, (chain, rule, out)
            return int(m.group(1))

        SPOOF = "ip netns exec spoof"
        rp = asus.succeed("sysctl -n net.ipv4.conf.all.rp_filter").strip()
        asus.succeed("systemctl stop firewall.service", timeout=T)
        asus.succeed(
            "sysctl -w net.ipv4.conf.all.rp_filter=0 && "
            "ip netns add spoof && "
            "ip link add ve-spoof type veth peer name sp0 netns spoof && "
            "sysctl -w net.ipv4.conf.ve-spoof.rp_filter=0 && "
            "ip addr add 10.236.0.1/24 dev ve-spoof && ip link set ve-spoof up && "
            f"ip -n spoof addr add {GUEST}/32 dev sp0 && "
            "ip -n spoof link set lo up && ip -n spoof link set sp0 up && "
            "ip -n spoof route add default via 10.236.0.1 dev sp0 onlink && "
            "ip netns add other && "
            "ip link add vb-other type veth peer name ot0 netns other && "
            "sysctl -w net.ipv4.conf.vb-other.rp_filter=0 && "
            "ip addr add 10.237.0.1/24 dev vb-other && ip link set vb-other up && "
            "ip -n other addr add 10.237.0.2/24 dev ot0 && "
            "ip -n other link set ot0 up && "
            "ip -n other route add default via 10.237.0.1 && "
            f"ip route add {GUEST}/32 dev ve-spoof table 100 && "
            f"ip rule add to {GUEST} ipproto tcp dport 9101 lookup 100 && "
            f"systemd-run --unit spoof-sink {SPOOF} ${lib.getExe pkgs.socat} -u "
            f"TCP-LISTEN:9101,bind={GUEST},fork,reuseaddr "
            "OPEN:/tmp/sink-spoof,creat,append")
        asus.wait_until_succeeds(f"{SPOOF} ss -Hltn 'sport = :9101' | grep -q LISTEN")
        probes = (
            ("input", f'iifname != "artex0" ip saddr {GUEST}',
             f"{SPOOF} {CURL} --silent --max-time 5 --interface {GUEST} http://{ASUS}:9100/"),
            ("forward", f"ip saddr {GUEST}",
             f"{SPOOF} {CURL} --silent --max-time 5 --interface {GUEST} http://{EDGE}:80/"),
            ("forward", f"ip daddr {GUEST}",
             f"ip netns exec other {CURL} --silent --max-time 5 "
             f"http://{GUEST}:8787/api/ready"),
            ("output", f'oifname != "artex0" ip daddr {GUEST}',
             f"{CURL} --silent --max-time 5 http://{GUEST}:9101/"),
        )
        inside(f"{IP} route replace default via {HOST_END} dev artex0")
        for chain, rule, cmd in probes:
            before = hits(chain, rule)
            status, out = asus.execute(cmd, timeout=T)
            assert status == 28, (cmd, status, out)
            assert hits(chain, rule) > before, (chain, rule, before)
        inside(f"{IP} route del default")
        spoofed = asus.succeed("cat /tmp/sink-spoof 2>/dev/null || true")
        assert spoofed == "", spoofed
        sinks_empty()
        asus.succeed(
            "systemctl stop spoof-sink && "
            f"ip rule del to {GUEST} ipproto tcp dport 9101 lookup 100 && "
            "ip route flush table 100 && ip link del ve-spoof && ip netns del spoof && "
            "ip link del vb-other && ip netns del other && "
            f"sysctl -w net.ipv4.conf.all.rp_filter={rp}")
        asus.succeed("systemctl start firewall.service", timeout=T)
        print("PASS: the guest's address has no path off artex0")

    with subtest("a per-run unit's Conflicts stops the container for good"):
        asus.succeed("systemctl start artex-run-fixture.service", timeout=T)
        asus.succeed("sleep 45")
        st = asus.succeed(
            "systemctl show -p ActiveState --value container@artex").strip()
        assert st == "inactive", st
        asus.succeed("systemctl stop artex-run-fixture.service", timeout=T)
        asus.succeed("systemctl start container@artex.service", timeout=300)
        asus.wait_until_succeeds(
            f"{CURL} --fail --max-time 5 http://{GUEST}:8787/api/ready",
            timeout=300)
        print("PASS: a per-run unit's Conflicts stops the container for good")
  '';
}
