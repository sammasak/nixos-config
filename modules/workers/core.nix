{
  config,
  lib,
  pkgs,
  options,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.devEnvironments;
  inherit (cfg) user;
  hostUser = config.users.users.${user} or { };
  home = hostUser.home or "/home/${user}";
  group = hostUser.group or "users";
  hostName = config.networking.hostName;
  creds = "/var/lib/host-credentials";
  clientKey = "${home}/.ssh/id_ed25519";
  slice = "environments";

  multipliers = {
    "" = 1;
    K = 1024;
    M = 1048576;
    G = 1073741824;
    T = 1099511627776;
  };
  parseSize =
    s:
    let
      m = builtins.match "([0-9]+)([KMGT]?)" s;
    in
    lib.toInt (lib.head m) * multipliers.${lib.elemAt m 1};
  size = types.coercedTo (types.strMatching "[1-9][0-9]*[KMGT]?") parseSize types.ints.positive;
  showSize = b: "${toString (b / 1048576)}M";
  nameType = types.strMatching "[a-z][a-z0-9-]{0,10}";
  uidBase = 1879048192;
  baseOf = w: uidBase + w.index * 65536;
  alertOn = lib.optional (cfg.alert != null) "dev-env-alert@%n.service";
  active = cfg.instances != { };
  mounted = [
    cfg.stateDir
    "/nix/var/nix/profiles/per-container"
    "/nix/var/nix/gcroots/per-container"
  ];
  gid = config.users.groups.${group}.gid;
  owner =
    w:
    if w.rootInGuest then
      {
        u = toString (baseOf w + cfg.uid);
        g = toString (baseOf w + gid);
      }
    else
      {
        u = user;
        g = group;
      };
  ownCache = w: w.rootInGuest || w.ownNixCache;
  escape =
    if cfg.shell == "fish" then
      s: "'" + lib.replaceStrings [ "\\" "'" ] [ "\\\\" "\\'" ] s + "'"
    else
      lib.escapeShellArg;

  indexOf =
    name: lib.mod (lib.fromHexString (lib.substring 0 4 (builtins.hashString "sha256" name))) 254 + 1;

  instances = lib.mapAttrsToList (
    _: i:
    i
    // rec {
      index = indexOf i.name;
      hostName = "${cfg.prefix}-${i.name}";
      hostAddress = "10.233.${toString index}.1";
      address = "10.233.${toString index}.2";
      agentDef = cfg.agents.${i.agent} or null;
    }
  ) cfg.instances;

  running = lib.filter (w: !w.paused) instances;
  reservedMem = lib.foldl' (s: w: s + w.memory.reserved) 0 running;

  egressDir = "/run/dev-env-egress";
  egressAll = lib.mapAttrsToList (name: s: s // { inherit name; }) cfg.egress;
  egressOf = w: lib.filter (s: s.for w) egressAll;
  boundOf =
    w: lib.filterAttrs (n: _: w.credentials == null || lib.elem n w.credentials) cfg.credentials;
  egressed = lib.filter (w: egressOf w != [ ]) running;
  egressUsed = lib.filter (s: lib.any s.for running) egressAll;
  egressSecrets = lib.concatMap (
    s:
    lib.mapAttrsToList (n: path: {
      inherit n path;
      inherit (s) missing;
    }) s.secrets
  ) egressUsed;
  caddyfile = pkgs.writeText "dev-env-egress.Caddyfile" (
    ''
      {
        admin off
        auto_https off
      }
    ''
    + lib.concatMapStrings (
      w:
      lib.concatMapStrings (s: ''
        http:// {
          bind unix/${egressDir}/${w.name}/${s.name}.sock
          log ${s.name}-${w.name}
          ${s.site w}
        }
      '') (egressOf w)
    ) egressed
    + cfg.egressSites
  );

  argv =
    w: resume:
    w.agentDef.command
    ++ lib.optionals resume w.agentDef.resumeArgs
    ++ lib.optionals (w.model != null) [
      "--model"
      w.model
    ];
  agentScript =
    w: resume:
    pkgs.writeText "${w.hostName}-${if resume then "continue" else "start"}.${cfg.shell}" ''
      ${lib.concatMapStringsSep " " escape (argv w resume)}
      exec ${cfg.shell} -il
    '';

  binds =
    w:
    {
      "${home}" = {
        hostPath = "${cfg.stateDir}/${w.name}/home";
        isReadOnly = false;
      };
      "${home}/.cache/nix" = {
        hostPath =
          if ownCache w then "${cfg.stateDir}/${w.name}/nix-cache" else "${cfg.stateDir}/.nix-cache";
        isReadOnly = false;
      };
      "${home}/.cache/nix/eval-cache-v6" = {
        hostPath = "${cfg.stateDir}/${w.name}/eval-cache";
        isReadOnly = false;
      };
    }
    // lib.optionalAttrs (cfg.sharedLocks != null) {
      ${cfg.sharedLocks} = {
        hostPath = cfg.sharedLocks;
        isReadOnly = true;
      };
    }
    // lib.mapAttrs' (
      n: src:
      lib.nameValuePair "${creds}/${n}" {
        hostPath = src;
        isReadOnly = true;
      }
    ) (boundOf w)
    // lib.optionalAttrs (egressOf w != [ ]) {
      "/run/egress" = {
        hostPath = "${egressDir}/${w.name}";
        isReadOnly = true;
      };
    }
    // w.bindMounts;

  guest = w: { ... }: {
    imports = cfg.guestModules ++ map (s: s.guest.config) (egressOf w);
    _module.args.devEnvironment = {
      inherit (w) name hostName address;
      credentials = lib.attrNames (boundOf w);
    };
    users.users.${user} = {
      isNormalUser = true;
      inherit (cfg) uid;
    }
    // lib.optionalAttrs w.rootInGuest {
      extraGroups = [ "wheel" ];
      autoSubUidGidRange = false;
      subUidRanges = [
        {
          startUid = 10000;
          count = 55536;
        }
      ];
      subGidRanges = [
        {
          startGid = 10000;
          count = 55536;
        }
      ];
    };
    security.sudo.wheelNeedsPassword = lib.mkIf w.rootInGuest false;
    networking = {
      inherit (w) hostName;
      useHostResolvConf = lib.mkIf (cfg.nameservers != [ ]) false;
      inherit (cfg) nameservers;
    };
    programs.fish.enable = lib.mkIf (cfg.shell == "fish") true;

    nix = {
      channel.enable = false;
      nixPath = [ "nixpkgs=${pkgs.path}" ];
      registry.nixpkgs.to = {
        type = "path";
        inherit (pkgs) path;
      };
      settings = {
        flake-registry = "";
        inherit (config.nix.settings) cores max-jobs;
        substituters = lib.mkForce config.nix.settings.substituters;
        trusted-public-keys = lib.mkForce config.nix.settings.trusted-public-keys;
      }
      // lib.intersectAttrs {
        connect-timeout = null;
        fallback = null;
      } config.nix.settings;
    };
    documentation.enable = false;
    systemd = {
      oomd.enable = false;
      sockets = lib.listToAttrs (
        map (
          s:
          lib.nameValuePair "${s.name}-egress" {
            wantedBy = [ "sockets.target" ];
            listenStreams = [ "127.0.0.1:${toString s.port}" ];
          }
        ) (egressOf w)
      );
      services =
        lib.listToAttrs (
          map (
            s:
            lib.nameValuePair "${s.name}-egress" {
              serviceConfig = {
                User = user;
                ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd ${s.socket}";
              };
            }
          ) (egressOf w)
        )
        // {
          nix-daemon.serviceConfig.OOMScoreAdjust = 500;
          "user@" = {
            serviceConfig = {
              Restart = "on-failure";
              RestartSec = 5;
            };
            startLimitIntervalSec = 600;
            startLimitBurst = 3;
          };
        };
    };
    services.udisks2.enable = false;
    xdg.sounds.enable = false;

    environment = {
      variables = lib.mkMerge (map (s: s.guest.env) (egressOf w));
      sessionVariables.PLATFORM_RECORD_SHIPPER = "host";
      etc."dev-environment".text =
        let
          unit = config.systemd.services."container@${w.name}".serviceConfig;
        in
        ''
          memory_reserved=${toString unit.MemoryMin}
          pool_memory=${toString config.systemd.slices.${slice}.sliceConfig.MemoryMax}
          pool_swap=${toString config.systemd.slices.${slice}.sliceConfig.MemorySwapMax}
          cpu_weight=${toString unit.CPUWeight}
          nix_max_jobs=${toString config.nix.settings.max-jobs}
          nix_cores=${toString config.nix.settings.cores}
        '';
    };
  };

  egressModule = { name, ... }: {
    options = {
      for = mkOption {
        type = types.functionTo types.bool;
        description = "Which instances (the argument) get it.";
      };
      site = mkOption {
        type = types.functionTo types.lines;
        description = "The instance's Caddy site, after its bind and log.";
      };
      port = mkOption {
        type = types.port;
        description = "The guest's loopback port forwarded to the socket.";
      };
      socket = mkOption {
        type = types.str;
        default = "/run/egress/${name}.sock";
        readOnly = true;
        description = "The socket in the guest.";
      };
      secrets = mkOption {
        type = types.attrsOf (types.nullOr types.externalPath);
        default = { };
        description = "Host files loaded as the proxy's credentials, under paths.egress.credentials.";
      };
      missing = mkOption {
        type = types.str;
        description = "The assertion message when one of secrets is null.";
      };
      prepare = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "ExecStartPre commands; paths.egress.private is theirs and Caddy's.";
      };
      guest.env = mkOption {
        type = types.attrsOf types.str;
        default = { };
        description = "Environment of a guest that gets the service.";
      };
      guest.config = mkOption {
        type = types.deferredModule;
        default = { };
        description = "A NixOS module of a guest that gets the service.";
      };
    };
  };

  agentModule = {
    options = {
      command = mkOption {
        type = types.nonEmptyListOf types.nonEmptyStr;
        description = "argv started in the guest's login shell; it ends in that shell.";
      };
      resumeArgs = mkOption {
        type = types.listOf types.nonEmptyStr;
        default = [ ];
        description = "Appended when resumeWhen matches.";
      };
      resumeWhen = mkOption {
        type = types.nullOr (types.strMatching "[A-Za-z0-9._*-][A-Za-z0-9._/*-]*");
        default = null;
        description = "A glob under the guest home; a match at start means there is a session to resume.";
      };
      readyText = mkOption {
        type = types.nullOr types.nonEmptyStr;
        default = null;
        description = "Text the agent draws once it takes input, for a session surface to wait on.";
      };
    };
  };

  instanceModule = { name, ... }: {
    options = {
      name = mkOption {
        type = nameType;
        default = name;
        readOnly = true;
        description = "At most 11 of [a-z0-9-], starting with a letter: the veth is ve-<name>.";
      };
      agent = mkOption {
        type = types.enum ([ "none" ] ++ lib.attrNames cfg.agents);
        default = "claude";
        description = "One of `agents`, or `none` for a shell.";
      };
      headlessAgents = mkOption {
        type = types.listOf (
          types.enum [
            "claude"
            "codex"
            "pi"
          ]
        );
        default = [ ];
        description = "Agents something other than the session surface starts in the instance, beside `agent`: each gets the egress route an instance with that `agent` does, and no session.";
      };
      model = mkOption {
        type = types.nullOr (types.strMatching "[][A-Za-z0-9._:-]+");
        default = null;
        description = "The agent's model.";
      };
      prompt = mkOption {
        type = types.nullOr types.nonEmptyStr;
        default = null;
        description = "Sent by the session surface once the agent is ready, on a start with no session to resume.";
      };
      credentials = mkOption {
        type = types.nullOr (types.listOf types.str);
        default = null;
        example = [ "gh-hosts.yml" ];
        description = "Which of `credentials` this instance gets; null is all of them.";
      };
      autoStart = mkOption {
        type = types.bool;
        default = true;
        description = "Its container starts at boot; false, only when something starts container@<name>.";
      };
      bindMounts = mkOption {
        type = types.attrsOf (
          types.submodule {
            options = {
              hostPath = mkOption { type = types.str; };
              isReadOnly = mkOption {
                type = types.bool;
                default = true;
              };
            };
          }
        );
        default = { };
        description = "Further host paths bound into the guest, keyed by the guest path; a read-only one is idmapped under rootInGuest.";
      };
      paused = mkOption {
        type = types.bool;
        default = false;
        description = "Stopped, its container undeclared: its home, profiles and roots stay, its reserve is not counted, and flipping it back resumes the agent's session.";
      };
      memory.reserved = mkOption {
        type = size;
        default = "2G";
        description = "MemoryMin: never reclaimed for a neighbour, and what the pool must fit. Above it an instance uses whatever the pool has idle.";
      };
      cpu.reserved = mkOption {
        type = types.ints.positive;
        default = 2;
        description = "Cores: CPUWeight 100 per core, a share under contention, all idle cores otherwise.";
      };
      ownNixCache = mkOption {
        type = types.bool;
        default = false;
        description = "Its own Nix fetcher and tarball cache instead of the host's shared one; always under rootInGuest.";
      };
      rootInGuest = mkOption {
        type = types.bool;
        default = false;
        description = "Its own 65536 uids (guest root is an unprivileged host uid), its own cache, and passwordless sudo. Only on a fresh instance: an existing one toggled refuses to start.";
      };
    };
  };
