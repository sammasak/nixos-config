{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.artex;
  inherit (config.sam.fleet) hosts listeners;
  host = config.networking.hostName;
  paddock = listeners.paddock-asus;
  ui = listeners.artex-ui;
  metricsListener = listeners.artex-metrics;
  paddockAddress = hosts.${paddock.host}.address;
  address = hosts.${host}.address;
  veth = "artex0";
  hostEnd = "10.234.0.1";
  guest = "10.234.0.2";
  api = 8787;
  metrics = 8789;
  nft = lib.getExe pkgs.nftables;
  modelUrl = "${paddock.url}/v1";
  edgeHeader = "X-Authentik-Username";
  uidHeader = "X-Authentik-Uid";
  useUid = cfg.ownerUid != null;
  activeHeader = if useUid then uidHeader else edgeHeader;
  activeUsers = if useUid then lib.attrValues cfg.edgeUserUids ++ [ cfg.ownerUid ] else cfg.edgeUsers;
  execStart = "${lib.getExe pkgs.artex} -addr ${guest}:${toString api} -data /var/lib/artex/data -proxy= -exec-uid -1";
  systemEnv = [
    "LOCALE_ARCHIVE"
    "TZDIR"
  ];
  cloudKeys = [
    "ANTHROPIC_API_KEY"
    "OPENAI_API_KEY"
    "ARTEX_LLM_PROXY"
    "ARTEX_ARCHIVE_STORAGE"
    "ARTEX_ARCHIVE_S3_ACCESS_KEY_ID"
    "ARTEX_ARCHIVE_S3_SECRET_ACCESS_KEY"
    "ARTEX_ARCHIVE_S3_SESSION_TOKEN"
    "ARTEX_UPDATE_CHECK"
    "ARTEX_TRUSTED_PROXIES"
    "ARTEX_SECRET_KEY"
    "ARTEX_CONFIG"
  ];
  named = [
    "ARTEX_LLM_PROVIDER"
    "ARTEX_LLM_BASE_URL"
    "ARTEX_LLM_MODEL"
    "ARTEX_PG_DSN"
    "ARTEX_METRICS_ADDR"
    "ARTEX_JWT_KEY_DIR"
    "ARTEX_SKILL_DIR"
    "ARTEX_TASK_BUDGET_TOKENS"
    "ARTEX_TASK_BUDGET_TURNS"
    "ARTEX_INTENT_BUDGET_TOKENS"
    "ARTEX_INTENT_BUDGET_TURNS"
    "ARTEX_EDGE_USER_HEADER"
    "ARTEX_EDGE_PEERS"
    "ARTEX_EDGE_USERS"
    "NORMA_DISABLE_RIPGREP"
    "PATH"
    "LOCALE_ARCHIVE"
    "TZDIR"
  ];
  table = pkgs.writeText "artex.nft" ''
    table inet artex
    delete table inet artex
    table inet artex {
      chain input {
        type filter hook input priority filter; policy accept;
        iifname != "${veth}" ip saddr ${guest} counter drop
        iifname != "${veth}" accept
        meta nfproto ipv6 drop
        ip saddr ${guest} ip daddr ${paddockAddress} tcp dport ${toString paddock.port} accept
        ip saddr ${guest} ip daddr ${hostEnd} tcp sport ${toString api} ct state established accept
        ip saddr ${guest} ip daddr ${hostEnd} tcp sport ${toString metrics} ct state established accept
        counter drop
      }
      chain output {
        type filter hook output priority filter; policy accept;
        tcp dport ${toString ui.port} fib daddr type local reject with tcp reset
        tcp dport ${toString metricsListener.port} fib daddr type local reject with tcp reset
        oifname != "${veth}" ip daddr ${guest} counter drop
        oifname != "${veth}" accept
        meta nfproto ipv6 drop
        ip saddr ${paddockAddress} tcp sport ${toString paddock.port} ip daddr ${guest} ct state established accept
        ip saddr ${hostEnd} ip daddr ${guest} tcp dport ${toString api} meta skuid { root, artex-ui } accept
        ip saddr ${hostEnd} ip daddr ${guest} tcp dport ${toString metrics} meta skuid { root, artex-metrics } accept
        counter drop
      }
      chain forward {
        type filter hook forward priority filter; policy accept;
        ip saddr ${guest} counter drop
        ip daddr ${guest} counter drop
        iifname != "${veth}" oifname != "${veth}" accept
        counter drop
      }
    }
  '';
  guestConfig = {
    system.stateVersion = config.system.stateVersion;
    nix.enable = false;
    documentation.enable = false;
    services.journald.storage = "volatile";
    networking = {
      useHostResolvConf = false;
      nameservers = [ ];
      enableIPv6 = false;
      firewall.enable = false;
      interfaces.${veth}.ipv4.routes = [
        {
          address = paddockAddress;
          prefixLength = 32;
          via = hostEnd;
        }
      ];
    };
    services.postgresql = {
      enable = true;
      package = pkgs.postgresql_18;
      settings.listen_addresses = lib.mkForce "";
      authentication = lib.mkForce ''
        local all postgres peer
        local artex artex peer
      '';
      ensureDatabases = [ "artex" ];
      ensureUsers = [
        {
          name = "artex";
          ensureDBOwnership = true;
        }
      ];
    };
    users = {
      users.artex = {
        isSystemUser = true;
        group = "artex";
      };
      groups.artex = { };
    };
    systemd.services.artex = {
      description = "ARTEX on Paddock: the standing service, scope-less (ADR 0100)";
      wantedBy = [ "multi-user.target" ];
      requires = [ "postgresql.target" ];
      after = [
        "postgresql.target"
        "network.target"
      ];
      environment = {
        ARTEX_LLM_PROVIDER = "ollama";
        ARTEX_LLM_BASE_URL = modelUrl;
        ARTEX_LLM_MODEL = (import ./paddock-arms.nix).served.stem;
        ARTEX_PG_DSN = "postgres:///artex?host=/run/postgresql&user=artex";
        ARTEX_METRICS_ADDR = "${guest}:${toString metrics}";
        ARTEX_JWT_KEY_DIR = "/var/lib/artex/keys";
        ARTEX_SKILL_DIR = "${pkgs.emptyDirectory}";
        ARTEX_TASK_BUDGET_TOKENS = "400000";
        ARTEX_TASK_BUDGET_TURNS = "80";
        ARTEX_INTENT_BUDGET_TOKENS = "120000";
        ARTEX_INTENT_BUDGET_TURNS = "25";
        ARTEX_EDGE_USER_HEADER = activeHeader;
        ARTEX_EDGE_PEERS = hostEnd;
        ARTEX_EDGE_USERS = lib.concatStringsSep "," activeUsers;
        NORMA_DISABLE_RIPGREP = "1";
        PATH = lib.mkForce "/var/empty";
      };
      serviceConfig = {
        ExecStart = execStart;
        User = "artex";
        Group = "artex";
        StateDirectory = [
          "artex"
          "artex/keys"
          "artex/data"
        ];
        StateDirectoryMode = "0700";
        WorkingDirectory = "/var/lib/artex";
        Restart = "on-failure";
        RestartSec = "10s";
        UMask = "0077";
        CapabilityBoundingSet = [ "" ];
        AmbientCapabilities = [ "" ];
        NoNewPrivileges = true;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectProc = "invisible";
        ProcSubset = "pid";
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        RemoveIPC = true;
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_UNIX"
        ];
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged @resources"
        ];
      };
    };
  };
  proxyUsers = [
    "artex-ui"
    "artex-metrics"
  ];
  proxy = user: port: description: {
    inherit description;
    requires = [ "container@artex.service" ];
    after = [ "container@artex.service" ];
    serviceConfig = {
      ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd --exit-idle-time=5min ${guest}:${toString port}";
      User = user;
      Group = user;
      CapabilityBoundingSet = [ "" ];
      NoNewPrivileges = true;
      PrivateTmp = true;
      PrivateDevices = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictAddressFamilies = [ "AF_INET" ];
      SystemCallArchitectures = "native";
      SystemCallFilter = [ "@system-service" ];
    };
  };
  artexUnit = config.containers.artex.config.systemd.services.artex;
  env = artexUnit.environment;
  guestSystemd = config.containers.artex.config.systemd;
