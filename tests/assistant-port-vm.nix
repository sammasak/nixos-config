{
  acerPkgs,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  port = 8095;
  front = 8080;
in
acerPkgs.testers.runNixOSTest {
  name = "assistant-port-vm";
  globalTimeout = 600;

  nodes.machine = {
    imports = [
      ../modules/core/fleet.nix
      ../modules/homelab/assistant.nix
      seed
    ];
    services.prometheus.exporters.node = {
      enable = true;
      extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
    };
    systemd.tmpfiles.rules = [
      "d /run/node-exporter-textfile 0755 root root -"
      "f /run/assistant-vm.env 0400 root root - WEBUI_SECRET_KEY=x\\nOAUTH_CLIENT_SECRET=x\\n"
    ];
    homelab.assistant = {
      enable = true;
      inherit port;
      secretsFile = "/run/assistant-vm.env";
    };
    systemd.services.assistant.serviceConfig.ExecStart =
      lib.mkForce "${lib.getExe acerPkgs.python3} -m http.server --bind 127.0.0.1 --directory /var/lib/assistant ${toString port}";
    services.caddy = {
      enable = true;
      virtualHosts.":${toString front}".extraConfig = "reverse_proxy 127.0.0.1:${toString port}";
    };
    users.users.owner.isNormalUser = true;
    environment.systemPackages = [ acerPkgs.curl ];
  };

  testScript = ''
    URL = "http://127.0.0.1:${toString port}/"
    FRONT = "http://127.0.0.1:${toString front}/"


    def reach(user):
        status, out = machine.execute(f"runuser -u {user} -- curl -sS -m5 -o /dev/null {URL} 2>&1")
        return status, out


    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.wait_for_unit("caddy.service")
    machine.wait_until_succeeds(f"curl -sS -m5 -o /dev/null {URL}", timeout=120)

    with subtest("a non-caddy local user is reset on the assistant's port"):
        for user in ("owner", "nobody"):
            status, out = reach(user)
            assert status != 0, f"assistant-port-vm: a non-caddy user reached the port: {user}"
            assert status == 7, (user, status, out)
        print("PASS: owner and nobody get connection refused on 127.0.0.1:${toString port}")

    with subtest("root, Caddy's user and the Caddy route reach it"):
        for user in ("root", "caddy"):
            status, out = reach(user)
            assert status == 0, f"assistant-port-vm: an allowed user was refused: {user} {status} {out}"
        code = machine.succeed(f"runuser -u owner -- curl -sS -m5 -o /dev/null -w '%{{http_code}}' {FRONT}").strip()
        assert code == "200", f"assistant-port-vm: the Caddy route did not answer: {code}"
        print("PASS: root and caddy connect directly, owner reaches it through Caddy")
  '';
}
