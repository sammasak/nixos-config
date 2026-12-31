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
  owner = w: {
    u = toString (baseOf w + cfg.uid);
    g = toString (baseOf w + gid);
  };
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
    }
  ) cfg.instances;

  reservedMem = lib.foldl' (s: w: s + w.memory.reserved) 0 instances;

  egressAll = lib.mapAttrsToList (name: s: s // { inherit name; }) cfg.egress;
  egressOf = w: lib.filter (s: s.for w) egressAll;
  egressed = lib.filter (w: egressOf w != [ ]) instances;
  hostSites = lib.filter (s: lib.elem s.name cfg.hostEgress) egressAll;
  credentialRoots = [
    "/run/secrets/"
    "/run/agents-lane/"
  ];
  hostGuard = lib.optional (hostSites != [ ]) "dev-environments-firewall.service";
  sysctlGuard = lib.optional (egressed != [ ]) "systemd-sysctl.service";
  egressUsed = lib.filter (s: lib.any s.for instances || lib.elem s.name cfg.hostEgress) egressAll;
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
        http://:${toString s.port} {
          bind ${w.hostAddress}
          log ${s.name}-${w.name}
          @not-the-guest not remote_ip ${w.address}
          handle @not-the-guest {
            respond 403
          }
          ${s.site w}
        }
      '') (egressOf w)
    ) egressed
    + lib.concatMapStrings (s: ''
      http://127.0.0.1:${toString s.port} {
        bind 127.0.0.1
        log ${s.name}-host
        ${s.site { name = "host"; }}
      }
    '') hostSites
    + cfg.egressSites
  );

  binds =
    w:
    {
      "${home}" = {
        hostPath = "${cfg.stateDir}/${w.name}/home";
        isReadOnly = false;
      };
      "${home}/.cache/nix" = {
        hostPath = "${cfg.stateDir}/${w.name}/nix-cache";
        isReadOnly = false;
      };
      "${home}/.cache/nix/eval-cache-v6" = {
        hostPath = "${cfg.stateDir}/${w.name}/eval-cache";
        isReadOnly = false;
      };
      ${cfg.sharedLocks} = {
        hostPath = cfg.sharedLocks;
        isReadOnly = true;
      };
    }
    // lib.mapAttrs (_: b: b // { isReadOnly = true; }) w.bindMounts;

  guest = w: { ... }: {
    imports = [ ./heavy-lock-nix.nix ] ++ cfg.guestModules ++ map (s: s.guest.config) (egressOf w);
    _module.args.devEnvironment = {
      inherit (w)
        name
        hostName
        address
        hostAddress
        ;
    };
    users.users.${user} = {
      isNormalUser = true;
      shell = pkgs.fish;
      inherit (cfg) uid;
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
    security.sudo.wheelNeedsPassword = false;
    networking = {
      inherit (w) hostName;
      useHostResolvConf = false;
      inherit (cfg) nameservers;
    };
    programs.fish.enable = true;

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
      services = {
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
      variables = lib.mkMerge (
        map (s: s.guest.env) (egressOf w)
        ++ lib.optional (w.memory.max != null) { GC_MAXIMUM_HEAP_SIZE = toString (w.memory.max * 5 / 8); }
      );
      etc."dev-environment".text =
        let
          unit = config.systemd.services."container@${w.name}".serviceConfig;
        in
        ''
          memory_reserved=${toString unit.MemoryMin}
          ${lib.optionalString (unit ? MemoryMax) "memory_max=${toString unit.MemoryMax}\n"}pool_memory=${
            toString config.systemd.slices.${slice}.sliceConfig.MemoryMax
          }
          pool_swap=${toString config.systemd.slices.${slice}.sliceConfig.MemorySwapMax}
          cpu_weight=${toString unit.CPUWeight}
          nix_max_jobs=${toString config.nix.settings.max-jobs}
          nix_cores=${toString config.nix.settings.cores}
        '';
    };
  };

  egressModule = {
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
        description = "The port of the instance's site on its veth host address, 10.233.<i>.1:<port>, where the guest calls it.";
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

  instanceModule = { name, ... }: {
    options = {
      name = mkOption {
        type = nameType;
        default = name;
        readOnly = true;
        description = "At most 11 of [a-z0-9-], starting with a letter: the veth is ve-<name>.";
      };
      headlessAgents = mkOption {
        type = types.listOf (
          types.enum [
            "claude"
            "pi"
          ]
        );
        default = [ ];
        description = "Agents started in the instance: each gets its egress route.";
      };
      bindMounts = mkOption {
        type = types.attrsOf (
          types.submodule {
            options = {
              hostPath = mkOption { type = types.str; };
            };
          }
        );
        default = { };
        description = "Further host paths bound read-only and idmapped into the guest, keyed by the guest path.";
      };
      credentials = mkOption {
        type = types.attrsOf types.str;
        default = { };
        description = "Host files passed into the guest as system credentials (systemd-nspawn --load-credential ID:PATH), keyed by the credential ID; the file must exist when the container starts.";
      };
      memory.reserved = mkOption {
        type = size;
        default = "2G";
        description = "MemoryMin: never reclaimed for a neighbour, and what the pool must fit. Above it an instance uses whatever the pool has idle.";
      };
      memory.max = mkOption {
        type = types.nullOr size;
        default = null;
        description = "MemoryMax, with swap capped at a quarter of it: the instance's largest process is killed inside it at this size, before the pool's ceiling is reached and the kernel picks a victim in any instance. At most pool.memory less the other instances' memory.reserved. null: only the pool's ceiling.";
      };
    };
  };
in
{
  imports = [
    ./core/firewall.nix
    ./core/snapshot.nix
    ./core/metrics.nix
    ./core/cadvisor.nix
  ];

  options.services.devEnvironments = {
    instances = mkOption {
      type = types.attrsOf (types.submodule instanceModule);
      default = { };
      example = {
        fix-ci = { };
      };
      description = "Each runs, with a home that persists, while declared; once not, it is stopped and its home kept.";
    };
    user = mkOption {
      type = types.passwdEntry types.str;
      description = "The host user owning the environments; the guest gets the same user and uid.";
    };
    uid = mkOption {
      type = types.ints.positive;
      description = "That user's uid; defaults to the declared one.";
    };
    paths = mkOption {
      type = types.attrsOf (types.either types.str (types.attrsOf types.str));
      internal = true;
      readOnly = true;
      default = {
        inherit home;
        cgroup = "/sys/fs/cgroup/${slice}.slice";
        egress = {
          credentials = "/run/credentials/dev-env-egress.service";
          private = "/tmp";
        };
      };
      description = "Paths other modules read: `home`, the host user's home and the guest's; `egress.credentials` and `egress.private`, the proxy's credentials and private directory, which no guest sees; `cgroup`, the environments slice's cgroup.";
    };
    sharedLocks = mkOption {
      type = types.externalPath;
      example = "/run/work-locks";
      description = "A host directory bound read-only at the same path into every guest, so a lock file in it is one inode on the host and in its guests.";
    };
    alert = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "Program run with a message when an instance's container fails; null, no alerts.";
    };
    egress = mkOption {
      type = types.attrsOf (types.submodule egressModule);
      default = { };
      description = "Services the host's proxy signs for the instances.";
    };
    egressSites = mkOption {
      type = types.lines;
      default = "";
      description = "Caddy sites the proxy also serves beside the instances' listeners, with their credentials; it runs only while an instance or hostEgress has an egress service.";
    };
    hostEgress = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Names in egress the proxy also serves to the host itself on 127.0.0.1 at their port, so the token stays out of the host user's environment and files: sessions hold only the placeholder and the proxy, a DynamicUser, holds the credential (the host user can still reach root, so this is no boundary against it). The anthropic site passes only /v1/ paths and, on this host site alone, GET /api/oauth/usage (Claude Code's quota status line); anything else gets 403.";
    };
    guestModules = mkOption {
      type = types.listOf types.deferredModule;
      default = [ ];
      description = "NixOS modules of every guest; `devEnvironment` (name, hostName, address) is their argument.";
    };
    prefix = mkOption {
      type = types.strMatching "[a-z][a-z0-9-]*";
      default = hostName;
      defaultText = "networking.hostName";
      description = "Instance x is hostname `<prefix>-x` inside and `x.<prefix>` on the host.";
    };
    stateDir = mkOption {
      type = types.strMatching "/var/lib/[a-z0-9-]+";
      description = "The instances' homes and caches.";
    };
    nameservers = mkOption {
      type = types.listOf (types.strMatching "[0-9]{1,3}(\\.[0-9]{1,3}){3}");
      description = "IPv4 resolvers every guest uses instead of the stock copy of the host's resolv.conf, which can list only an IPv6 router-advertised server an IPv4-only guest cannot reach.";
    };
    pool.memory = mkOption {
      type = size;
      description = "MemoryMax of the environments' slice, the only ceiling: every instance's reserve fits in it, swap is capped at a quarter of it. The host must have both free: the swap is zram, held in RAM.";
    };
  };

  config = lib.mkMerge [
    {
      services.devEnvironments.uid = lib.mkIf ((hostUser.uid or null) != null) (
        lib.mkDefault hostUser.uid
      );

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
              "d ${dir}/nix-cache 0700 ${o.u} ${o.g} -"
            ]
          ) instances
        );
      };
    }

    (lib.mkIf ((cfg.instances != { } || hostSites != [ ]) && cfg.alert != null) (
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
        ]
        ++ map (w: {
          assertion =
            w.memory.reserved <= w.memory.max
            && w.memory.max + reservedMem - w.memory.reserved <= cfg.pool.memory;
          message = "${p}.instances.${w.name}.memory.max ${showSize w.memory.max} is below its memory.reserved ${showSize w.memory.reserved}, or with the other instances' memory.reserved (${
            showSize (reservedMem - w.memory.reserved)
          }) exceeds pool.memory ${showSize cfg.pool.memory}: at its cap it would take a neighbour's reserve, and the kernel would kill in any instance.";
        }) (lib.filter (w: w.memory.max != null) instances)
        ++ [
          {
            assertion = lib.allUnique (map (w: w.index) instances);
            message = "${p}.instances: two names hash to one address (10.233.<index>); rename one.";
          }
          {
            assertion = clashing == [ ];
            message = "${p}: the instances' 10.233.0.0/16 holds an address of this host (${lib.concatStringsSep ", " clashing}).";
          }
        ]
        ++ lib.concatMap (
          w:
          let
            i = "${p}.instances.${w.name}";
          in
          [
            {
              assertion = w.name != hostName;
              message = "${i}: the name is this host's own.";
            }
            {
              assertion = w.name != "host";
              message = "${i}: host names the proxy's own 127.0.0.1 sites (hostEgress), which a service's site tells from an instance's by that name.";
            }
            {
              assertion = !lib.elem w.name otherHosts && !lib.elem "${w.name}.${cfg.prefix}" otherHosts;
              message = "${i}: networking.hosts already maps the name to another address.";
            }
            {
              assertion = lib.length (lib.filter (d: d ? ${w.name}) options.containers.definitions) == 1;
              message = "${i}: containers.${w.name} is also declared elsewhere.";
            }
            {
              assertion = lib.stringLength w.hostName <= 63;
              message = "${i}: hostname ${w.hostName} is longer than 63.";
            }
            {
              assertion = gid != null;
              message = "${i} maps ${user}'s group ${group}, which declares no gid.";
            }
            {
              assertion =
                lib.elem user config.nix.settings.allowed-users || lib.elem "*" config.nix.settings.allowed-users;
              message = "${i} adds its guest user to nix.settings.allowed-users, which replaces the default \"*\": list every host user that runs nix there (${user} at least).";
            }
          ]
        ) instances;

      nix.settings.allowed-users = lib.concatMap (w: [
        "vu-${w.name}-${toString cfg.uid}"
        (toString (baseOf w + cfg.uid))
      ]) instances;

      containers = lib.listToAttrs (
        map (
          w:
          lib.nameValuePair w.name {
            ephemeral = true;
            autoStart = true;
            restartIfChanged = false;
            privateNetwork = true;
            inherit (w) hostAddress;
            localAddress = w.address;
            privateUsers = baseOf w;
            extraFlags = [
              "--private-users-ownership=auto"
            ]
            ++ lib.mapAttrsToList (id: path: "--load-credential=${id}:${path}") w.credentials;
            bindMounts = lib.mapAttrs (
              n: b:
              b
              // lib.optionalAttrs b.isReadOnly {
                mountPoint = "${n}:idmap";
              }
            ) (binds w);
            config = guest w;
          }
        ) instances
      );

      systemd.slices.${slice}.sliceConfig = {
        MemoryMax = cfg.pool.memory;
        MemoryLow = reservedMem;
        MemorySwapMax = cfg.pool.memory / 4;
      };

      systemd.services = lib.listToAttrs (
        lib.concatMap (w: [
          (lib.nameValuePair "container@${w.name}" {
            restartTriggers = lib.mkForce [ ];
            onFailure = alertOn;
            startLimitIntervalSec = 600;
            startLimitBurst = 3;
            serviceConfig = {
              Slice = lib.mkForce "${slice}.slice";
              MemoryLow = w.memory.reserved;
              MemoryMin = w.memory.reserved;
              CPUWeight = 200;
            }
            // lib.optionalAttrs (w.memory.max != null) {
              MemoryMax = w.memory.max;
              MemorySwapMax = w.memory.max / 4;
            };
          })
          (lib.nameValuePair "container-idle-restart-${w.name}" (
            let
              h = "${cfg.stateDir}/${w.name}/home";
            in
            {
              description = "Restart idle slot ${w.name}, a claude slot's home first emptied outside work/, ~/.cache/nix, transcripts and hook logs, on every start and switch, even when it runs the current system: no checkout, session or transient unit";
              wantedBy = [ "multi-user.target" ];
              before = [ "container@${w.name}.service" ];
              unitConfig.ConditionDirectoryNotEmpty = "!${cfg.stateDir}/${w.name}/home/work";
              serviceConfig = {
                Type = "oneshot";
                ExecCondition = lib.concatStringsSep " " [
                  "${pkgs.findutils}/bin/find"
                  "/sys/fs/cgroup/${slice}.slice/container@${w.name}.service/payload"
                  "( -name session-*.scope -o -name container-shell@*.service"
                  "-o ( ( -path */app.slice/* -o -path */background.slice/* ) ( -name *.service -o -name *.scope ) ) )"
                  "-exec ${pkgs.coreutils}/bin/false {} +"
                ];
                ExecStart = "${config.systemd.package}/bin/systemctl --no-block try-restart container@${w.name}.service";
              }
              // lib.optionalAttrs (lib.elem "claude" w.headlessAgents) {
                ExecStartPre = lib.concatStringsSep " " [
                  "${pkgs.findutils}/bin/find ${h} -mindepth 1"
                  "( -path ${h}/work -o -path ${h}/.cache/nix -o -path ${h}/.local/state/claude-hooks"
                  "-o -path ${h}/.claude/projects/*/*.jsonl -type f ) -prune"
                  "-o -type d ( -path ${h}/.cache -o -path ${h}/.local -o -path ${h}/.local/state -o -path ${h}/.claude"
                  "-o -path ${h}/.claude/projects -o -path ${h}/.claude/projects/* ! -path ${h}/.claude/projects/*/* )"
                  "-o -prune -exec ${pkgs.coreutils}/bin/rm -rf --one-file-system {} +"
                ];
              };
            }
          ))
        ]) instances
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
        ++ map (x: {
          assertion =
            x.path == null
            ||
              lib.any (r: lib.hasPrefix r x.path) credentialRoots && !lib.elem ".." (lib.splitString "/" x.path);
          message = "services.devEnvironments.egress: the proxy's credential ${x.n} is ${toString x.path}, not a file under ${lib.concatStringsSep " or " credentialRoots}: its credentials are sops secrets and the lane keys a root unit cuts from one, never a file of a home or of a user's runtime directory (ADR 0099).";
        }) egressSecrets
        ++ [
          {
            message = "services.devEnvironments.hostEgress: names a service that is not in services.devEnvironments.egress.";
            assertion = lib.all (n: lib.hasAttr n cfg.egress) cfg.hostEgress;
          }
          {
            message = "services.devEnvironments: dev-env-egress binds the guests' host addresses before their veths exist, so it wants and is ordered after systemd-sysctl.service, which applies net.ipv4.ip_nonlocal_bind on the switch that adds the first egressed instance (#2537).";
            assertion =
              egressed == [ ]
              || !lib.all (x: x.path != null) egressSecrets
              || (
                config.boot.kernel.sysctl."net.ipv4.ip_nonlocal_bind" or null == 1
                &&
                  lib.all (f: lib.elem "systemd-sysctl.service" (config.systemd.services.dev-env-egress.${f} or [ ]))
                    [
                      "wants"
                      "after"
                    ]
              );
          }
          {
            message = "services.devEnvironments.egress: two services share a port or a secret name.";
            assertion =
              lib.allUnique (map (s: s.port) egressAll)
              && lib.allUnique (lib.concatMap (s: lib.attrNames s.secrets) egressAll);
          }
        ];
    }

    (lib.mkIf ((egressed != [ ] || hostSites != [ ]) && lib.all (x: x.path != null) egressSecrets) {
      systemd.services = {
        dev-env-egress = {
          description = "Signs the environments' calls to the services of services.devEnvironments.egress";
          wantedBy = [ "multi-user.target" ];
          requires = hostGuard;
          wants = sysctlGuard;
          after = hostGuard ++ sysctlGuard;
          onFailure = alertOn;
          environment.HOME = cfg.paths.egress.private;
          serviceConfig = {
            ExecStart = "${pkgs.caddy}/bin/caddy run --adapter caddyfile --config ${caddyfile}";
            LoadCredential = map (x: "${x.n}:${x.path}") egressSecrets;
            InaccessiblePaths = [
              "/run/secrets.d"
              cfg.stateDir
            ];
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
            DynamicUser = true;
          };
        };
      }
      // lib.genAttrs (map (w: "container@${w.name}") egressed) (_: {
        wants = [ "dev-env-egress.service" ];
        after = [ "dev-env-egress.service" ];
      });
    })

    (lib.mkIf (egressed != [ ]) {
      boot.kernel.sysctl."net.ipv4.ip_nonlocal_bind" = 1;
      networking.firewall.interfaces."ve-+".allowedTCPPorts = lib.unique (
        lib.concatMap (w: map (s: s.port) (egressOf w)) egressed
      );
      services.devEnvironments.egressListeners = map (w: {
        veth = "ve-${w.name}";
        inherit (w) hostAddress;
        ports = map (s: s.port) (egressOf w);
      }) egressed;
    })

  ];
}
