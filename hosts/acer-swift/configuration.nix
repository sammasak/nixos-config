{
  config,
  lib,
  pkgs,
  ...
}:
let
  devs = [
    "dev1"
    "dev2"
  ];
  pis = [
    "pi1"
    "pi2"
  ];
in
{
  imports = [
    ./hardware-configuration.nix
    (import ../../modules/hardware/disko-single-ext4.nix "/dev/disk/by-id/nvme-INTEL_SSDPEKNW010T8_BTNH014425J11P0B")

    ../../modules/hardware/video/intel.nix
    ../../modules/homelab/edge.nix
    ../../modules/homelab/llm-gateway.nix
    ../../modules/homelab/authentik.nix
    ../../modules/homelab/postgresql.nix
    ../../modules/workers/agents.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
    ../../modules/homelab/monitoring/alloy-otlp.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/scheduled-gate.nix
  ];

  homelab = {
    journalCollector.enable = true;
    alloyOtlp.enable = true;
    shuntMetrics.enable = true;
    # the always-on heavy host: msi and asus are off at night
    scheduledGate.enable = true;
    llmGateway.asus.enable = true;
    llmGateway.piLane.enable = true;
  };

  sam = {
    profile = {
      username = "lukas";
      hostname = "acer-swift";
      # herdr host: Pi run viewer panes run pi-view here (devenv-platform#28).
      pi = true;
      nativeOtel = true;
    };
    agents = {
      enable = true;
      slots = 1;
      repos = map (r: "sammasak/${r}") [
        "nixos-config"
        "skills"
        "alert-bridge"
        "factum"
        "nix-audit"
        "llm-gateway"
        "rf-proto"
        "herman"
        "devenv-platform"
        "paddock"
        "pi-harness"
      ];
    };
    memory = {
      ram = "15672M";
      caps = {
        "user.slice" = {
          max = "9G";
          swapMax = "2G";
        };
        "system-nixwork.slice" = {
          max = "6G";
          swapMax = "1536M";
        };
        "system-gate.slice" = {
          max = "11G";
          swapMax = "2G";
        };
      };
      expendable = {
        "environments.slice" = "the guests: a guest's work is redone, a host service's outage is not";
        "environments-agents.slice" = "the agent slots, the same as their parent environments.slice";
        "system-nixwork.slice" =
          "nix-daemon's builds, which fail and are retried, never the host's services";
        "system-gate.slice" =
          "the scheduled gate: a run killed records nothing and the next timer gates that head again";
      };
    };
    workers = {
      ghHostsFile = "/home/${config.sam.profile.username}/.config/gh/hosts.yml";
    };
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "claude-code-skills"
      "knowledge"
      "nixos-config"
      ".cache/wt"
    ];

    # Power-profiles-daemon still provides the battery-aware system profile; EPP
    # keeps sustained work balanced instead of forcing a power-saving bias.
    thermal.energyPerformancePreference = "balance_performance";
  };
  nix.settings.max-jobs = 3;

  services.devEnvironments = {
    prefix = "acer";
    pool.memory = "9G";
    instances =
      lib.genAttrs devs (_: {
        headlessAgents = [ "claude" ];
        egress.github = { inherit (config.sam.agents) repos; };
        memory.reserved = "2G";
      })
      // lib.genAttrs pis (_: {
        headlessAgents = [ "pi" ];
        egress.github = { inherit (config.sam.agents) repos; };
        memory.reserved = "512M";
      });
  };
  security.polkit.extraConfig = ''
    polkit.addRule(function(action, subject) {
      if (action.id == "org.freedesktop.machine1.shell" && subject.user == "lukas"
          && ${builtins.toJSON (devs ++ pis)}.indexOf(action.lookup("machine")) >= 0
          && action.lookup("user") == "lukas") {
        return polkit.Result.YES;
      }
    });
  '';

  # Headless shell mode remains the default for the always-on worker. The GUI
  # variant is an explicit boot-menu specialisation for daily laptop use.
  specialisation.desktop.configuration = {
    imports = [ ../../modules/specialisations/desktop.nix ];
  };

  # WiFi powersave lets the NIC enter deep states, causing ~300-500 ms link
  # drops that break long-lived LAN connections.
  # See vault: homelab/acer-swift-wifi-resilience.md
  networking.networkmanager.wifi.powersave = false;
  boot.extraModprobeConfig = ''
    options iwlwifi power_save=0
  '';

  # Defence in depth for what the retry loop cannot reach: NetworkManager
  # wedged, driver stuck, associated but carrying no traffic.
  systemd = lib.mkMerge [
    {
      tmpfiles.rules = map (n: "d /run/agents/${n} 0755 root root -") devs;
      services = {
        nix-daemon.serviceConfig = {
          Slice = "system-nixwork.slice";
          OOMScoreAdjust = 250;
        };
        scheduled-gate.serviceConfig = {
          Slice = "system-gate.slice";
          OOMScoreAdjust = 600;
        };
        wifi-selfheal = {
          description = "Reconnect WiFi when the LAN gateway is unreachable (headless self-heal)";
          after = [ "NetworkManager.service" ];
          serviceConfig.Type = "oneshot";
          path = [
            pkgs.iputils
            pkgs.networkmanager
            pkgs.util-linux
          ];
          enableStrictShellChecks = true;
          script = ''
            if ! ping -c3 -W2 ${config.sam.fleet.gateway} >/dev/null 2>&1; then
              logger -t wifi-selfheal "LAN gateway ${config.sam.fleet.gateway} unreachable — bouncing wlp0s20f3"
              nmcli device disconnect wlp0s20f3 || true
              sleep 2
              nmcli device connect wlp0s20f3 || systemctl restart NetworkManager.service
            fi
          '';
        };
      };
      timers.wifi-selfheal = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "5min";
          OnUnitActiveSec = "3min";
        };
      };
    }
    {
      services =
        lib.genAttrs (map (n: "container@${n}") (lib.attrNames config.services.devEnvironments.instances))
          (_: {
            serviceConfig.OOMScoreAdjust = 500;
          });
    }
  ];

  # the workers' cap and 2.5G for Authentik and the rest
  # inside the 15.6 GiB the kernel reports
  assertions = [
    {
      assertion = config.services.devEnvironments.pool.memory / 1048576 + 2560 <= 15974;
      message = "hosts/acer-swift: the workers' pool.memory and 2.5G for the host exceed its 15.6 GiB of RAM.";
    }
  ];
}
