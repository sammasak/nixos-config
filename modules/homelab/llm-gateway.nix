# llm-gateway as a host service. From the LAN lenovo reaches 8081, and black-pi's Prometheus and lenovo's pi-ticket
# (/status) 9091 (sam.fleet.listeners gateway-api and gateway-admin); Caddy reaches 8081 over loopback. Any process on acer still reaches 9091 over loopback. llm-gateway.toml is the
# one deployed config: a model or provider change lands there. Without state.sqlite3 the unit is skipped, not failed, and a
# database restored after the switch needs `systemd-tmpfiles --create` (the Z rule below), then
# `systemctl start llm-gateway`.
{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  fw = config.networking.firewall;
  state = "/var/lib/llm-gateway";
  db = "${state}/state.sqlite3";
  cfg = config.homelab.llmGateway;
  settingsFormat = pkgs.formats.toml { };
  asus = (import ./llm-gateway-asus.nix { inherit lib; }).settings {
    address = config.sam.fleet.hosts.asus-b460m.address;
    paddockPort = config.sam.fleet.listeners.paddock-asus.port;
    inherit ((import ./paddock-arms.nix).served) stem;
  };
  piLane = import ./llm-gateway-pi-lane.nix;
  assistant = import ./llm-gateway-assistant.nix;
  base = builtins.fromTOML (builtins.readFile ./llm-gateway.toml);
  configFile = settingsFormat.generate "llm-gateway.toml" cfg.settings;
  catalog = cfg.settings;
  credentials = "/run/credentials/llm-gateway.service/";
  fileReads =
    v:
    if builtins.isAttrs v then
      lib.concatLists (
        lib.mapAttrsToList (
          k: x: if lib.hasSuffix "_file" k && builtins.isString x then [ x ] else fileReads x
        ) v
      )
    else if builtins.isList v then
      lib.concatMap fileReads v
    else
      [ ];
  badReads = builtins.filter (f: !lib.hasPrefix credentials f) (fileReads catalog);
  keyFiles = lib.unique (
    map (lib.removePrefix credentials) (builtins.filter (lib.hasPrefix credentials) (fileReads catalog))
  );
  badCredentials = builtins.filter (
    c:
    let
      parts = lib.splitString ":" c;
    in
    !(
      builtins.length parts == 2
      && lib.hasPrefix "/run/secrets/llm-gateway/" (lib.last parts)
      && lib.elem (lib.head parts) keyFiles
    )
  ) config.systemd.services.llm-gateway.serviceConfig.LoadCredential;
  providers = lib.listToAttrs (
    map (p: lib.nameValuePair (p.name or "") p) (catalog.providers or [ ])
  );
  badProviders = builtins.filter (
    p:
    !(
      p ? name
      && p ? base_url
      && lib.elem (p.kind or null) [
        "gemini"
        "cloudflare"
        "self-hosted"
        "openai"
      ]
      && (p.kind == "self-hosted" || p ? api_key_file)
    )
  ) (catalog.providers or [ ]);
  badModels = builtins.filter (
    m:
    !(
      lib.all (f: m ? ${f}) [
        "provider"
        "id"
        "tier"
        "cost_class"
        "enabled"
        "context_window"
      ]
      && lib.elem m.cost_class [
        "free"
        "prepaid-capped"
        "trial-credit"
        "paid"
        "unknown"
      ]
      && providers ? ${m.provider}
      && (
        !m.enabled
        || m.cost_class == "free"
        || (m.cost_class == "prepaid-capped" && providers.${m.provider} ? billing)
      )
    )
  ) (catalog.models or [ ]);
in
{
  imports = [
    ./sqlite-backup.nix
    {
      options.homelab.llmGateway.asus.enable =
        lib.mkEnableOption "asus's Paddock as the tier-3 provider, a floor that may be off (llm-gateway-asus.nix's settings)";
    }
    {
      options.homelab.llmGateway.settings = lib.mkOption {
        inherit (settingsFormat) type;
        description = "The gateway's config, rendered with pkgs.formats.toml: llm-gateway.toml's catalog, after asus's provider when homelab.llmGateway.asus.enable is set and before the pi-lane, pi-ticket and pi-ticket-free projects when homelab.llmGateway.piLane.enable is, and the assistant project when homelab.llmGateway.assistant.enable is.";
      };
    }
    {
      options.homelab.llmGateway.piLane.enable =
        lib.mkEnableOption "the pi-lane, pi-ticket and pi-ticket-free projects, which require matching entries in the project-keys secret";
    }
    {
      options.homelab.llmGateway.assistant.enable =
        lib.mkEnableOption "the assistant project, restricted to the local Paddock model, which requires an assistant entry in the project-keys secret";
    }
  ];
  homelab.llmGateway.settings = lib.mkMerge [
    (lib.mkIf cfg.asus.enable asus)
    base
    (lib.mkIf cfg.piLane.enable piLane.settings)
    (lib.mkIf cfg.assistant.enable assistant.settings)
  ];

  homelab.sqliteBackups.llm-gateway = {
    database = db;
    tables = [
      "ledger"
      "signatures"
    ];
    floorTables = [ "ledger" ];
    user = "llm-gateway";
    startAt = "*-*-* 03:20:00";
  };

  # a static user: the state directory and its backups belong to it across restarts
  users.users.llm-gateway = {
    isSystemUser = true;
    group = "llm-gateway";
  };
  users.groups.llm-gateway = { };
  sops.secrets = lib.listToAttrs (
    map (
      n:
      lib.nameValuePair "llm-gateway/${n}" {
        sopsFile = ../../secrets/homelab/llm-gateway.yaml;
        owner = "root";
        mode = "0400";
        restartUnits = [ "llm-gateway.service" ];
      }
    ) keyFiles
  );

  # Z: a migrated database keeps the pod's uid (65532) or root's, and the gateway then cannot write it
  systemd.tmpfiles.rules = [
    "d ${state} 0700 llm-gateway llm-gateway -"
    "Z ${state} - llm-gateway llm-gateway -"
  ];

  systemd.services.llm-gateway = {
    description = "llm-gateway: OpenAI-compatible routing to models that cannot bill by usage";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    unitConfig.ConditionPathExists = db;
    serviceConfig = {
      ExecStart = "${lib.getExe pkgs.llmGateway} ${configFile}";
      LoadCredential = map (n: "${n}:${config.sops.secrets."llm-gateway/${n}".path}") keyFiles;
      User = "llm-gateway";
      Group = "llm-gateway";
      Restart = "on-failure";
      RestartSec = 5;
      TimeoutStopSec = 60;
      ReadWritePaths = [ state ];
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      RestrictAddressFamilies = [
        "AF_INET"
        "AF_INET6"
        "AF_UNIX"
      ];
      # an idle start peaks at 3.3 MB; OOMScoreAdjust below zero, since every caller goes through it
      MemoryMax = "256M";
      MemorySwapMax = 0;
      OOMScoreAdjust = -100;
    };
  };

  assertions = [
    {
      assertion = !cfg.piLane.enable || piLane.freeCatalog catalog.models;
      message = "pi-ticket-free requires every enabled model in hosted tiers 1 and 2 to be free.";
    }
    {
      assertion = badReads == [ ] && badCredentials == [ ];
      message = "modules/homelab/llm-gateway.nix: the gateway reads ${toString badReads} outside ${credentials}, or LoadCredential ${toString badCredentials} does not load a config key from /run/secrets/llm-gateway/.";
    }
    {
      # the toml's own listen ports, parsed: the firewall opens the listeners' (modules/core/fleet.nix)
      assertion =
        lib.last (lib.splitString ":" catalog.server.listen)
        == toString config.sam.fleet.listeners.gateway-api.port
        &&
          lib.last (lib.splitString ":" catalog.server.admin_listen)
          == toString config.sam.fleet.listeners.gateway-admin.port;
      message = "modules/homelab/llm-gateway.toml: [server] listen ${catalog.server.listen} and admin_listen ${catalog.server.admin_listen} must use sam.fleet.listeners.gateway-api's and gateway-admin's ports.";
    }
    {
      assertion = lib.all (i: i == "lo") fw.trustedInterfaces;
      message = "modules/homelab/llm-gateway.nix: a trusted interface bypasses the firewall and reaches the gateway's listeners; trust only loopback, not ${toString (lib.remove "lo" fw.trustedInterfaces)}.";
    }
    {
      assertion = badProviders == [ ];
      message = "modules/homelab/llm-gateway.toml: providers ${
        toString (map (p: p.name or "<unnamed>") badProviders)
      } need name, base_url, a kind of gemini, cloudflare, self-hosted or openai, and api_key_file unless the kind is self-hosted.";
    }
    {
      assertion = badModels == [ ];
      message = "modules/homelab/llm-gateway.toml: models ${
        toString (map (m: "${m.provider or "?"}/${m.id or "?"}") badModels)
      } need provider (a declared one), id, tier, cost_class (free, prepaid-capped, trial-credit, paid or unknown), enabled and context_window; an enabled one must be free, or prepaid-capped on a provider with billing.";
    }
  ]
  ++ lib.optional cfg.assistant.enable {
    assertion = assistant.localCatalog catalog;
    message = "homelab.llmGateway.assistant.enable requires an enabled tier-3 model on a self-hosted provider (homelab.llmGateway.asus.enable): the gateway refuses a project whose models reach nothing.";
  }
  ++ piLane.assertions piLane.settings.projects
  ++ assistant.assertions assistant.settings.projects
  ++ lib.optionals cfg.assistant.enable (assistant.assertions catalog.projects)
  ++ lib.optionals cfg.piLane.enable (piLane.assertions catalog.projects)
  ++ (import ./llm-gateway-asus.nix { inherit lib; }).gateway {
    inherit base;
    fragment = asus;
    address = config.sam.fleet.hosts.asus-b460m.address;
    paddockPort = config.sam.fleet.listeners.paddock-asus.port;
    enabledByDefault = options.homelab.llmGateway.asus.enable.default;
    unit = config.systemd.services.llm-gateway;
  };
}
