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
        ../modules/core/memory-budget.nix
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
      import json
      import re
      import shlex

      LENOVO = "192.168.10.154"
      MSI = "${nodes.acer.sam.fleet.hosts.msi-ms7758.address}"
      URL = "http://127.0.0.1:${toString nodes.acer.homelab.assistant.fleet.port}/hooks"
      SFTP = ("-i /etc/ssh/ssh_host_ed25519_key -o BatchMode=yes -o IdentitiesOnly=yes "
              "-o StrictHostKeyChecking=yes -o UserKnownHostsFile=/dev/null "
              "-o GlobalKnownHostsFile=/etc/ssh/ssh_known_hosts -o ConnectTimeout=5")
      SSH = f"timeout 20 ssh -F none {SFTP}"
      CHECKS = json.loads(${builtins.toJSON (builtins.toJSON nodes.lenovo.homelab.fleetStatus.checks)})
      UPTIME = re.compile(r" ?[0-9:]+ up .*load average: [0-9., ]+\n")


      def tool(path, user="assistant"):
          return acer.execute(f"runuser -u {user} -- curl -sS -m30 {URL}/{path} 2>&1")


      start_all()
      for m in (acer, lenovo):
          m.wait_for_unit("sshd.service")
      acer.wait_for_unit("webhook.service")
      acer.wait_for_unit("assistant-port-firewall.service")
      acer.succeed(
          "nft add table inet probe",
          "nft add chain inet probe out '{ type filter hook output priority 0; }'",
          f"nft add rule inet probe out ip daddr {MSI} counter",
      )

      lenovo.succeed(
          "mkdir -p /var/lib/factory-outcomes /var/lib/herdr-metrics",
          "printf 'factory_slots{host=\"acer-swift\",state=\"free\"} 2\\nfactory_state_items{state=\"review\"} 4\\nfactory_other 1\\n' > /var/lib/factory-outcomes/factory.prom",
          "printf 'factory_pick_tick_duration_seconds 3\\n' > /var/lib/herdr-metrics/factory-pick.prom",
          "chmod 0644 /var/lib/factory-outcomes/factory.prom /var/lib/herdr-metrics/factory-pick.prom",
      )

      with subtest("each check's key runs exactly its fixed command, whatever the client sends"):
          lines = ("touch /tmp/pwned", "uptime; touch /tmp/pwned", "$(touch /tmp/pwned)", "`touch /tmp/pwned` && id",
                   "--help", "-H other", "; id", "cat /etc/passwd")
          for check, command in CHECKS.items():
              user = f"fleet-status-{check}"
              for line in lines:
                  got = acer.execute(f"{SSH} -- {user}@{LENOVO} {shlex.quote(line)} 2>&1 </dev/null")[1]
                  status, _ = lenovo.execute("test -e /tmp/pwned")
                  assert status != 0, f"fleet-status-vm: a command outside the allow-list ran: {user} {line!r} {got!r}"
                  want = lenovo.succeed(f"runuser -u {user} -- bash -c {shlex.quote(command)} 2>&1")
                  same = UPTIME.fullmatch(got) is not None if check == "uptime" else got == want
                  assert same, f"fleet-status-vm: a check passed the client's command line on: {user} {line!r} {got!r} {want!r}"
          print("PASS: for each check, eight command lines with arguments and shell metacharacters each produced exactly the fixed command's output")

      with subtest("each key logs in only from the caller's address"):
          for check in CHECKS:
              status, out = lenovo.execute(f"{SSH} fleet-status-{check}@{LENOVO} uptime 2>&1 </dev/null")
              assert status != 0 and "Permission denied" in out, f"fleet-status-vm: a source other than the caller logged in: {check} {out}"
          print("PASS: each key from lenovo's own address is refused")

      with subtest("no pty, no forwarding, no sftp or scp"):
          for check in CHECKS:
              user = f"fleet-status-{check}"
              _, out = acer.execute(f"{SSH} -tt {user}@{LENOVO} 2>&1 </dev/null")
              assert "PTY allocation request failed" in out, f"fleet-status-vm: a pty was granted: {user} {out}"
              status, out = acer.execute(f"{SSH} -W 127.0.0.1:22 {user}@{LENOVO} 2>&1 </dev/null")
              assert status != 0 and "prohibited" in out and "SSH-2.0" not in out, f"fleet-status-vm: a port was forwarded: {user} {out}"
              status, out = acer.execute(
                  f"{SSH} -N -o ExitOnForwardFailure=yes -R 2222:127.0.0.1:22 {user}@{LENOVO} 2>&1 </dev/null"
              )
              assert status == 255 and "forwarding failed" in out, f"fleet-status-vm: a remote forward was opened: {user} {status} {out}"
              status, out = acer.execute(f"echo 'put /etc/hostname /tmp/sftp-{check}' | timeout 20 sftp -F none {SFTP} -b - {user}@{LENOVO} 2>&1")
              assert status != 0, f"fleet-status-vm: sftp ran: {user} {out}"
              status, out = acer.execute(f"timeout 20 scp -F none {SFTP} /etc/hostname {user}@{LENOVO}:/tmp/scp-{check} 2>&1 </dev/null")
              assert status != 0, f"fleet-status-vm: scp ran: {user} {out}"
          status, out = lenovo.execute("ls /tmp/sftp-* /tmp/scp-* 2>&1")
          assert status != 0, f"fleet-status-vm: a file was copied in: {out}"
          print("PASS: pty, -W, -R, sftp and scp are each refused for every check user")

      with subtest("each check answers the assistant through the tool server"):
          status, out = tool("lenovo-21CB001PMX-uptime")
          assert status == 0 and "load average" in out, f"fleet-status-vm: the uptime check returned no uptime: {out!r}"
          status, out = tool("lenovo-21CB001PMX-failed")
          assert status == 0 and "loaded units listed" in out, f"fleet-status-vm: the failed check: {out!r}"
          status, out = tool("lenovo-21CB001PMX-generation")
          assert status == 0 and out.strip().startswith("/nix/store/"), f"fleet-status-vm: the generation check: {out!r}"
          status, out = tool("acer-swift-uptime")
          assert status == 0 and "load average" in out, f"fleet-status-vm: acer's own uptime: {out!r}"
          status, out = tool("lenovo-21CB001PMX-factory")
          assert status == 0 and 'factory_slots{host="acer-swift",state="free"} 2' in out and 'factory_state_items{state="review"} 4' in out and "factory_pick_tick_duration_seconds 3" in out and "factory_other" not in out, f"fleet-status-vm: the factory check: {out!r}"
          status, out = tool("acer-swift-factory")
          assert status == 0 and "factory_" not in out and "No such file" not in out, f"fleet-status-vm: acer without factory metrics: {out!r}"
          status, out = tool("lenovo-21CB001PMX-uptime?cmd=%24%28id%29")
          assert status == 0 and "uid=" not in out and "load average" in out, out
          code = acer.succeed(f"runuser -u assistant -- curl -s -o /dev/null -w '%{{http_code}}' {URL}/lenovo-21CB001PMX-shell")
          assert code == "404", f"fleet-status-vm: an unknown check answered: {code}"
          print("PASS: uptime, failed, generation and factory answer; a query string changes nothing; an unknown check is 404")

      with subtest("a read that fails leaves no failed unit"):
          status, out = tool("black-pi-uptime")
          assert status == 0 and "load average" not in out, f"fleet-status-vm: a host that is not there answered: {status} {out!r}"
          acer.wait_until_fails("systemctl list-units --all --no-legend 'fleet-status-black-pi-uptime@*' | grep -q .", timeout=60)
          failed = acer.succeed("systemctl list-units --state=failed --no-legend --plain").strip()
          state = acer.execute("systemctl is-system-running")[1].strip()
          assert "fleet-status" not in failed and state != "degraded", (
              f"fleet-status-vm: a failed read left a failed unit: {state} {failed!r}")
          print(f"PASS: the read of an unreachable host returned {out.strip()[:80]!r} and left no failed unit; system is {state}")

      with subtest("the tool port refuses a non-assistant local user"):
          status, out = tool("lenovo-21CB001PMX-uptime", user="owner")
          assert status == 7, f"fleet-status-vm: a non-assistant user reached the tool port: {status} {out}"
          print("PASS: owner gets connection refused")

      with subtest("the status users have no sudo and write nowhere nobody cannot"):
          def writable(user):
              return lenovo.succeed(
                  f"runuser -u {user} -- find / \\( -path /proc -o -path /sys -o -path /nix \\) -prune -o -writable -print 2>/dev/null | sort || true"
              )
          for check in CHECKS:
              lenovo.wait_until_fails(f"test -e /run/user/$(id -u fleet-status-{check})", timeout=60)
          baseline = writable("nobody")
          for user in (f"fleet-status-{check}" for check in CHECKS):
              out = lenovo.succeed(f"sudo -l -U {user} 2>&1 || true")
              assert "not allowed" in out, f"fleet-status-vm: {user} has sudo: {out}"
              groups = lenovo.succeed(f"id -Gn {user}").split()
              assert groups == ["fleet-status"], f"fleet-status-vm: {user} is in {groups}"
              extra = sorted(set(writable(user).split()) - set(baseline.split()))
              assert extra == [], f"fleet-status-vm: {user} can write where nobody cannot: {extra}"
          print("PASS: no sudo, no extra group, and no writable path beyond what nobody can write")

      with subtest("a power-window host answers off outside its window and is contacted only inside it"):
          def packets():
              found = re.search(r"packets ([0-9]+) ", acer.succeed("nft list chain inet probe out"))
              assert found is not None, "fleet-status-vm: the probe counter is missing"
              return int(found.group(1))
          acer.wait_for_unit("fleet-status-msi-ms7758-off.target")
          for check in CHECKS:
              status, out = tool(f"msi-ms7758-{check}")
              assert status == 0 and out == "off\n", f"fleet-status-vm: msi outside its window: {check} {out!r}"
          acer.succeed("systemctl start sockets.target multi-user.target timers.target")
          status, out = tool("msi-ms7758-uptime")
          assert status == 0 and out == "off\n", f"fleet-status-vm: restarting the active targets read msi: {out!r}"
          assert packets() == 0, "fleet-status-vm: a packet went to msi outside its window"
          acer.succeed("systemctl start fleet-status-msi-ms7758-on.target")
          acer.succeed("systemctl start sockets.target multi-user.target timers.target")
          status, out = tool("msi-ms7758-uptime")
          assert status == 0 and out != "off\n" and packets() > 0, f"fleet-status-vm: msi inside its window was not read: {out!r}"
          acer.succeed("systemctl start fleet-status-msi-ms7758-off.target")
          before = packets()
          status, out = tool("msi-ms7758-uptime")
          assert status == 0 and out == "off\n" and packets() == before, f"fleet-status-vm: msi after its power-off time: {out!r}"
          print(f"PASS: msi answers off from boot, through a restart of the active targets, and after its off target; inside its window the read reached its address ({before} packets)")

      with subtest("the tool server's memory"):
          peak = acer.succeed("systemctl show -P MemoryPeak assistant-fleet.slice").strip()
          oom = acer.succeed("systemctl show -P OOMScoreAdjust webhook.service").strip()
          assert oom == "500", f"fleet-status-vm: webhook's OOMScoreAdjust is {oom}"
          print(f"MEASURED: assistant-fleet.slice MemoryPeak {peak} bytes after every check above; webhook OOMScoreAdjust {oom}")
    '';
}
