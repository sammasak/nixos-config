{
  config,
  lib,
  fleetModules,
  ...
}:
{
  perSystem =
    { pkgs, system, ... }:
    lib.optionalAttrs (system == "x86_64-linux") {
      checks.worker-first-switch-vm = pkgs.testers.runNixOSTest {
        name = "worker-first-switch-vm";
        node.pkgsReadOnly = false;
        nodes.machine =
          { lib, ... }:
          {
            imports =
              (with config.flake.modules.nixos; [
                role-base
                role-runtime-host
              ])
              ++ fleetModules;
            sam = {
              profile = {
                username = "lukas";
                hostname = "vm-first-switch";
                inherit (config.configurations.nixos.msi-ms7758) roles;
                nativeOtel = false;
              };
              fleet.hosts.vm-first-switch.address = "192.168.10.251";
              storeCache.enable = lib.mkForce false;
              powerSchedule.poweroff.enable = false;
              workers.ntfyUrl = lib.mkForce null;
            };
            sops = {
              secrets = lib.mkForce { };
              templates = lib.mkForce { };
            };
            services.devEnvironments = {
              pool.memory = "3G";
              hostEgress = lib.mkForce [ "anthropic" ];
              egress.anthropic.secrets.claude_oauth_token = lib.mkForce "/run/secrets/stub-claude-token";
            };
            systemd = {
              tmpfiles.rules = [
                "d /run/secrets 0751 root root -"
                "f /run/secrets/stub-claude-token 0400 root root - stub"
              ];
              services.systemd-time-wait-sync.wantedBy = lib.mkForce [ ];
            };
            services.prometheus.exporters.node = {
              enable = true;
              extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
            };
            networking.interfaces.eth1.ipv4.addresses = [
              {
                address = "192.168.10.251";
                prefixLength = 24;
              }
            ];
            virtualisation = {
              memorySize = 4096;
              cores = 2;
              diskSize = 8192;
            };
            specialisation.slot.configuration = {
              sam = {
                workers.slots = lib.mkForce 1;
                fleet.hosts.vm-first-switch.slots = lib.mkForce true;
              };
              services.devEnvironments.instances.dev1.egress.github.repos = lib.mkForce [ ];
              systemd.services."container@dev1".wantedBy = lib.mkForce [ ];
              system.activationScripts.restart-egress-as-sops-does.text = ''
                mkdir -p /run/nixos
                echo dev-env-egress.service >> /run/nixos/activation-restart-list
              '';
            };
          };

        testScript = ''
          machine.wait_for_unit("multi-user.target")
          machine.wait_for_unit("dev-env-egress.service")
          assert machine.succeed("sysctl -n net.ipv4.ip_nonlocal_bind").strip() == "0", "the generation without slots already set ip_nonlocal_bind"

          rc, out = machine.execute("/run/current-system/specialisation/slot/bin/switch-to-configuration test 2>&1")
          print(out)
          failed = machine.succeed("systemctl list-units --failed --plain --no-legend | cut -d' ' -f1").split()
          print(machine.execute("journalctl -b -u dev-env-egress.service --no-pager | tail -n 30")[1])
          assert "dev-env-egress.service" not in failed, f"the first switch to a slot failed the egress proxy: {failed}"
          assert rc == 0, f"the first switch to a slot exited {rc}, failed units {failed}"
          assert machine.succeed("sysctl -n net.ipv4.ip_nonlocal_bind").strip() == "1"
          machine.succeed("systemctl is-active dev-env-egress.service")
        '';
      };
    };
}