in
{
  options.homelab.artex = {
    enable = lib.mkEnableOption "ARTEX on Paddock in the container `artex`, its UI for the edge on sam.fleet.listeners.artex-ui and its metrics for Prometheus on sam.fleet.listeners.artex-metrics";
    edgeUsers = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[A-Za-z0-9._@-]+");
      default = [
        "sammasak"
        "claude-coordinator"
      ];
      description = "Authentik usernames that sign in to ARTEX's one account with no password while homelab.artex.ownerUid is null: the ${edgeHeader} the edge's outpost sets, taken only from the UI proxy's end of ${veth} (ADR 0100). Empty refuses everyone.";
    };
    edgeUserUids = lib.mkOption {
      type = lib.types.attrsOf (lib.types.strMatching "[a-f0-9]{64}");
      default = {
        claude-coordinator = "4366f528b4656c16df8257aba4b619b5642a35dcfd1f47ea0c06a61fd1d702d9";
      };
      description = "Authentik uids, by label, that sign in to ARTEX's one account once homelab.artex.ownerUid is set: the ${uidHeader} the edge's outpost sets, taken only from the UI proxy's end of ${veth} (ADR 0100). claude-coordinator's uid was read live from /api/v3/core/users/me/ and survives a username rename. The owner's uid is homelab.artex.ownerUid, held apart because it is not yet known.";
    };
    ownerUid = lib.mkOption {
      type = lib.types.nullOr (lib.types.strMatching "[a-f0-9]{64}");
      default = null;
      description = "The owner's Authentik uid (${uidHeader}). While null, ARTEX's edge identity stays on ${edgeHeader} and homelab.artex.edgeUsers (ADR 0100), so the owner keeps access while the uid is unknown. Set it to the owner's uid to switch ARTEX to ${uidHeader} with homelab.artex.edgeUserUids and this uid, which a username rename no longer unseats.";
    };
  };

  config = lib.mkIf cfg.enable {
    containers.artex = {
      autoStart = true;
      ephemeral = false;
      privateNetwork = true;
      privateUsers = "pick";
      restartIfChanged = true;
      extraFlags = [
        "--inaccessible=/nix/var/nix/daemon-socket"
        "--inaccessible=/nix/var/nix/db"
        "--private-users-ownership=chown"
      ];
      extraVeths.${veth} = {
        hostAddress = hostEnd;
        localAddress = guest;
      };
      config = guestConfig;
    };

    networking.firewall.interfaces.${veth}.allowedTCPPorts = [ paddock.port ];

    system.checks = [ ((import ./artex-rendered.nix { inherit lib pkgs; }).check config) ];

    systemd.services = {
      artex-firewall = {
        description = "Load the table inet artex: the container reaches Paddock's listener and nothing else (ADR 0100)";
        before = [ "container@artex.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${nft} -f ${table}";
          ExecReload = "${nft} -f ${table}";
          ExecStop = "${nft} destroy table inet artex";
        };
        reloadIfChanged = true;
      };
      "container@artex" = {
        requires = [ "artex-firewall.service" ];
        after = [ "artex-firewall.service" ];
        unitConfig = {
          StartLimitIntervalSec = 600;
          StartLimitBurst = 3;
        };
        serviceConfig = {
          Restart = lib.mkForce "on-failure";
          RestartSec = "30s";
          MemoryMax = "1G";
          MemorySwapMax = 0;
          TasksMax = 512;
          CPUQuota = "200%";
        };
      };
      artex-ui =
        proxy "artex-ui" api
          "The edge's path to ARTEX's UI: sam.fleet.listeners.artex-ui to the container's API";
      artex-metrics =
        proxy "artex-metrics" metrics
          "Prometheus's path to ARTEX's metrics: sam.fleet.listeners.artex-metrics to the container's metrics listener";
    };
    users = {
      users = lib.genAttrs proxyUsers (n: {
        isSystemUser = true;
        group = n;
      });
      groups = lib.genAttrs proxyUsers (_: { });
    };

    systemd.sockets = {
      artex-ui = {
        description = "sam.fleet.listeners.artex-ui: ARTEX's UI for the edge host";
        wantedBy = [ "sockets.target" ];
        listenStreams = [ "${address}:${toString ui.port}" ];
        socketConfig.FreeBind = true;
      };
      artex-metrics = {
        description = "sam.fleet.listeners.artex-metrics: ARTEX's GET /metrics for the Prometheus host";
        wantedBy = [ "sockets.target" ];
        listenStreams = [ "${address}:${toString metricsListener.port}" ];
        socketConfig.FreeBind = true;
      };
    };

    assertions = [
      {
        assertion = paddock.host == host && ui.host == host && metricsListener.host == host;
        message = "modules/homelab/artex.nix: ARTEX runs on ${host}, but sam.fleet.listeners.paddock-asus serves ${paddock.host}, artex-ui ${ui.host} and artex-metrics ${metricsListener.host}; the container reaches only its own host's Paddock.";
      }
      {
        assertion =
          env.ARTEX_LLM_PROVIDER or null == "ollama" && env.ARTEX_LLM_BASE_URL or null == modelUrl;
        message = "modules/homelab/artex.nix: ARTEX's model must be provider ollama at ${modelUrl} (sam.fleet.listeners.paddock-asus), not ${
          env.ARTEX_LLM_PROVIDER or "unset"
        } at ${env.ARTEX_LLM_BASE_URL or "unset"}.";
      }
      {
        assertion =
          env.ARTEX_EDGE_PEERS or null == hostEnd && env.ARTEX_EDGE_USER_HEADER or null == activeHeader;
        message = "modules/homelab/artex.nix: ARTEX must take ${activeHeader} from ${hostEnd} alone, the UI proxy's end of ${veth}, not ${
          env.ARTEX_EDGE_USER_HEADER or "unset"
        } from ${env.ARTEX_EDGE_PEERS or "unset"}; any other peer could name itself a signed-in user.";
      }
      {
        assertion =
          lib.intersectLists cloudKeys (lib.attrNames env) == [ ]
          && !(artexUnit.serviceConfig ? EnvironmentFile)
          && !(artexUnit.serviceConfig ? Environment);
        message = "modules/homelab/artex.nix: ARTEX's unit sets ${toString (lib.intersectLists cloudKeys (lib.attrNames env))}${
          lib.optionalString (
            artexUnit.serviceConfig ? EnvironmentFile || artexUnit.serviceConfig ? Environment
          ) " Environment or EnvironmentFile"
        }; no cloud key, proxy, archive or update check reaches it.";
      }
      {
        assertion = lib.subtractLists named (lib.attrNames env) == [ ];
        message = "modules/homelab/artex.nix: ARTEX's environment holds ${toString (lib.subtractLists named (lib.attrNames env))}, outside its named list.";
      }
      {
        assertion =
          !config.containers.artex.config.nix.enable
          && config.containers.artex.config.networking.firewall.enable == false;
        message = "modules/homelab/artex.nix: the container must keep nix.enable = false (no daemon socket inside); the host table is its firewall.";
      }
      {
        assertion = lib.attrNames guestSystemd.globalEnvironment == systemEnv;
        message = "modules/homelab/artex.nix: the container's systemd.globalEnvironment holds ${toString (lib.attrNames guestSystemd.globalEnvironment)}, not only ${toString systemEnv}; every unit in it, ARTEX included, would inherit the rest.";
      }
      {
        assertion = !(guestSystemd.settings.Manager ? DefaultEnvironment);
        message = "modules/homelab/artex.nix: the container's systemd.settings.Manager sets DefaultEnvironment, which every unit in it, ARTEX included, inherits.";
      }
      {
        assertion = env.ARTEX_METRICS_ADDR or null == "${guest}:${toString metrics}";
        message = "modules/homelab/artex.nix: ARTEX_METRICS_ADDR is ${
          env.ARTEX_METRICS_ADDR or "unset"
        }, not ${guest}:${toString metrics}; the metrics listener binds the veth address only, which the table admits from the artex-metrics proxy.";
      }
      {
        assertion = !(artexUnit.serviceConfig ? PassEnvironment);
        message = "modules/homelab/artex.nix: ARTEX's unit sets PassEnvironment, which hands it the container manager's variables.";
      }
      {
        assertion = artexUnit.serviceConfig.ExecStart == execStart;
        message = "modules/homelab/artex.nix: ARTEX's ExecStart is not the module's own (${execStart}); a changed command line can set variables or flags past the named list.";
      }
    ];
  };
}
