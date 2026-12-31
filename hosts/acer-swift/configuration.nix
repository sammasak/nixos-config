{
  config,
  lib,
  pkgs,
  ...
}:
let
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
    ../../modules/homelab/assistant-secrets.nix
    ../../modules/homelab/assistant-search.nix
    ../../modules/homelab/assistant-fleet.nix
    ../../modules/homelab/assistant-maps.nix
    ../../modules/homelab/assistant-prometheus.nix
    ../../modules/homelab/fleet-status.nix
    ../../modules/homelab/assistant-knowledge.nix
    ../../modules/homelab/assistant-speech.nix
    ../../modules/homelab/assistant-models.nix
    ../../modules/homelab/assistant-settings.nix
    ../../modules/homelab/authentik.nix
    ../../modules/homelab/postgresql.nix
    ../../modules/workers/agents.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/herdr-metrics.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
    ../../modules/homelab/monitoring/alloy-otlp.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/flake-check.nix
    ../../modules/homelab/nixpkgs-weekly.nix
  ];

  homelab = {
    assistant = {
      enable = true;
      models = {
        homelab-general = {
          name = "Assistant";
          base_model_id = "local";
          params.system = "You are the household's assistant. Answer briefly and plainly, and say when you are unsure.";
          meta.description = "The local model, short answers.";
        };
        homelab-svenska = {
          name = "Assistent (svenska)";
          base_model_id = "local";
          params.system = "Du är hushållets assistent. Svara alltid på svenska, kort och tydligt, och säg till när du är osäker.";
          meta.description = "Den lokala modellen, svarar på svenska.";
        };
        homelab-ops = {
          name = "Homelab";
          base_model_id = "local";
          params = {
            function_calling = "native";
            system = "You are the homelab's assistant. Hosts: lenovo (deployer), acer-swift (always on), black-pi (monitoring), msi-ms7758 and asus-b460m (off at night). The factory is the agents that turn GitHub issues into merged PRs. Answer live questions from your tools, never from memory.";
          };
          meta = {
            description = "The local model with the fleet, Prometheus and notes tools, and GitHub when it is declared.";
            toolIds =
              map
                (
                  id:
                  "server:${
                    lib.optionalString (config.homelab.assistant.toolServers.${id}.type == "mcp") "mcp:"
                  }${id}"
                )
                (
                  lib.filter (id: config.homelab.assistant.toolServers ? ${id}) [
                    "fleet"
                    "prometheus"
                    "notes"
                    "github"
                  ]
                );
          };
        };
      };
    };
    journalCollector.enable = true;
    alloyOtlp.enable = true;
    shuntMetrics.enable = true;
    # the always-on heavy host: msi and asus are off at night
    flakeCheck.enable = true;
    llmGateway = {
      asus.enable = true;
      assistant.enable = true;
      piLane.enable = true;
    };
    nixpkgsWeekly.pull.enable = true;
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
      inherit (config.sam.workers) repos;
    };
    memory = {
      ram = "15672M";
      caps = {
        "user.slice" = {
          max = "9G";
          swapMax = "2G";
        };
        "system-nixwork.slice" = {
          max = "10G";
          swapMax = "1536M";
        };
        "heavy.slice".high = "10G";
      };
      transient = {
        "authentik-migrate.service" =
          "Authentik's migrations: a oneshot that runs before authentik and authentik-worker start, never beside them";
        "authentik-state-read.service" =
          "a read-only dump of Authentik's state into the journal, started only by hand and done in seconds, never part of the steady state";
      };
      expendable = {
        "environments.slice" = "the guests: a guest's work is redone, a host service's outage is not";
        "environments-agents.slice" = "the agent slots, the same as their parent environments.slice";
        "system-nixwork.slice" =
          "nix-daemon's builds, which fail and are retried, never the host's services";
      };
    };
    workers.slots = 3;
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
    hostEgress = [
      "anthropic"
      "gateway"
    ];
    pool.memory = "9G";
    instances =
      lib.genAttrs pis (_: {
        headlessAgents = [ "pi" ];
        egress.github = { inherit (config.sam.workers) repos; };
        memory.reserved = "512M";
        memory.max = "2560M";
        shell = true;
      })
      // lib.genAttrs (map (n: "dev${toString n}") (lib.range 1 config.sam.workers.slots)) (_: {
        memory.reserved = lib.mkForce "1G";
        memory.max = "4G";
      });
  };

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
      tmpfiles.rules = map (n: "d /run/agents/dev${toString n} 0755 root root -") (
        lib.range 1 config.sam.workers.slots
      );
      services = {
        nix-daemon.serviceConfig = {
          Slice = "system-nixwork.slice";
          OOMScoreAdjust = 250;
          MemoryHigh = "9G";
          MemoryMax = "10G";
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
    {
      services =
        lib.genAttrs
          (map (n: "shunt-metrics-guest-dev${toString n}") (lib.range 1 config.sam.workers.slots))
          (_: {
            serviceConfig = {
              Slice = "environments.slice";
              OOMScoreAdjust = 500;
            };
          });
    }
    { slices.environments.sliceConfig.MemoryLow = lib.mkForce 0; }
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
