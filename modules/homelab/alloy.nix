# The host's one upstream services.alloy instance; each module that ships through it adds a fragment.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.alloy;
  levels = [
    "generally-available"
    "public-preview"
    "experimental"
  ];
  configDir = pkgs.linkFarm "alloy-config" (
    lib.mapAttrsToList (name: text: {
      name = "${name}.alloy";
      path = pkgs.writeText "${name}.alloy" text;
    }) cfg.fragments
  );
in
{
  imports = [ ./failure-pages.nix ];

  options.homelab.alloy = {
    fragments = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      description = "Alloy configuration, one `<name>.alloy` file per entry (name `[a-z0-9-]+`) in one store directory: a change restarts Alloy through its readiness probe instead of a reload that keeps the last valid config. Component names must be unique across fragments. The fragments share one process: a change to any, or a restart for one (a rotated token), restarts them all.";
    };
    files = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      readOnly = true;
      default = lib.mapAttrs (name: _: "${configDir}/${name}.alloy") cfg.fragments;
      defaultText = lib.literalMD "each fragment's path in the store directory";
      description = "Each fragment's file as Alloy reads it, for a test that runs one fragment; derived, not set.";
    };
    address = lib.mkOption {
      type = lib.types.enum [
        "127.0.0.1"
        "0.0.0.0"
      ];
      default = "127.0.0.1";
      description = "Address of Alloy's HTTP server (/metrics, /-/ready): loopback unless a module serves its metrics to the fleet.";
    };
    port = lib.mkOption {
      type = lib.types.port;
      default = 12345;
      description = "Port of Alloy's HTTP server.";
    };
    stabilityLevel = lib.mkOption {
      type = lib.types.enum levels // {
        merge =
          _: defs: lib.findFirst (l: lib.elem l (map (d: d.value) defs)) null (lib.reverseList levels);
      };
      default = "generally-available";
      description = "The least stable component any fragment may use (`alloy run --stability.level`); of several definitions the least stable wins.";
    };
    memoryMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 256;
      description = "MemoryMax in MiB; the Go heap target GOMEMLIMIT is 25/32 of it, so a catch-up of a backlog meets the heap target before an OOM kill.";
    };
    runFlags = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      readOnly = true;
      default = [
        "--stability.level=${cfg.stabilityLevel}"
        "--disable-reporting"
      ];
      defaultText = lib.literalMD "the stability level and `--disable-reporting`";
      description = "The flags of `alloy run` besides its listener, for a test that runs a fragment as deployed; derived, not set.";
    };
  };

  config = lib.mkIf config.services.alloy.enable {
    services.alloy = {
      configPath = configDir;
      extraFlags = cfg.runFlags ++ [ "--server.http.listen-addr=${cfg.address}:${toString cfg.port}" ];
    };

    homelab.failurePages.alloy = {
      unit = "alloy";
      message = "alloy failed on ${config.networking.hostName}";
    };

    system.checks = [
      (pkgs.runCommand "alloy-config-check" { nativeBuildInputs = [ config.services.alloy.package ]; } ''
        alloy validate --stability.level=${cfg.stabilityLevel} ${configDir}
        touch $out
      '')
    ];

    systemd.services.alloy = {
      environment.GOMEMLIMIT = "${toString (cfg.memoryMiB * 25 / 32)}MiB";
      startLimitIntervalSec = 600;
      startLimitBurst = 4;
      serviceConfig = {
        # Local only: a probe of a peer would fail the host deploy whenever it is away. It covers the config load.
        ExecStartPost = "${pkgs.curl}/bin/curl -fsS -o /dev/null --max-time 2 --retry 30 --retry-delay 2 --retry-connrefused --retry-max-time 60 http://127.0.0.1:${toString cfg.port}/-/ready";
        TimeoutStartSec = 90;
        MemoryMax = "${toString cfg.memoryMiB}M";
        # mkForce: upstream's 2 s spends the start limit in seconds, so a rollback's own start could be refused.
        RestartSec = lib.mkForce 30;
        MemorySwapMax = lib.mkDefault 0;
        StateDirectoryMode = "0700";
        CapabilityBoundingSet = "";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
          "AF_NETLINK"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        SystemCallArchitectures = "native";
        UMask = "0077";
      };
    };

    assertions = [
      {
        assertion = lib.all (n: builtins.match "[a-z0-9-]+" n != null) (lib.attrNames cfg.fragments);
        message = "modules/homelab/alloy.nix: homelab.alloy.fragments names are [a-z0-9-]+ (not: ${toString (lib.attrNames cfg.fragments)}); another name would put its file where Alloy does not read it.";
      }
      {
        assertion = cfg.fragments != { };
        message = "modules/homelab/alloy.nix: services.alloy is on with no homelab.alloy.fragments: Alloy would run an empty config.";
      }
    ];
  };
}
