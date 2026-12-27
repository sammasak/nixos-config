{
  acerPkgs,
  seed ? { },
}:
let
  inherit (acerPkgs) lib;
  keys = import "${acerPkgs.path}/nixos/tests/ssh-keys.nix" acerPkgs;
  addresses = {
    acer-swift = "192.168.10.110";
    lenovo-21CB001PMX = "192.168.10.154";
    black-pi = "192.168.10.137";
  };
  node = name: extra: {
    imports = [
      ../modules/core/fleet.nix
      ../modules/homelab/fleet-status.nix
      extra
    ];
    networking = {
      hostName = name;
      interfaces.eth1.ipv4.addresses = lib.mkForce [
        {
          address = addresses.${name};
          prefixLength = 24;
        }
      ];
    };
    environment.etc."ssh/ssh_host_ed25519_key" = {
      source = keys.snakeOilEd25519PrivateKey;
      mode = "0400";
    };
    services.openssh = {
      enable = true;
      hostKeys = [
        {
          path = "/etc/ssh/ssh_host_ed25519_key";
          type = "ed25519";
        }
      ];
    };
    programs.ssh.knownHosts = lib.mapAttrs (_: a: {
      hostNames = [ a ];
      publicKey = keys.snakeOilEd25519PublicKey;
    }) addresses;
  };
