{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  pool = config.homelab.execPool;
  cfg = pool.shipper;
  pkg = pkgs.callPackage ../../pkgs/exec-pool/package.nix { };
  stageNames = [
    "evidence"
    "sendBack"
    "review"
    "post"
    "merge"
    "close"
    "refill"
  ];
  settings = pkgs.writeText "exec-pool-shipper.json" (
    builtins.toJSON {
      inherit (pool) repos;
      inherit (cfg)
        hosts
        stages
        reviewModel
        maxRounds
        maxChangedLines
        ;
      sweepSecs = 60;
      refill = {
        inherit (cfg.refill)
          label
          epics
          sessionsPerHost
          basePriority
          ;
      };
    }
  );
in
{
  options.homelab.execPool.shipper = {
    enable = lib.mkEnableOption "the pool shipper on the queue host";
    stages = lib.genAttrs stageNames (
      stage:
      mkOption {
        type = types.enum [
          "off"
          "dry-run"
          "on"
        ];
        default = "dry-run";
        description = "The ${stage} stage's mode: off does nothing, dry-run records what it would do, on acts. A ship_switches row lowers it at runtime.";
      }
    );
    reviewModel = mkOption {
      type = types.str;
      default = "sonnet";
      description = "The model the independent reviewer task runs on.";
    };
    maxRounds = mkOption {
      type = types.ints.between 1 5;
      default = 3;
      description = "Review rounds before a failing pull request is parked for its owner.";
    };
    maxChangedLines = mkOption {
      type = types.nullOr types.ints.positive;
      default = 400;
      description = "Changed lines over which a pull request is sent back to be split; null sets no limit.";
    };
    refill = {
      label = mkOption {
        type = types.nonEmptyStr;
        default = "agent:pool-ready";
        description = "The label of an issue ready for a session; refill moves it to agent:pool-running when it starts one.";
      };
      epics = mkOption {
        type = types.listOf types.ints.positive;
        default = [ ];
        example = [ 1137 ];
        description = "Epic issue numbers, highest priority first: refill starts an issue whose body says `Part of #E` for one of them. Empty starts none.";
      };
      sessionsPerHost = mkOption {
        type = types.attrsOf types.ints.unsigned;
        default = { };
        example = {
          acer-swift = 3;
          msi-ms7758 = 4;
        };
        description = "Sessions refill keeps live per host whose slots were seen in the last five minutes, keyed by the slots' host name.";
      };
      basePriority = mkOption {
        type = types.ints.between 0 19;
        default = 10;
        description = "The priority of a refilled session under the last epic; each earlier epic adds one, capped at 19 (20 is the urgent fix's).";
      };
    };
    hosts = mkOption {
      type = types.listOf types.str;
      default = lib.attrNames (import ../../flake-modules/hosts.nix).configurations.nixos;
      defaultText = lib.literalExpression "the flake's nixosConfigurations names, from flake-modules/hosts.nix";
      description = "The host names a pool-evidence block's parity line may say moved: the flake attributes `just parity` prints, which are also the hosts an owed deploy is recorded for.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = pool.enable && lib.elem "queue" pool.roles;
        message = "homelab.execPool.shipper: the shipper runs beside the queue; enable it on the host with homelab.execPool.roles containing \"queue\".";
      }
      {
        assertion =
          cfg.hosts != [ ] && lib.all (h: builtins.match "[a-z][a-z0-9-]{0,62}" h != null) cfg.hosts;
        message = "homelab.execPool.shipper.hosts: each a flake attribute name of [a-z][a-z0-9-]{0,62}, as ship_owed.host takes it (${toString cfg.hosts}).";
      }
      {
        assertion = config.sam.workers.ghHostsFile != null;
        message = "homelab.execPool.shipper: the shipper reads and writes GitHub with the token in sam.workers.ghHostsFile, which this host does not set.";
      }
    ];

    users.users.exec-pool-shipper = {
      isSystemUser = true;
      group = "exec-pool-shipper";
    };
    users.groups.exec-pool-shipper = { };
    homelab.postgresql.clients.exec_pool_shipper = {
      database = "exec_pool";
      users = [ "exec-pool-shipper" ];
    };

    systemd.services.exec-pool-shipper = {
      description = "The execution pool shipper: sessions' parked pull requests to review, merge and owed deploys";
      after = [
        "postgresql.target"
        "exec-pool-migrate.service"
        "network-online.target"
      ];
      requires = [ "exec-pool-migrate.service" ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      path = [ pkgs.gh ];
      environment = {
        EXEC_POOL_DB = "host=/run/postgresql dbname=exec_pool user=exec_pool_shipper";
        EXEC_POOL_SHIPPER_CONFIG = settings;
        GH_CONFIG_DIR = "%t/exec-pool-shipper";
        GH_NO_UPDATE_NOTIFIER = "1";
        GH_PROMPT_DISABLED = "1";
      };
      serviceConfig = {
        ExecStart = "${pkg}/bin/exec-pool-shipper";
        User = "exec-pool-shipper";
        Group = "exec-pool-shipper";
        DynamicUser = false;
        LoadCredential = [ "gh-hosts.yml:${config.sam.workers.ghHostsFile}" ];
        RuntimeDirectory = "exec-pool-shipper";
        Restart = "on-failure";
        RestartSec = 10;
        RestartPreventExitStatus = [ 78 ];
        MemoryMax = "256M";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        CapabilityBoundingSet = "";
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        RestrictNamespaces = true;
        LockPersonality = true;
        SystemCallFilter = [ "@system-service" ];
        RestrictAddressFamilies = [
          "AF_UNIX"
          "AF_INET"
          "AF_INET6"
        ];
      };
    };
  };
}
