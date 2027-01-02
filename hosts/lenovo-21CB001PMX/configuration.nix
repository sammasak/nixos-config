{
  config,
  lib,
  pkgs,
  ...
}:
let
  slots = map (n: "dev${toString n}") (lib.range 1 config.sam.workers.slots);
  window =
    h: minute:
    let
      inherit (config.sam.fleet.hosts.${h}) power;
      at =
        s:
        let
          t = map lib.toIntBase10 (lib.splitString ":" (lib.last (lib.splitString " " s)));
        in
        lib.head t * 60 + lib.last t;
      hour = lib.fixedWidthNumber 2;
      spec =
        wake:
        "${lib.head (lib.splitString " " wake)} ${hour ((at wake - minute + 59) / 60)}..${
          hour ((at power.off - 120 - 45 - minute) / 60)
        }:${hour minute}/15";
      specs = map spec (lib.toList power.wake);
    in
    if lib.length specs == 1 then lib.head specs else specs;
in
{
  imports = [
    ./hardware-configuration.nix
    (import ../../modules/hardware/disko-single-ext4.nix "/dev/disk/by-id/nvme-SAMSUNG_MZVL2512HCJQ-00BL7_S64KNX1T235655")

    ../../modules/hardware/video/intel.nix

    # Default boot mode.
    ../../modules/specialisations/desktop.nix

    ../../modules/homelab/authentik-offhost.nix

    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/fleet-status.nix
    ../../modules/homelab/shipping-metrics.nix
    ../../modules/homelab/fork-metrics.nix
    ../../modules/homelab/fork-sync.nix
    ../../modules/homelab/factory-outcomes.nix
    ../../modules/homelab/factory-pick.nix
    ../../modules/homelab/herdr-metrics.nix
    ../../modules/homelab/usage-reset-pages.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
    ../../modules/homelab/deploy-units.nix
    ../../modules/homelab/nixpkgs-weekly-lane.nix
    ../../modules/homelab/alert-finding.nix
    ../../modules/homelab/assistant-notes-server.nix
    ./switch-safety-check.nix
  ];

  sam = {
    profile = {
      username = "lukas";
      hostname = "lenovo-21CB001PMX";
      pi = true;
      nativeOtel = true;
    };
    storeCache.enable = true;
    workers = {
      egressPagesOwner = true;
      slots = 2;
    };
    cliTools.factum.enable = true;
    cliTools.nixAudit.enable = true;
    claude = {
      bulkReader.enable = true;
      memorySync.enable = true;
      nightlyRetro.enable = true;
    };
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "claude-code-skills"
      "devenv-platform"
      "factum"
      "herman"
      "knowledge"
      "llm-gateway"
      "nixos-config"
      "rf-proto"
      ".cache/wt"
    ];
    # The worker hosts; their declared nspawn workers are workspaces in the host's Herdr (docs/nspawn-workers.md).
    herdr.machines = [
      {
        label = "acer-swift";
        target = "acer-swift";
      }
      {
        label = "msi-ms7758";
        target = "msi-ms7758";
      }
      {
        label = "asus-b460m";
        target = "asus-b460m";
      }
      {
        label = "lenovo-21CB001PMX";
        target = "lenovo-21CB001PMX";
      }
    ];
    # As the always-on control plane, lenovo sends every host with a fleet power window its wake.
    powerSchedule.waker.enable = true;
    memory = {
      ram = "15667M";
      caps = {
        "system-nixwork.slice" = {
          max = "6400M";
          swapMax = "1600M";
        };
        # the measured cores-2 build peak is 6118 MiB with no swap: MemoryHigh throttles first, MemoryMax fails the
        # build, not the host
        "nix-daemon.service" = {
          high = "6G";
          max = "6400M";
          swapMax = "1600M";
        };
        # All login users combined, a client-side evaluation included; NOT MemoryHigh, or a runaway
        # stalls every session instead of being killed. The idle sessions' 4.6 GiB that cannot be dropped plus the
        # largest measured unit (3.0 GiB), 7782M, fit under it with 250M to spare (flake-modules/host-invariants-check.nix).
        "user.slice" = {
          max = "8032M";
          swapMax = "2008M";
        };
      };
      # the LAN's DNS and the way in keep answering while the user slice and a build are both at their caps
      floors = {
        "adguardhome.service" = "256M";
        "sshd.service" = "64M";
      };
      expendable."environments.slice" =
        "the night slots and the units that serve only them: a guest's work is redone, DNS, ntfy and the deploys are not";
    };

    # ThinkPad-class laptop: thinkfan with the quiet curve instead of thermald.
    thermal.platform = "thinkpad";
  };
  services.devEnvironments = {
    prefix = "lenovo";
    hostEgress = [
      "anthropic"
      "gateway"
    ];
    pool.memory = "6G";
    nameservers = lib.mkForce [ "1.1.1.1" ];
    instances = lib.genAttrs slots (_: {
      memory.max = "3G";
    });
  };

  # Declared here, not in a module every host imports, so acer never
  # decrypts the private signing key — it only needs the public half already
  # in nix.settings.trusted-public-keys.
  sops.secrets."nix_signing_key" = {
    sopsFile = ../../secrets/homelab/nix-signing-key.yaml;
    owner = "root";
    mode = "0400";
  };
  boot.binfmt = {
    emulatedSystems = [ "aarch64-linux" ];
    addEmulatedSystemsToNixSandbox = false;
  };

  # Signs deploy-rs closures pushed to acer, whose trusted-users = [ "root" ]
  # would otherwise reject anything copied in over SSH as lukas.
  nix.settings.secret-key-files = [ config.sops.secrets."nix_signing_key".path ];

  # A cold devenv gate builds cargo-semver-checks from source in the daemon,
  # outside every user cgroup and oomd's reach; at cores 8 it peaked at 7.5 GiB plus 1.6 GiB swap
  # on acer, at cores 2 at 6.1 GiB with none. The cap keeps a build from pushing the control plane
  # into zram exhaustion; MemoryHigh throttles first, MemoryMax fails the build, not the host.
  nix.settings = {
    max-jobs = 2;
    cores = 2;
    extra-sandbox-paths = [
      "/run/binfmt"
      config.boot.binfmt.registrations.aarch64-linux.interpreterSandboxPath
    ];
  };
  # The whole memory budget (modules/core/memory-budget.nix): 15.3 GiB of MemTotal; every MemoryMax on the host
  # (these two, and alloy 256M, node-exporter 64M, backup-metrics 64M, journal-metrics 16M, shipping-metrics 96M, fork-metrics 48M,
  # factory-outcomes 224M, nav-metrics 48M and shunt-metrics 48M from their modules) plus the floors fits in it. The kernel, page tables and the zram store (about 1 GiB
  # measured) are outside: the caps meet only with the daemon pushed past its MemoryHigh while the user slice is at
  # its ceiling. Swap is a quarter of each cap, as the worker pools: zram is charged to no cgroup.
  # the deploy-<host> units (modules/homelab/deploy-units.nix) and dry-activate share the daemon's budget: both build the
  # toplevel before deploy-rs evaluates, so the two do not peak together; the budget counts the slice, not the daemon in it.
  # The switch that moves it restarts the daemon; a build already running finishes outside the slice (KillMode=process).
  systemd = {
    services = {
      nix-daemon.serviceConfig.Slice = "system-nixwork.slice";
      adguardhome.serviceConfig.OOMScoreAdjust = -900;
      sshd.serviceConfig.OOMScoreAdjust = -900;
    }
    // lib.genAttrs (map (s: "container@${s}") slots) (_: {
      serviceConfig = {
        CPUQuota = "400%";
        MemorySwapMax = lib.mkForce 0;
        OOMScoreAdjust = 500;
      };
    })
    //
      lib.genAttrs
        (
          [
            "cadvisor"
            "exec-pool-push-filter"
            "nav-metrics-guest@"
            "worker-metrics"
          ]
          ++ map (s: "shunt-metrics-guest-${s}") slots
        )
        (_: {
          serviceConfig = {
            Slice = "environments.slice";
            OOMScoreAdjust = 500;
          };
        });
    slices.environments.sliceConfig = {
      CPUWeight = 20;
      IOWeight = 20;
    };
    tmpfiles.rules = [
      "d /run/deploy 0755 root root -"
      "f /run/deploy/lane.lock 0644 root root -"
    ];
  };

  homelab = {
    assistant.notes.serve = true;
    deployUnits = {
      enable = true;
      deployerCalendar = "*-*-* *:07/15";
      hosts = {
        acer-swift.calendar = "*-*-* *:00/15";
        msi-ms7758.calendar = window "msi-ms7758" 10;
        asus-b460m.calendar = window "asus-b460m" 5;
        black-pi = {
          calendar = "*-*-* *:02/15";
          needs = [ "msi-ms7758" ];
          needsOnlyToBuild = true;
        };
      };
    };
    nixpkgsWeeklyLane = {
      enable = true;
      inputs = [
        "herman"
        "llm-gateway"
        "factum"
        "nix-audit"
        "paddock"
      ];
    };
    journalCollector.enable = true;
    shuntMetrics.enable = true;
    alertFindings.enable = true;
    dns.rewrites = [
      # Wildcard and apex to Caddy on the edge host (modules/homelab/edge.nix). External-DNS
      # writes AdGuard *filtering rules*, not rewrites, which persist under
      # mutableSettings; a stale one could pin a name to the old address.
      {
        domain = "*.sammasak.dev";
        answer = config.sam.fleet.hosts.${config.sam.fleet.edge}.address;
      }
      {
        domain = "sammasak.dev";
        answer = config.sam.fleet.hosts.${config.sam.fleet.edge}.address;
      }
      {
        domain = "dns.sammasak.dev";
        answer = config.sam.fleet.hosts.${config.networking.hostName}.address;
      } # AdGuard Home on host
    ];
  };

  # secrets/ is edited here, where the personal age key lives (nixos-config's devenv has them too)
  environment.systemPackages = with pkgs; [
    sops
    age
  ];
}
