# The runtime-host role (msi-ms7758, acer-swift) booted in QEMU, for what evaluation
# cannot show: every system unit of the boot comes up, Home Manager's activation
# included, and a switch into a generation with a failing unit exits 4 and fails
# nothing else. System manager only: a failed Home Manager user unit (herdr) is not
# seen. Not in the VM: hosts/msi-ms7758/configuration.nix (GRUB, WoL, power schedule).
# A host-sized closure: `just role-vm-test` on msi only.
# `.broken` fails Home Manager's activation on purpose; it means something only next to a passing plain run.
{
  pkgs,
  roleModules,
  fleetModules,
  roles,
}:
let
  keys = import "${pkgs.path}/nixos/tests/ssh-keys.nix" pkgs;
  test = pkgs.testers.runNixOSTest {
    name = "runtime-host-role";
    # The fleet's modules set nixpkgs.overlays, which read-only pkgs refuses.
    node.pkgsReadOnly = false;

    nodes.machine =
      { lib, ... }:
      {
        # msi's roles minus homelab-agent.
        imports = roleModules ++ fleetModules;
        sam = {
          # a name outside sam.fleet, so no fleet host's facts (listeners, power window) apply to the VM
          profile = {
            username = "lukas";
            hostname = "vm-runtime-host";
            inherit roles;
            # The relay needs msi's native_otlp_auth secret.
            nativeOtel = false;
          };
          # a store cache serves the fleet (store-cache.nix asserts its sam.fleet listener): none in a VM off the fleet
          storeCache.enable = lib.mkForce false;
          # no 21:00 poweroff and no Wake-on-LAN unit in the VM
          powerSchedule.poweroff.enable = false;
        };
        # Stubs for state a VM lacks: the host key the secrets are encrypted to, and an NTP
        # server, without which systemd-time-wait-sync never finishes.
        sops = {
          secrets = lib.mkForce { };
          templates = lib.mkForce { };
        };
        services.devEnvironments.hostEgress = lib.mkForce [ ];
        users.users.lukas.openssh.authorizedKeys.keys = [ keys.snakeOilPublicKey ];
        environment.etc.ssh-test-key = {
          source = keys.snakeOilPrivateKey;
          mode = "0600";
        };
        systemd.services.systemd-time-wait-sync.wantedBy = lib.mkForce [ ];
        virtualisation.memorySize = 2048;

        specialisation.failing-unit.configuration.systemd.services.failing-on-purpose = {
          wantedBy = [ "multi-user.target" ];
          serviceConfig.Type = "oneshot";
          script = "exit 1";
        };
      };

    testScript = ''
      import re

      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("home-manager-lukas.service")
      machine.wait_for_open_port(22)
      failed = machine.succeed("systemctl list-units --failed --plain --no-legend").strip()
      assert failed == "", f"failed units after boot:\n{failed}"

      ssh = "ssh -i /etc/ssh-test-key -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null lukas@localhost"
      out = machine.succeed(f"{ssh} -n 'for i in 1 2; do echo $i; done; [[ a == a ]] && echo bash-ok'")
      assert out.split() == ["1", "2", "bash-ok"], f"a non-interactive ssh command did not run in bash: {out!r}"
      out = machine.succeed(f"printf 'echo shell=$FISH_VERSION; exit\\n' | {ssh} -tt")
      assert re.search(r"shell=[0-9]", out), f"an interactive ssh login did not land in fish: {out!r}"
      out = machine.succeed(f"{ssh} -n 'echo echo inner=\\$BASH_VERSION | bash -i 2>/dev/null'")
      assert re.search(r"inner=[0-9]", out), f"an interactive bash under a non-fish parent was swallowed into fish: {out!r}"
      machine.succeed("test -x /run/current-system/sw/bin/fish")

      rc, out = machine.execute("/run/current-system/specialisation/failing-unit/bin/switch-to-configuration test 2>&1")
      print(out)
      assert rc == 4, f"a switch that leaves a failed unit exited {rc}, not 4"
      failed = machine.succeed("systemctl list-units --failed --plain --no-legend | cut -d' ' -f1").split()
      assert failed == ["failing-on-purpose.service"], f"failed units after the switch: {failed}"
    '';
  };
in
test
// {
  broken = test.extendNixOS {
    module.home-manager.users.lukas =
      { lib, ... }:
      {
        home.activation.brokenOnPurpose = lib.hm.dag.entryAfter [ "writeBoundary" ] "exit 1";
      };
  };
}