in
acerPkgs.testers.runNixOSTest {
  name = "fleet-status-vm";
  globalTimeout = 900;

  nodes = {
    acer = node "acer-swift" {
      imports = [
        ../modules/homelab/assistant.nix
        ../modules/homelab/assistant-fleet.nix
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
        secretsFile = "/run/assistant-vm.env";
      };
      systemd.services.assistant.serviceConfig.ExecStart =
        lib.mkForce "${lib.getExe acerPkgs.python3} -m http.server --bind 127.0.0.1 --directory /var/lib/assistant 8095";
      users.users.owner.isNormalUser = true;
      environment.systemPackages = [
        acerPkgs.curl
        acerPkgs.nftables
      ];
    };
    lenovo = node "lenovo-21CB001PMX" seed;
  };

  testScript =
    { nodes, ... }:
    ''
      import shlex

      LENOVO = "192.168.10.154"
      MSI = "${nodes.acer.sam.fleet.hosts.msi-ms7758.address}"
      URL = "http://127.0.0.1:${toString nodes.acer.homelab.assistant.fleet.port}/hooks"
      SSH = ("timeout 20 ssh -F none -i /etc/ssh/ssh_host_ed25519_key -o BatchMode=yes -o IdentitiesOnly=yes "
             "-o StrictHostKeyChecking=yes -o UserKnownHostsFile=/dev/null "
             "-o GlobalKnownHostsFile=/etc/ssh/ssh_known_hosts -o ConnectTimeout=5")


      def tool(path, user="assistant"):
          return acer.execute(f"runuser -u {user} -- curl -sS -m30 {URL}/{path} 2>&1")


      start_all()
      for m in (acer, lenovo):
          m.wait_for_unit("sshd.service")
      acer.wait_for_unit("webhook.service")
      acer.wait_for_unit("fleet-status-port-firewall.service")
      acer.succeed(
          "nft add table inet probe",
          "nft add chain inet probe out '{ type filter hook output priority 0; }'",
          f"nft add rule inet probe out ip daddr {MSI} counter",
      )

      with subtest("the client's command line never runs on the target"):
          outs = []
          for cmd in ("touch /tmp/pwned", "uptime; touch /tmp/pwned", "$(touch /tmp/pwned)", "`touch /tmp/pwned` && id"):
              outs.append(acer.execute(f"{SSH} fleet-status-uptime@{LENOVO} {shlex.quote(cmd)} 2>&1 </dev/null")[1])
          status, _ = lenovo.execute("test -e /tmp/pwned")
          assert status != 0, f"fleet-status-vm: a command outside the allow-list ran: {outs}"
          assert all("load average" in o and "uid=" not in o for o in outs), outs
          print("PASS: four command lines with shell metacharacters each ran the fixed uptime and nothing else")

      with subtest("the key logs in only from the caller's address"):
          status, out = lenovo.execute(f"{SSH} fleet-status-uptime@{LENOVO} uptime 2>&1 </dev/null")
          assert status != 0 and "load average" not in out, f"fleet-status-vm: a source other than the caller logged in: {out}"
          print("PASS: the same key from lenovo's own address is refused")

      with subtest("no pty and no forwarding"):
          _, out = acer.execute(f"{SSH} -tt fleet-status-uptime@{LENOVO} 2>&1 </dev/null")
          assert "PTY allocation request failed" in out, f"fleet-status-vm: a pty was granted: {out}"
          status, out = acer.execute(f"{SSH} -W 127.0.0.1:22 fleet-status-uptime@{LENOVO} 2>&1 </dev/null")
          assert status != 0 and "prohibited" in out and "SSH-2.0" not in out, f"fleet-status-vm: a port was forwarded: {out}"
          status, out = acer.execute(
              f"{SSH} -N -o ExitOnForwardFailure=yes -R 2222:127.0.0.1:22 fleet-status-uptime@{LENOVO} 2>&1 </dev/null"
          )
          assert status == 255 and "forwarding failed" in out, f"fleet-status-vm: a remote forward was opened: {status} {out}"
          print("PASS: pty, -W and -R are each refused")

      with subtest("each check answers the assistant through the tool server"):
          status, out = tool("lenovo-21CB001PMX-uptime")
          assert status == 0 and "load average" in out, f"fleet-status-vm: the uptime check returned no uptime: {out!r}"
          status, out = tool("lenovo-21CB001PMX-failed")
          assert status == 0 and "loaded units listed" in out, f"fleet-status-vm: the failed check: {out!r}"
          status, out = tool("lenovo-21CB001PMX-generation")
          assert status == 0 and out.strip().startswith("/nix/store/"), f"fleet-status-vm: the generation check: {out!r}"
          status, out = tool("acer-swift-uptime")
          assert status == 0 and "load average" in out, f"fleet-status-vm: acer's own uptime: {out!r}"
          status, out = tool("lenovo-21CB001PMX-uptime?cmd=%24%28id%29")
          assert status == 0 and "uid=" not in out and "load average" in out, out
          code = acer.succeed(f"runuser -u assistant -- curl -s -o /dev/null -w '%{{http_code}}' {URL}/lenovo-21CB001PMX-shell")
          assert code == "404", f"fleet-status-vm: an unknown check answered: {code}"
          print("PASS: uptime, failed and generation answer; a query string changes nothing; an unknown check is 404")

      with subtest("the tool port refuses a non-assistant local user"):
          status, out = tool("lenovo-21CB001PMX-uptime", user="owner")
          assert status == 7, f"fleet-status-vm: a non-assistant user reached the tool port: {status} {out}"
          print("PASS: owner gets connection refused")

      with subtest("the status users have no sudo and cannot write"):
          for user in ("fleet-status-uptime", "fleet-status-failed", "fleet-status-generation"):
              out = lenovo.succeed(f"sudo -l -U {user} 2>&1 || true")
              assert "not allowed" in out, f"fleet-status-vm: {user} has sudo: {out}"
              groups = lenovo.succeed(f"id -Gn {user}").split()
              assert groups == ["fleet-status"], f"fleet-status-vm: {user} is in {groups}"
              status, _ = lenovo.execute(f"runuser -u {user} -- touch /var/empty/x")
              assert status != 0, f"fleet-status-vm: {user} wrote to its home"
          print("PASS: no sudo, no extra group, no writable home")

      with subtest("a sleeping host is not wired and never contacted"):
          code = acer.succeed(f"runuser -u assistant -- curl -s -o /dev/null -w '%{{http_code}}' {URL}/msi-ms7758-uptime")
          assert code == "404", f"fleet-status-vm: msi answered: {code}"
          counter = acer.succeed("nft list chain inet probe out")
          assert "packets 0 " in counter, f"fleet-status-vm: a packet went to msi: {counter}"
          print("PASS: msi-ms7758 has no check and no packet went to its address")
    '';
}