in
{
  imports = [
    ./core/firewall.nix
    ./core/jump-hosts.nix
  ];

  options.services.devEnvironments = {
    instances = mkOption {
      type = types.attrsOf (types.submodule instanceModule);
      default = { };
      example = {
        fix-ci = {
          model = "sonnet";
          prompt = "Fix the failing test and push a branch.";
        };
      };
      description = "Each runs, with a home that persists, while declared; once not, it is stopped and its home kept.";
    };
    agents = mkOption {
      type = types.attrsOf (types.submodule agentModule);
      default = { };
      description = "Agents an instance can run; claude and codex are predefined.";
    };
    user = mkOption {
      type = types.passwdEntry types.str;
      description = "The host user owning the environments; the guest gets the same user and uid.";
    };
    uid = mkOption {
      type = types.ints.positive;
      description = "That user's uid; defaults to the declared one.";
    };
    shell = mkOption {
      type = types.enum [
        "bash"
        "fish"
      ];
      default = "bash";
      description = "The guest login shell the agent starts in.";
    };
    running = mkOption {
      type = types.listOf nameType;
      internal = true;
      readOnly = true;
      default = map (w: w.name) running;
      description = "The names of the instances that are not paused.";
    };
    paths = mkOption {
      type = types.attrsOf (types.either types.str (types.attrsOf types.str));
      internal = true;
      readOnly = true;
      default = {
        inherit home creds clientKey;
        cgroup = "/sys/fs/cgroup/${slice}.slice";
        egress = {
          credentials = "/run/credentials/dev-env-egress.service";
          private = "/tmp";
        };
      };
      description = "Paths other modules read: `home`, the host user's home and the guest's; `creds`, where host credentials are bound in a guest; `clientKey`, the host user's ssh key; `egress.credentials` and `egress.private`, the proxy's credentials and private directory, which no guest sees; `cgroup`, the environments slice's cgroup.";
    };
    sharedLocks = mkOption {
      type = types.nullOr types.externalPath;
      default = null;
      example = "/run/work-locks";
      description = "A host directory bound read-only at the same path into every guest, so a lock file in it is one inode on the host and in its guests; null, none.";
    };
    alert = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "Program run with a message when an instance's container fails; null, no alerts.";
    };
    credentials = mkOption {
      type = types.attrsOf types.externalPath;
      default = { };
      example = {
        gh-hosts.yml = "/home/alice/.config/gh/hosts.yml";
      };
      description = "Host paths bound read-only at ${creds}/<name> in every guest.";
    };
    egress = mkOption {
      type = types.attrsOf (types.submodule egressModule);
      default = { };
      description = "Services the host's proxy signs for the instances.";
    };
    egressInaccessible = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Host paths the proxy may not read, besides stateDir.";
    };
    egressSites = mkOption {
      type = types.lines;
      default = "";
      description = "Caddy sites the proxy also serves beside the instances' sockets, with their credentials; it runs only while an instance has an egress service.";
    };
    guestModules = mkOption {
      type = types.listOf types.deferredModule;
      default = [ ];
      description = "NixOS modules of every guest; `devEnvironment` (name, hostName, address, credentials: the names bound) is their argument.";
    };
    prefix = mkOption {
      type = types.strMatching "[a-z][a-z0-9-]*";
      default = hostName;
      defaultText = "networking.hostName";
      description = "Instance x is hostname `<prefix>-x` inside and `x.<prefix>` on the host.";
    };
    unitPrefix = mkOption {
      type = types.strMatching "[a-z][a-z0-9-]*";
      default = "dev-env";
      description = "Units are <unitPrefix>-<name>.";
    };
    stateDir = mkOption {
      type = types.strMatching "/var/lib/[a-z0-9-]+";
      default = "/var/lib/dev-environments";
      description = "The instances' homes and caches.";
    };
    nameservers = mkOption {
      type = types.listOf (types.strMatching "[0-9]{1,3}(\\.[0-9]{1,3}){3}");
      default = [ ];
      description = "IPv4 resolvers every guest uses instead of the stock copy of the host's resolv.conf, which can list only an IPv6 router-advertised server an IPv4-only guest cannot reach; empty keeps the copy.";
    };
    pool.memory = mkOption {
      type = size;
      description = "MemoryMax of the environments' slice, the only ceiling: every instance's reserve fits in it, swap is capped at a quarter of it. The host must have both free: the swap is zram, held in RAM.";
    };
  };

  config = lib.mkMerge [
    {
      services.devEnvironments = {
        uid = lib.mkIf ((hostUser.uid or null) != null) (lib.mkDefault hostUser.uid);
        agents = {
          claude = {
            command = lib.mkDefault [
              "claude"
              "--dangerously-skip-permissions"
            ];
            resumeArgs = lib.mkDefault [ "--continue" ];
            resumeWhen = lib.mkDefault ".claude/projects/${lib.replaceStrings [ "/" ] [ "-" ] home}/*.jsonl";
            readyText = lib.mkDefault "bypass permissions on";
          };
          codex.command = lib.mkDefault [
            "codex"
            "--dangerously-bypass-approvals-and-sandbox"
            "--dangerously-bypass-hook-trust"
          ];
        };
      };

      fileSystems = lib.mkIf active (
        lib.genAttrs mounted (p: {
          device = p;
          fsType = "none";
          options = [
            "bind"
            "nosuid"
            "nodev"
            "x-mount.mkdir"
          ]
          ++ lib.optional (p != cfg.stateDir) "noexec";
        })
      );

      systemd = {
        tmpfiles.rules = lib.mkIf active (
          map (p: if p == cfg.stateDir then "d ${p} 0711 root root -" else "d ${p} - - - -") mounted
          ++ [ "d ${cfg.stateDir}/.nix-cache 0700 ${user} ${group} -" ]
          ++ lib.concatMap (
            w:
            let
              o = owner w;
              dir = "${cfg.stateDir}/${w.name}";
            in
            [
              "d ${dir} 0700 root root -"
              "d ${dir}/home 0700 ${o.u} ${o.g} -"
              "d ${dir}/home/.cache - ${o.u} ${o.g} -"
              "d ${dir}/eval-cache 0700 ${o.u} ${o.g} -"
            ]
            ++ lib.optional (ownCache w) "d ${dir}/nix-cache 0700 ${o.u} ${o.g} -"
          ) instances
        );
      };
    }

    (lib.mkIf (cfg.instances != { } && cfg.alert != null) (
      let
        sandboxed = {
          DynamicUser = true;
          ProtectSystem = "strict";
          PrivateTmp = true;
        };
      in
      {
        systemd = {
          services."dev-env-alert@" = {
            serviceConfig = sandboxed // {
              Type = "oneshot";
            };
            scriptArgs = "%i";
            enableStrictShellChecks = true;
            script = ''${cfg.alert} "$1 failed on ${hostName}"'';
          };
        };
      }
    ))

    (lib.mkIf (cfg.instances != { }) {
      assertions =
        let
          ours = map (w: w.address) instances;
          otherHosts = lib.concatLists (
            lib.attrValues (lib.filterAttrs (a: _: !lib.elem a ours) config.networking.hosts)
          );
          clashing = lib.filter (lib.hasPrefix "10.233.") (
            lib.concatMap (i: map (a: a.address) i.ipv4.addresses) (lib.attrValues config.networking.interfaces)
          );
          p = "services.devEnvironments";
        in
        [
          {
            assertion = hostUser.isNormalUser or false;
            message = "${p}.user: ${user} is not a normal user of this host (users.users.${user}).";
          }
          {
            assertion = (hostUser.uid or null) == null || hostUser.uid == cfg.uid;
            message = "${p}.uid ${toString cfg.uid} is not users.users.${user}.uid.";
          }
          {
            assertion = reservedMem <= cfg.pool.memory;
            message = "${p}.instances: their memory.reserved adds up to ${showSize reservedMem}, more than pool.memory ${showSize cfg.pool.memory}.";
          }
          {
            assertion = lib.allUnique (map (w: w.index) instances);
            message = "${p}.instances: two names hash to one address (10.233.<index>); rename one.";
          }
          {
            assertion = clashing == [ ];
            message = "${p}: the instances' 10.233.0.0/16 holds an address of this host (${lib.concatStringsSep ", " clashing}).";
          }
        ]
        ++ lib.mapAttrsToList (n: _: {
          assertion = builtins.match "[A-Za-z0-9_][A-Za-z0-9_.-]*" n != null;
          message = "${p}.credentials.${n}: a file name of [A-Za-z0-9_.-].";
        }) cfg.credentials
        ++ lib.concatMap (
          w:
          let
            i = "${p}.instances.${w.name}";
          in
          [
            {
              assertion = w.agent != "none" || w.model == null;
              message = "${i}.model is set but agent is \"none\".";
            }
            {
              assertion = w.agent != "none" || w.prompt == null;
              message = "${i}.prompt is set but agent is \"none\".";
            }
            {
              assertion = w.credentials == null || lib.all (n: cfg.credentials ? ${n}) w.credentials;
              message = "${i}.credentials names one that ${p}.credentials does not declare.";
            }
            {
              assertion = w.name != hostName;
              message = "${i}: the name is this host's own.";
            }
            {
              assertion = !lib.elem w.name otherHosts && !lib.elem "${w.name}.${cfg.prefix}" otherHosts;
              message = "${i}: networking.hosts already maps the name to another address.";
            }
            {
              assertion =
                lib.length (lib.filter (d: d ? ${w.name}) options.containers.definitions)
                == (if w.paused then 0 else 1);
              message = "${i}: containers.${w.name} is also declared elsewhere.";
            }
            {
              assertion = lib.stringLength w.hostName <= 63;
              message = "${i}: hostname ${w.hostName} is longer than 63.";
            }
            {
              assertion = !w.rootInGuest || gid != null;
              message = "${i}.rootInGuest maps ${user}'s group ${group}, which declares no gid.";
            }
            {
              assertion =
                !w.rootInGuest
                || lib.elem user config.nix.settings.allowed-users
                || lib.elem "*" config.nix.settings.allowed-users;
              message = "${i}.rootInGuest adds its guest user to nix.settings.allowed-users, which replaces the default \"*\": list every host user that runs nix there (${user} at least).";
            }
          ]
        ) instances;

      nix.settings.allowed-users = lib.mkIf (lib.any (w: w.rootInGuest) running) (
        lib.concatMap (w: [
          "vu-${w.name}-${toString cfg.uid}"
          (toString (baseOf w + cfg.uid))
        ]) (lib.filter (w: w.rootInGuest) running)
      );

      containers = lib.listToAttrs (
        map (
          w:
          lib.nameValuePair w.name {
            ephemeral = true;
            inherit (w) autoStart;
            privateNetwork = true;
            inherit (w) hostAddress;
            localAddress = w.address;
            privateUsers = if w.rootInGuest then baseOf w else "no";
            extraFlags = lib.optional w.rootInGuest "--private-users-ownership=auto";
            bindMounts = lib.mapAttrs (
              n: b:
              b
              // lib.optionalAttrs (w.rootInGuest && b.isReadOnly) {
                mountPoint = "${n}:idmap";
              }
            ) (binds w);
            config = guest w;
          }
        ) running
      );

      systemd.slices.${slice}.sliceConfig = {
        MemoryMax = cfg.pool.memory;
        MemoryLow = reservedMem;
        MemorySwapMax = cfg.pool.memory / 4;
      };

      systemd.services = lib.listToAttrs (
        lib.concatMap (w: [
          (lib.nameValuePair "container@${w.name}" {
            reloadIfChanged = true;
            onFailure = alertOn;
            partOf = [ "${cfg.unitPrefix}-${w.name}.service" ];
            startLimitIntervalSec = 600;
            startLimitBurst = 3;
            serviceConfig = {
              Slice = lib.mkForce "${slice}.slice";
              MemoryLow = w.memory.reserved;
              MemoryMin = w.memory.reserved;
              CPUWeight = lib.min 10000 (100 * w.cpu.reserved);
              ExecStartPre = lib.mkBefore (
                lib.optional (cfg.nameservers == [ ])
                  "-${pkgs.writeShellScript "worker-wait-resolv-conf" ''
                    for _ in {1..30}; do ${pkgs.gnugrep}/bin/grep -q ^nameserver /etc/resolv.conf && exit; ${pkgs.coreutils}/bin/sleep 1; done
                  ''}"
              );
            };
          })
          (lib.nameValuePair "${cfg.unitPrefix}-${w.name}" {
            description = "Declaration of developer environment ${w.name}";
            wantedBy = [ "machines.target" ];
            wants = [ "container@${w.name}.service" ];
            path = lib.mkForce [ ];
            environment = lib.mapAttrs (_: _: null) config.systemd.globalEnvironment;
            unitConfig.X-Declaration = builtins.toJSON {
              inherit (w) agent model address;
              binds = binds w;
            };
            stopIfChanged = false;
            serviceConfig = {
              Type = "oneshot";
              RemainAfterExit = true;
              ExecStart = "/bin/sh -c true";
            };
          })
        ]) running
      );

      system.build.devEnvironments = lib.listToAttrs (
        map (w: lib.nameValuePair w.name { start = agentScript w false; }) (
          lib.filter (w: w.agentDef != null) instances
        )
      );

      networking = {
        nat = {
          enable = true;
          internalIPs = [ "10.233.0.0/16" ];
        };
        localCommands = "${pkgs.iproute2}/bin/ip route replace unreachable 10.233.0.0/16";
        hosts = lib.listToAttrs (
          map (
            w:
            lib.nameValuePair w.address [
              w.name
              "${w.name}.${cfg.prefix}"
            ]
          ) instances
        );
      };
    })

    {
      assertions =
        map (x: {
          assertion = x.path != null;
          message = x.missing;
        }) egressSecrets
        ++ [
          {
            message = "services.devEnvironments.egress: two services share a port or a secret name.";
            assertion =
              lib.allUnique (map (s: s.port) egressAll)
              && lib.allUnique (lib.concatMap (s: lib.attrNames s.secrets) egressAll);
          }
        ];
    }

    (lib.mkIf (egressed != [ ] && lib.all (x: x.path != null) egressSecrets) {
      systemd.services = {
        dev-env-egress = {
          description = "Signs the environments' calls to the services of services.devEnvironments.egress";
          wantedBy = [ "multi-user.target" ];
          onFailure = alertOn;
          environment.HOME = cfg.paths.egress.private;
          serviceConfig = {
            ExecStart = "${pkgs.caddy}/bin/caddy run --adapter caddyfile --config ${caddyfile}";
            LoadCredential = map (x: "${x.n}:${x.path}") egressSecrets;
            ExecStartPre = lib.concatMap (s: s.prepare) egressUsed;
            User = user;
            RuntimeDirectory = [
              (baseNameOf egressDir)
            ]
            ++ map (w: "${baseNameOf egressDir}/${w.name}") egressed;
            RuntimeDirectoryPreserve = true;
            InaccessiblePaths = cfg.egressInaccessible ++ [ cfg.stateDir ];
            Restart = "on-failure";
            PrivateTmp = true;
            PrivateDevices = true;
            ProtectHome = true;
            ProtectSystem = "strict";
            ProtectProc = "invisible";
            ProtectKernelTunables = true;
            ProtectControlGroups = true;
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
            RestrictAddressFamilies = [
              "AF_UNIX"
              "AF_INET"
              "AF_INET6"
            ];
            RestrictNamespaces = true;
            SystemCallFilter = [ "@system-service" ];
          };
        };
      }
      // lib.genAttrs (map (w: "container@${w.name}") egressed) (_: {
        wants = [ "dev-env-egress.service" ];
        after = [ "dev-env-egress.service" ];
      });
    })

  ];
}
