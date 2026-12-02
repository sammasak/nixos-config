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
  expendable = cfg.pool.expendable != null;
  poolUnit =
    name:
    lib.elem name (map (n: "container@${n}") (lib.attrNames cfg.instances))
    ||
      builtins.match "(dev-env-|dev-environments-|exec-pool-|${cfg.unitPrefix}-|shunt-metrics-guest-|nav-metrics-guest@).*" name
      != null;
  recordsMetrics = "/run/dev-env-records-metrics";
  sessionRoots = "/nix/var/nix/gcroots/dev-env-sessions";
  sessionMetrics = "/run/dev-env-sessions-metrics";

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
  octet = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
  cidr = types.strMatching "${octet}\\.${octet}\\.${octet}\\.${octet}/([0-9]|[12][0-9]|3[0-2])";
  nameType = types.strMatching "[a-z][a-z0-9-]{0,10}";
  keyAlias = "environments.${cfg.prefix}";
  uidBase = 1879048192;
  baseOf = w: uidBase + w.index * 65536;
  idBase = w: toString (if w.rootInGuest then baseOf w else 0);
  keygen =
    dir:
    ''[[ -e ${dir}/ssh_host_ed25519_key ]] || ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" -C "" -f "${dir}/ssh_host_ed25519_key"'';
  attachOpts = "-tt -o ConnectTimeout=10 -o ServerAliveInterval=30";
  alertOn = lib.optional (cfg.alert != null) "dev-env-alert@%n.service";
  active = cfg.instances != { } || cfg.retired != [ ];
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
  idCheck = pkgs.writeShellScript "dev-env-id-check" ''
    have=$(cat "$1/.id-base" 2>/dev/null || true)
    [[ ''${have:-0} == "$2" ]] && exit 0
    echo "''${1##*/}: rootInGuest was toggled on an existing environment; retire it (or declare it under a new name) so it starts from a fresh home" >&2
    exit 1
  '';
  freshOnToggle = pkgs.writeShellScript "dev-env-fresh-on-toggle" ''
    ${idCheck} "$1" "$2" 2>/dev/null && exit 0
    echo "''${1##*/}: its home was made in the other id block; a slot starts from a fresh one" >&2
    exec ${resetSteps} "''${1##*/}"
  '';
  trashOne = ''
    # a rename on the state dir's filesystem, never a copy, and never through a link
    if [[ ! -L $d/$n && -d $d/$n ]]; then
      ${lib.optionalString (cfg.records != null) ''
        # its last records first, bounded: Loki down never holds a retire, a reset or an activation
        ${pkgs.coreutils}/bin/timeout 30 ${config.systemd.package}/bin/systemctl start "dev-env-records@$n.service" || true
      ''}
      t=$d/.trash/$n-$(date +%Y%m%d-%H%M%S)
      mv -T --no-copy "$d/$n" "$t"
      # kept: eval-cache rows are keyed by the flake's fingerprint and fetcher entries by content hash
      if [[ ''${keep:-} == caches ]]; then
        for c in nix-cache eval-cache; do
          [[ -L $t/$c || ! -d $t/$c ]] || { install -d -m 0700 "$d/$n"; mv -T --no-copy "$t/$c" "$d/$n/$c"; }
        done
      fi
    fi
    rm -rf --one-file-system "/nix/var/nix/profiles/per-container/$n" "/nix/var/nix/gcroots/per-container/$n"
  '';
  trashSweep = pkgs.writeShellApplication {
    name = "dev-env-trash-sweep";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.findutils
      pkgs.gawk
    ];
    text = ''
      t=$1/.trash
      recorder=''${2:-}
      [[ -e $t || -L $t ]] || exit 0
      if [[ -L $t || ! -d $t || $(stat -c %d "$1") != "$(stat -c %d "$t")" ]]; then
        echo "dev-env-trash-sweep: $t is a link, not a directory or on another filesystem than $1; not swept" >&2
        [[ -z $recorder ]] || "$recorder" trash-sweep seen=0 deleted=0 bytes=0 result=refused
        exit 1
      fi
      # a find that fails (an unreadable entry) marks the run failed: under set -e it would end it before the record
      deleted=0 bytes=0 result=ok
      seen=$(find -P "$t" -xdev -mindepth 1 -maxdepth 1 -printf . | wc -c) || result=failed
      # read whole, so find's own exit status is seen: a process substitution's is otherwise lost
      mapfile -d "" -t old < <(find -P "$t" -xdev -mindepth 1 -maxdepth 1 -cmin +10080 -print0)
      wait "$!" || result=failed
      for e in "''${old[@]}"; do
        size=$(find -P "$e" -xdev ! -type d -printf '%s\n' | awk '{ s += $1 } END { print s + 0 }') || result=failed
        if rm -rf --one-file-system -- "$e"; then
          deleted=$((deleted + 1)) bytes=$((bytes + size))
        else
          result=failed
        fi
      done
      [[ -z $recorder ]] || "$recorder" trash-sweep seen="$seen" deleted="$deleted" bytes="$bytes" result="$result"
      [[ $result == ok ]]
    '';
  };
  recordsUnit = names: timeout: {
    Type = "oneshot";
    ExecStart = lib.escapeShellArgs (
      [
        (lib.getExe pkgs.python3)
        "-I"
        "${cfg.records.program}"
        "--state-dir"
        cfg.stateDir
        "--prefix"
        cfg.prefix
        "--url"
        "${cfg.records.url}/loki/api/v1/push"
        "--kinds"
        (lib.concatStringsSep "," cfg.records.kinds)
        "--fleet"
        (lib.concatStringsSep "," cfg.records.fleet)
      ]
      ++ names
    );
    TimeoutStartSec = timeout;
    DynamicUser = true;
    User = "dev-env-records";
    StateDirectory = "dev-env-records";
    StateDirectoryMode = "0700";
    AmbientCapabilities = [ "CAP_DAC_READ_SEARCH" ];
    CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    RestrictAddressFamilies = [
      "AF_INET"
      "AF_INET6"
      "AF_UNIX"
    ];
    IPAddressDeny = "any";
    IPAddressAllow = cfg.records.address;
    MemoryMax = "128M";
  };
  usageUnit =
    names:
    let
      u = recordsUnit names "25s";
    in
    u
    // {
      ExecStart =
        u.ExecStart
        + " "
        + lib.escapeShellArgs [
          "--usage"
          "--cgroup"
          "/sys/fs/cgroup/${slice}.slice"
          "--containers"
          "/etc/nixos-containers"
          "--metrics"
          "${recordsMetrics}/guest-usage.prom"
        ];
      SupplementaryGroups = [ "dev-env-records-metrics" ];
      ReadWritePaths = [ recordsMetrics ];
    };
  keptCache = o: c: ''
    [[ -z $(${pkgs.findutils}/bin/find "$d/${c}" -maxdepth 0 ! -user ${o.u} 2>/dev/null) ]] || mv -T --no-copy "$d/${c}" "$d/.trash/${
      lib.replaceStrings [ "/" ] [ "-" ] c
    }-$(date +%Y%m%d-%H%M%S)"
  '';
  prepareDirs = ''
    install -d -m 0711 "$d"
    exec {prepareLock}>"$d/.prepare.lock"
    if ${pkgs.util-linux}/bin/flock -w 120 "$prepareLock"; then
      rm -f "$d"/.known_hosts.*
    else
      echo "dev-env: another prepare held its lock for 120 s; going on" >&2
    fi
    install -d -m 0700 -o ${user} -g ${group} "$d/.nix-cache"
    ${keygen "$d"}
    kh=$(mktemp "$d/.known_hosts.XXXXXX") || echo "dev-env: cannot write a new $d/known_hosts; the old one stays" >&2
    echo "${keyAlias} $(cut -d' ' -f1,2 "$d/ssh_host_ed25519_key.pub")" > "$kh"
    ${lib.concatMapStrings (
      w:
      let
        o = owner w;
      in
      ''
        install -d -m 0700 "$d/${w.name}"
        if [[ ! -d $d/${w.name}/home ]]; then
          echo ${idBase w} > "$d/${w.name}/.id-base.new" && chmod 0644 "$d/${w.name}/.id-base.new" && mv -f "$d/${w.name}/.id-base.new" "$d/${w.name}/.id-base"
          install -d -m 0700 -o ${o.u} -g ${o.g} "$d/${w.name}/home"
        fi
        # mkdir and chown -h: the guest owns ~/.cache, and install -d follows a symlink there and chmods and chowns its target
        mkdir -m 0755 "$d/${w.name}/home/.cache" 2>/dev/null && chown -h ${o.u}:${o.g} "$d/${w.name}/home/.cache" || true
        ${keptCache o "${w.name}/eval-cache"}
        [[ -d $d/${w.name}/eval-cache ]] || install -d -m 0700 -o ${o.u} -g ${o.g} "$d/${w.name}/eval-cache"
      ''
      + lib.optionalString w.sessionDock ''
        install -d -m 0711 "$d/.sessions"
        install -d -m 0755 "$d/.sessions/dock" "$d/.sessions/dock/${w.name}"
      ''
      + lib.optionalString (ownCache w) ''
        ${keptCache o "${w.name}/nix-cache"}
        [[ -d $d/${w.name}/nix-cache ]] || install -d -m 0700 -o ${o.u} -g ${o.g} "$d/${w.name}/nix-cache"
      ''
      + lib.optionalString w.rootInGuest ''
        ${keygen "$d/${w.name}"}
        chown ${toString (baseOf w)}:${toString (baseOf w)} "$d/${w.name}/ssh_host_ed25519_key"
        echo "${aliasOf w} $(cut -d' ' -f1,2 "$d/${w.name}/ssh_host_ed25519_key.pub")" >> "$kh"
      ''
    ) instances}
    chmod 0644 "$kh" && mv -f "$kh" "$d/known_hosts"
    exec {prepareLock}>&-
  '';
  resetExitAgentRunning = 75;
  agentProcesses = lib.concatMapStringsSep " | " (
    b:
    let
      q = lib.escapeShellArg b;
    in
    "${q} | */${q} | */.${q}-wrapped | *${q}-code*/cli.js"
  ) (lib.unique (map (a: baseNameOf (lib.head a.command)) (lib.attrValues cfg.agents)));
  resetSteps = pkgs.writeShellScript "dev-env-reset-steps" ''
    rc=0
    trap rc=1 ERR
    d=${lib.escapeShellArg cfg.stateDir} n=$1 keep=''${2:-}
    ${trashOne}
    [[ ! -L $d/$n && -z $(${pkgs.findutils}/bin/find "$d/$n" -mindepth 1 -maxdepth 1 ! -name nix-cache ! -name eval-cache 2>/dev/null) ]] || rc=1
    ${prepareDirs}
    exit "$rc"
  '';
  ownCache = w: w.rootInGuest || w.ownNixCache;
  surfaced = w: cfg.sessionSurface != null && !w.sessionDock;
  aliasOf = w: if w.rootInGuest then "${w.name}.${keyAlias}" else keyAlias;
  hostKeyOf =
    w:
    if w.rootInGuest then
      "${cfg.stateDir}/${w.name}/ssh_host_ed25519_key"
    else
      "${cfg.stateDir}/ssh_host_ed25519_key";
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
  remote =
    w: resume:
    lib.escapeShellArg "${cfg.shell} -il -c ${lib.escapeShellArg "source ${agentScript w resume}"}";
  resumable =
    w:
    pkgs.writeShellApplication {
      name = "${w.hostName}-resumable";
      text = ''
        shopt -s nullglob
        found=("$HOME"/${w.agentDef.resumeWhen})
        (( ''${#found[@]} > 0 ))
      '';
    };

  hostOptions = w: {
    HostKeyAlias = aliasOf w;
    UserKnownHostsFile = "${cfg.stateDir}/known_hosts";
    StrictHostKeyChecking = "yes";
    LogLevel = "ERROR";
  };
  ssh =
    w: opts:
    "ssh ${opts} ${
      lib.concatStringsSep " " (lib.mapAttrsToList (k: v: "-o ${k}=${v}") (hostOptions w))
    } ${user}@${w.address}";
  ctl =
    w:
    pkgs.writeShellApplication {
      name = "${cfg.unitPrefix}-${w.name}";
      runtimeInputs = [
        pkgs.coreutils
        pkgs.openssh
      ];
      text = ''
        case ''${1-} in
          wait)
            for _ in $(seq 300); do
              if st=$(${ssh w "-o BatchMode=yes -o ConnectTimeout=2"} systemctl show --property=LoadState,ActiveState home-manager-${user}.service 2>/dev/null); then
                case $st in
                  *LoadState=not-found*|*ActiveState=active*) exit 0 ;;
                  *ActiveState=failed*) echo "home-manager-${user}.service failed in ${w.name}" >&2; exit 2 ;;
                esac
              fi
              sleep "''${WORKER_WAIT_TICK-1}" # overridable so the eval test does not wait 300 s
            done
            case ''${st-} in *ActiveState=activating*) echo "home-manager-${user}.service is still activating in ${w.name}" >&2 ;; esac
            exit 1 ;;
          resumable)
            ${
              if w.agentDef == null || w.agentDef.resumeWhen == null then
                "exit 1"
              else
                "${ssh w "-o BatchMode=yes"} ${lib.getExe (resumable w)} 2>/dev/null"
            } ;;
          attach)
            ${
              if w.agentDef == null then
                ''
                  exec ${ssh w attachOpts}
                ''
              else
                ''
                  cmd=${remote w false}
                  if [[ ''${2-} == continue ]]; then cmd=${remote w true}; fi
                  # Herdr detects the agent from the pane's foreground argv[0], so ssh is named after it
                  exec -a ${w.agent} ${ssh w attachOpts} "$cmd"
                ''
            } ;;
          turn)
            ${
              if w.sessionDock then
                ''
                  exec -a ${cfg.dock.agent} ${ssh w attachOpts} ${lib.escapeShellArg "${pkgs.dtach}/bin/dtach -a ${cfg.dock.socket} -E -z -r winch"}
                ''
              else
                "exit 2"
            } ;;
          *) echo "usage: ${cfg.unitPrefix}-${w.name} wait|resumable|attach [fresh|continue]|turn" >&2; exit 2 ;;
        esac
      '';
    };

  lanCaches = lib.filter (m: m != null) (
    map (builtins.match "http://([0-9.]+):([0-9]+)/?") config.nix.settings.substituters
  );
  guarded = cfg.blockedNetworks != [ ] && running != [ ];
  guardChain = hook: rules: ''
    chain ${hook} {
      type filter hook ${hook} priority filter; policy accept;
      iifname != "ve-*" accept
      ${lib.concatStringsSep "\n  " rules}
    }
  '';
  cacheRules = map (m: "ip daddr ${lib.head m} tcp dport ${lib.last m} accept") lanCaches;
  applyGuard = ''
    ${lib.getExe pkgs.nftables} -f - <<'EOF'
    add table inet dev-environments
    delete table inet dev-environments
    table inet dev-environments {
    ${guardChain "forward" (
      [
        "meta nfproto ipv6 drop"
        "meta l4proto { tcp, udp } th dport 53 accept"
      ]
      ++ cacheRules
      ++ map (c: "ip daddr ${c} drop") cfg.blockedNetworks
    )}
    ${guardChain "input" (
      [
        "meta l4proto ipv6-icmp accept"
        "meta nfproto ipv4 meta l4proto { tcp, udp } th dport 53 accept"
      ]
      ++ cacheRules
      ++ [ "ct state new drop" ]
    )}
    }
    EOF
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
      "${creds}/ssh_host_ed25519_key" = {
        hostPath = hostKeyOf w;
        isReadOnly = true;
      };
      "${creds}/${baseNameOf clientKey}.pub" = {
        hostPath = "${clientKey}.pub";
        isReadOnly = true;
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
    // lib.optionalAttrs w.sessionDock {
      "/session" = {
        hostPath = "${cfg.stateDir}/.sessions/dock/${w.name}";
        isReadOnly = false;
      };
    };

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

    services.openssh = {
      enable = true;
      startWhenNeeded = false;
      hostKeys = [
        {
          path = "${creds}/ssh_host_ed25519_key";
          type = "ed25519";
        }
      ];
      authorizedKeysFiles = [ "${creds}/${baseNameOf clientKey}.pub" ];
      settings = {
        PasswordAuthentication = false;
        KbdInteractiveAuthentication = false;
        PermitRootLogin = "no";
        AllowUsers = [ user ];
      };
    };

    nix = {
      channel.enable = false;
      nixPath = [ "nixpkgs=${pkgs.path}" ];
      registry.nixpkgs.to = {
        type = "path";
        inherit (pkgs) path;
      };
      settings = {
        flake-registry = "";
        inherit (config.nix.settings) max-jobs cores;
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
      sessionVariables = lib.mkIf (cfg.records != null) { PLATFORM_RECORD_SHIPPER = "host"; };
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
        description = "argv started in the guest's login shell; it ends in that shell. A reset refuses while one of a guest process's first three argv entries is that program's base name, as a path, or its .<name>-wrapped or <name>-code*/cli.js form.";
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
      paused = mkOption {
        type = types.bool;
        default = false;
        description = "Stopped, its container undeclared: its home, profiles and roots stay, its reserve is not counted, and flipping it back resumes the agent's session.";
      };
      scratch = mkOption {
        type = types.listOf (types.strMatching "[A-Za-z0-9_.-]+");
        default = [ ];
        description = "Directories directly under the home whose clones dev-env-reset@ trashes with the home without checking them for unpushed work.";
      };
      scratchChecked = mkOption {
        type = types.listOf (
          types.strMatching "([.]?[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+[.]?[A-Za-z0-9_-][A-Za-z0-9_.-]*"
        );
        default = [ ];
        example = [ ".cache/wt" ];
        description = "Paths under a `scratch` directory, relative to the home, that dev-env-reset@ still checks for unpushed work.";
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
      sessionDock = mkOption {
        type = types.bool;
        default = false;
        description = "A read-write /session from the host's .sessions/dock/<name>, root's, where a session's home and work tree are moved in for one turn, its pane opened by whoever moves it in (no session surface); adding it restarts the container once.";
      };
      ownNixCache = mkOption {
        type = types.bool;
        default = false;
        description = "Its own Nix fetcher and tarball cache, kept across resets like the eval cache, instead of the host's shared one; always under rootInGuest.";
      };
      rootInGuest = mkOption {
        type = types.bool;
        default = false;
        description = "Its own 65536 uids (guest root is an unprivileged host uid), its own host key, cache and sshd alias, and passwordless sudo. Only on a fresh instance: an existing one toggled refuses to start.";
      };
    };
  };
in
{
  options.systemd.services = mkOption {
    type = types.attrsOf (
      types.submodule (
        { name, ... }:
        {
          config = lib.mkIf (expendable && poolUnit name) {
            serviceConfig = {
              Slice = lib.mkOverride 50 "${slice}.slice";
              OOMScoreAdjust = cfg.pool.expendable;
            };
          };
        }
      )
    );
  };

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
    retired = mkOption {
      type = types.listOf nameType;
      default = [ ];
      description = "Names whose home dev-environments-prepare moves to stateDir/.trash, deleted a week later, and whose profiles and GC roots it deletes. It runs at boot and when its script changes, so at the switch that retires a name, after that switch has stopped the name's container; a container still running then is skipped until its next run.";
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
    paths = mkOption {
      type = types.attrsOf (types.either types.str (types.attrsOf types.str));
      internal = true;
      readOnly = true;
      default = {
        inherit home creds clientKey;
        egress = {
          credentials = "/run/credentials/dev-env-egress.service";
          private = "/tmp";
        };
      };
      description = "Paths other modules read: `home`, the host user's home and the guest's; `creds`, where host credentials are bound in a guest; `clientKey`, the host user's ssh key; `egress.credentials` and `egress.private`, the proxy's credentials and private directory, which no guest sees.";
    };
    sharedLocks = mkOption {
      type = types.nullOr types.externalPath;
      default = null;
      example = "/run/work-locks";
      description = "A host directory bound read-only at the same path into every guest, so a lock file in it is one inode on the host and in its guests; null, none.";
    };
    parkedSessions = mkOption {
      type = types.bool;
      default = false;
      description = "Also keep each parked session's work tree (.sessions/<id>/tree, the layout before session docks) rooted, as gcroots parked/<id>.";
    };
    dock = mkOption {
      type = types.nullOr (
        types.submodule {
          options = {
            socket = mkOption {
              type = types.strMatching "/[^[:space:]]+";
              description = "The guest's dtach socket a `turn` attaches to, an absolute path.";
            };
            agent = mkOption {
              type = types.strMatching "[a-z][a-z0-9-]*";
              description = "argv[0] of a `turn`'s ssh, which Herdr reads as the pane's agent.";
            };
          };
        }
      );
      default = null;
      description = "What a sessionDock instance's `turn` attaches to; null, no instance may set sessionDock.";
    };
    alert = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "Program run with a message when an instance's container fails, the pool's OOM killer fires or a disk runs low; null, no alerts.";
    };
    records = mkOption {
      type = types.nullOr (
        types.submodule {
          options = {
            url = mkOption {
              type = types.str;
              description = "Loki's base URL, http://<address>:<port>.";
            };
            address = mkOption {
              type = types.str;
              description = "Loki's IP address, the only one the shipper may reach.";
            };
            kinds = mkOption {
              type = types.listOf (types.strMatching "[a-z][a-z-]*");
              description = "The record kinds shipped, as the `kind` label; a line of any other kind is dropped.";
            };
            usage = mkOption {
              type = types.nullOr (types.strMatching "[1-9][0-9]*(s|min)");
              default = null;
              description = "How often dev-env-usage pushes each running instance's container cgroup counters and system, as host-made kind=usage records, per task when joined to the coordinator's handoffs; null, never.";
            };
            program = mkOption {
              type = types.path;
              description = "The shipper, run as `python3 -I <program> --state-dir --prefix --url --kinds --fleet [--metrics] <name>...`.";
            };
            recorder = mkOption {
              type = types.package;
              description = "The platform-record package: the daily trash sweep reports itself with it, as `<recorder> trash-sweep seen= deleted= bytes= result=`, and the execution pool's lane wrappers record locks with it.";
            };
            fleet = mkOption {
              type = types.listOf (types.strMatching "[A-Za-z0-9][A-Za-z0-9-]*");
              description = "The fleet's hostnames: a guest line whose node= or owner= names one (or its flake attribute, the name before a dash) is dropped, so a guest cannot speak for a fleet host.";
            };
          };
        }
      );
      default = null;
      description = "Loki the host ships each guest's platform records to (the spool ~/.local/state/platform-records), every 5 minutes and before a home is trashed, labelled job=platform, kind and host=<prefix>-<name> by the host, never by the guest; null, not shipped.";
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
    sessionSurface = mkOption {
      type = types.nullOr (
        types.submodule {
          options = {
            name = mkOption {
              type = types.strMatching "[a-z][a-z0-9-]*";
              description = "Its unit is <unitPrefix>-<name>-<instance>.";
            };
            script = mkOption {
              type = types.functionTo types.package;
              description = "Given an instance (with `ctl`, `agentDef`), a program run as the user: `start` once the container is up, `stop` when it goes.";
            };
          };
        }
      );
      default = null;
      description = "Where the agent's terminal lives (a multiplexer workspace); without one, `<unitPrefix>-<name> attach` opens it.";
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
      description = "Units and the entry point are <unitPrefix>-<name>.";
    };
    stateDir = mkOption {
      type = types.strMatching "/var/lib/[a-z0-9-]+";
      default = "/var/lib/dev-environments";
      description = "Homes and the guests' host key.";
    };
    nameservers = mkOption {
      type = types.listOf (types.strMatching "[0-9]{1,3}(\\.[0-9]{1,3}){3}");
      default = [ ];
      description = "IPv4 resolvers every guest uses instead of the stock copy of the host's resolv.conf, which can list only an IPv6 router-advertised server an IPv4-only guest cannot reach; empty keeps the copy.";
    };
    blockedNetworks = mkOption {
      type = types.listOf cidr;
      default = [ ];
      example = [ "192.168.10.0/24" ];
      description = "Networks the instances cannot reach through the host, and with any set not the host itself either, DNS (port 53) and the host's `http://<address>:<port>` substituters excepted; not with networking.nftables.flushRuleset.";
    };
    jumpHosts = mkOption {
      type = types.attrsOf types.str;
      default = { };
      example = {
        work = "build-box";
      };
      description = "Client side: `ssh <name>.<prefix>` reaches instance <name> through the host this maps <prefix> to, a known host here.";
    };
    pool.memory = mkOption {
      type = size;
      description = "MemoryMax of the environments' slice, the only ceiling: every instance's reserve fits in it, swap is capped at a quarter of it. The host must have both free: the swap is zram, held in RAM.";
    };
    pool.expendable = mkOption {
      type = types.nullOr (types.ints.between 1 1000);
      default = null;
      example = 500;
      description = "The OOMScoreAdjust of every unit the pool runs on a host that lends it spare memory (lenovo at night), or null for a pool host. Set, every such unit (container@<instance>, and each service named dev-env-*, dev-environments-*, exec-pool-*, <unitPrefix>-*, shunt-metrics-guest-* or nav-metrics-guest@) runs in the environments' slice at this score; the slice and its containers hold no MemoryLow or MemoryMin, take MemoryHigh at nine tenths of pool.memory and CPUWeight 50, and systemd-oomd kills in the slice at 40 % memory pressure, before user.slice's 80 %. The host's own work then wins every contest for memory.";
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
        services.dev-environments-prepare = lib.mkIf active {
          description = "Retire the retired developer environments and prepare the declared ones' directories";
          wantedBy = [ "multi-user.target" ];
          onFailure = lib.optionals (cfg.instances != { }) alertOn;
          unitConfig.RequiresMountsFor = mounted;
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ProtectSystem = "strict";
            ReadWritePaths = mounted;
          };
          script = ''
            set +e
            rc=0
            trap rc=1 ERR
            d=${lib.escapeShellArg cfg.stateDir}
            [[ -d $d ]] && install -d -m 0700 "$d/.trash"
            for n in ${lib.escapeShellArgs cfg.retired}; do
              ${config.systemd.package}/bin/systemctl is-active --quiet "container@$n.service" && continue
              ${trashOne}
            done
            ${prepareDirs}
            exit "$rc"
          '';
        };

        services.dev-environments-trash = lib.mkIf active {
          description = "Delete the developer environments' homes trashed over a week ago";
          onFailure = lib.optionals (cfg.instances != { }) alertOn;
          unitConfig.ConditionPathExists = "${cfg.stateDir}/.trash";
          serviceConfig = {
            Type = "oneshot";
            ExecStart = lib.escapeShellArgs (
              [
                (lib.getExe trashSweep)
                cfg.stateDir
              ]
              ++ lib.optional (cfg.records != null) (lib.getExe cfg.records.recorder)
            );
            ProtectSystem = "strict";
            ReadWritePaths = [ cfg.stateDir ];
          }
          // (
            if cfg.records == null then
              { PrivateNetwork = true; }
            else
              {
                IPAddressDeny = "any";
                IPAddressAllow = cfg.records.address;
                StateDirectory = "dev-environments-trash";
                StateDirectoryMode = "0700";
                Environment = [
                  "PLATFORM_LOKI_URL=${cfg.records.url}"
                  "PLATFORM_RECORD_SPOOL=/var/lib/dev-environments-trash/platform-records"
                ];
              }
          );
        };
        timers.dev-environments-trash = lib.mkIf active {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "daily";
            Persistent = true;
          };
        };
      };
    }

    (lib.mkIf (active && cfg.records != null) {
      systemd.services."dev-env-records@" = {
        description = "Ship developer environment %i's platform records to Loki";
        serviceConfig = recordsUnit [ "%i" ] "25s";
      };
      assertions =
        let
          fleet = map lib.toLower cfg.records.fleet;
          clash = lib.filter (n: lib.elem (lib.toLower "${cfg.prefix}-${n}") fleet) (
            lib.attrNames cfg.instances ++ cfg.retired
          );
        in
        [
          {
            assertion = clash == [ ];
            message = "services.devEnvironments: the record stream of ${
              lib.concatMapStringsSep ", " (n: "${cfg.prefix}-${n}") clash
            } would equal a fleet host's name (sam.fleet.hosts), so its guest's records would read as that host's; rename the instance or the prefix.";
          }
        ];
    })
    (lib.mkIf (cfg.instances != { } && cfg.records != null) {
      systemd = {
        services.dev-env-records = {
          description = "Ship the developer environments' platform records to Loki";
          serviceConfig =
            let
              u = recordsUnit (map (w: w.name) instances) "2min";
            in
            u
            // {
              ExecStart =
                u.ExecStart
                + " "
                + lib.escapeShellArgs [
                  "--metrics"
                  "${recordsMetrics}/guest-records.prom"
                ];
              SupplementaryGroups = [ "dev-env-records-metrics" ];
              ReadWritePaths = [ recordsMetrics ];
            };
        };
        tmpfiles.rules = [ "d ${recordsMetrics} 0775 root dev-env-records-metrics -" ];
        timers.dev-env-records = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "*:0/5";
            Persistent = true;
          };
        };
      };
      users.groups.dev-env-records-metrics = { };
      services.prometheus.exporters.node.extraFlags = [
        "--collector.textfile.directory=${recordsMetrics}"
      ];
    })
    (lib.mkIf (running != [ ] && cfg.records != null && cfg.records.usage != null) {
      systemd.services.dev-env-usage = {
        description = "Push the running developer environments' cgroup usage to Loki";
        serviceConfig = usageUnit (map (w: w.name) running);
      };
      systemd.timers.dev-env-usage = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "1min";
          OnUnitActiveSec = cfg.records.usage;
          AccuracySec = "1s";
        };
      };
    })

    (lib.mkIf (cfg.instances != { }) {
      systemd = {
        services = {
          "dev-env-reset@" = {
            description = "Reset developer environment %i to a fresh home";
            serviceConfig = {
              Type = "oneshot";
              SuccessExitStatus = toString resetExitAgentRunning;
              RuntimeDirectory = "dev-env-reset";
              RuntimeDirectoryPreserve = true;
            };
            scriptArgs = "%i";
            path = [
              pkgs.coreutils
              pkgs.findutils
              pkgs.gnugrep
              pkgs.util-linux
              config.systemd.package
            ];
            enableStrictShellChecks = true;
            script = ''
              n=$1
              trap 'echo $? > /run/dev-env-reset/"$n".status' EXIT
              names=${lib.escapeShellArg (lib.concatMapStringsSep " " (w: w.name) running)}
              [[ " $names " == *" $n "* ]] || { echo "$n: not a declared, unpaused instance" >&2; exit 1; }
              systemctl is-active --quiet "container@$n.service" || { echo "$n: container@$n is not running" >&2; exit 1; }
              # A real agent arrives over the guest's sshd, so it runs in the container unit's cgroup.
              cg=/sys/fs/cgroup$(systemctl show -p ControlGroup --value "container@$n.service")
              busy=$(find "$cg" -name cgroup.procs -exec cat {} + | while read -r pid; do
                mapfile -d ''' -t argv < "/proc/$pid/cmdline" 2>/dev/null || continue
                for a in "''${argv[@]:0:3}"; do
                  case $a in ${agentProcesses}) echo "$pid"; break ;; esac
                done
              done) || true
              [[ -z $busy ]] || { echo "$n: an agent is running (pids ''${busy//$'\n'/ }); not reset" >&2; exit ${toString resetExitAgentRunning}; }
              scratch=() checked=()
              case $n in
                ${lib.concatMapStrings (
                  w:
                  "${w.name}) scratch=(${lib.escapeShellArgs w.scratch})${
                    lib.optionalString (w.scratchChecked != [ ]) " checked=(${lib.escapeShellArgs w.scratchChecked})"
                  } ;;
"
                ) (lib.filter (w: w.scratch != [ ]) running)}
              esac
              # Run by the guest's own systemd as its user, inside the container's limits: git acts on the clones' config
              # (hooks, fsmonitor, filters), which must not run on the host.
              # shellcheck disable=SC2016 # the script expands inside the guest
              # --expand-environment=no: systemd would otherwise substitute each ''${...} in the script before bash sees it
              held=$(systemd-run -M "$n" --uid=${user} --expand-environment=no --wait --pipe --quiet -- ${pkgs.bash}/bin/bash -c '
                cd "$HOME" || { echo "the home cannot be entered"; exit 0; }
                skip=(); while (($#)) && [[ $1 != -- ]]; do skip+=(-path "./$1" -prune -o); shift; done; shift
                roots=(.); for c in "$@"; do [[ -L ./$c || ! -d ./$c ]] || roots+=("./$c"); done
                errs=$(${pkgs.findutils}/bin/find "''${roots[@]}" -maxdepth 5 "''${skip[@]}" -name .git -prune -print 2>&1 >/dev/null)
                [[ -z $errs ]] || echo "paths under the home cannot be read"
                ${pkgs.findutils}/bin/find "''${roots[@]}" -maxdepth 5 "''${skip[@]}" -name .git -prune -print 2>/dev/null | while read -r g; do
                  r=''${g%/.git}
                  st=$(${pkgs.git}/bin/git -C "$r" status --porcelain 2>&1) || st="unreadable: $st"
                  [[ -z $st ]] || echo "$r: uncommitted changes or an unreadable repository"
                  head=; ${pkgs.git}/bin/git -C "$r" rev-parse -q --verify HEAD >/dev/null && head=HEAD
                  [[ -z $(${pkgs.git}/bin/git -C "$r" log --branches $head --not --remotes --oneline 2>&1) ]] || echo "$r: commits on no remote"
                  [[ -z $(${pkgs.git}/bin/git -C "$r" stash list 2>&1) ]] || echo "$r: a stash"
                done
                exit 0
              ' bash "''${scratch[@]}" -- "''${checked[@]}") || { echo "$n: could not check the guest for unpushed work; not reset" >&2; exit 1; }
              [[ -z $held ]] || { printf '%s: not reset, the guest holds work that is not pushed:\n%s\n' "$n" "$held" >&2; exit 1; }
              systemctl stop "container@$n.service"
              install -d -m 0700 ${lib.escapeShellArg cfg.stateDir}/.trash
              # a pool slot is reset every task turn, seconds apart in a session: without this the container's start limit
              # (startLimitBurst below) fails it on the fourth turn in ten minutes
              systemctl reset-failed "container@$n.service"
              if ! ${resetSteps} "$n" caches; then
                systemctl start "container@$n.service" || true
                echo "$n: the reset failed after the stop; the container was started again on what is left" >&2
                exit 1
              fi
              systemctl start "container@$n.service"
              echo "$n: reset; the old home is in ${cfg.stateDir}/.trash for a week"
            '';
          };
          dev-environments-gcroots = {
            description = "Root the developer environments' devenv closures before garbage collection";
            requiredBy = lib.optionals config.nix.gc.automatic [ "nix-gc.service" ];
            before = lib.optionals config.nix.gc.automatic [ "nix-gc.service" ];
            serviceConfig.Type = "oneshot";
            enableStrictShellChecks = true;
            script = ''
              rc=0
              # refresh <tree> <roots>: a root in <roots> for each devenv link under <tree>
              refresh() {
                local home=$1 roots=$2 ok=1 found l t name r
                rm -f "$roots"/.home-*
                found=$(find "$home" -ignore_readdir_race \( -name node_modules -o -name target -o -name .git \) -prune \
                  -o -path '*/.devenv/gc/*' -type l -print) || { ok=0; rc=1; }
                local -A keep=()
                while IFS= read -r l; do
                  t=$(readlink "$l") || continue
                  [[ $t == /nix/store/* && $t != *..* && -e $t ]] || continue
                  name=home-$(echo -n "$l" | sha1sum | cut -c1-16)
                  ln -sfn "$t" "$roots/.$name" && mv -T "$roots/.$name" "$roots/$name" || rc=1
                  keep[$name]=1
                done <<< "$found"
                # only a complete scan may drop a root; a failed one keeps what it had and fails the unit, and with it nix-gc
                if (( ok )); then
                  for r in "$roots"/home-*; do
                    if [[ -L $r && -z ''${keep[''${r##*/}]-} ]]; then rm -f "$r"; fi
                  done
                fi
              }
              for home in ${lib.escapeShellArg cfg.stateDir}/*/home; do
                n=''${home%/home}; n=''${n##*/}
                roots=/nix/var/nix/gcroots/per-container/$n
                [[ -d $roots ]] || continue
                refresh "$home" "$roots"
              done
              # A session's work tree, parked (.sessions/<id>/tree) or docked in a slot (.sessions/dock/<slot>/cur), each
              # under its own roots dir, parked/<id> or dock/<slot>. A dock or park moves the tree between two keys, possibly in the middle of this
              # run, so a key no longer found keeps its roots for an hour (each refresh rewrites a live key's dir).
              s=${lib.escapeShellArg cfg.stateDir}/.sessions
              if [[ -d $s ]]; then
                install -d -m 0755 ${sessionRoots}
                declare -A live=()
                for home in ${lib.optionalString cfg.parkedSessions ''"$s"/*/tree/work ''}"$s"/dock/*/cur/work; do
                  [[ -d $home && ! -L $home ]] || continue
                  case $home in
                    "$s"/dock/*) k=''${home#"$s"/dock/} k=dock/''${k%/cur/work} ;;
                    ${lib.optionalString cfg.parkedSessions ''*) k=''${home#"$s"/} k=parked/''${k%/tree/work} ;;''}
                  esac
                  install -d -m 0755 "${sessionRoots}/''${k%/*}" "${sessionRoots}/$k"
                  refresh "$home" "${sessionRoots}/$k"
                  live[$k]=1
                done
                for r in ${sessionRoots}/${if cfg.parkedSessions then "{parked,dock}" else "dock"}/*; do
                  if [[ -d $r && ! -L $r && -z ''${live[''${r#${sessionRoots}/}]-} && -n $(find "$r" -maxdepth 0 -mmin +60) ]]; then rm -rf "$r"; fi
                done
              fi
              exit $rc
            '';
          };
          dev-env-sessions-metrics = {
            description = "Size the developer environments' session docks, for node-exporter";
            path = [ pkgs.coreutils ];
            enableStrictShellChecks = true;
            serviceConfig = {
              Type = "oneshot";
              CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
              NoNewPrivileges = true;
              ProtectSystem = "strict";
              ProtectHome = true;
              PrivateTmp = true;
              PrivateNetwork = true;
              ReadWritePaths = [ sessionMetrics ];
              Nice = 19;
              IOSchedulingClass = "idle";
            };
            script = ''
              d=${lib.escapeShellArg cfg.stateDir}
              shopt -s nullglob
              # total <path>...: their disk bytes; a file a turn deletes mid-walk fails du, the total still counts the rest
              total() {
                local b=0
                (( $# == 0 )) || b=$({ du -scxB1 -- "$@" 2>/dev/null || true; } | tail -n 1 | cut -f1)
                [[ $b =~ ^[0-9]+$ ]] || { echo "du gave no total for $*" >&2; return 1; }
                echo "$b"
              }
              # emit <kind> <tree>...
              emit() {
                local kind=$1 b
                shift
                b=$(total "$@")
                printf 'homelab_dev_env_sessions_bytes{kind="%s"} %s\n' "$kind" "$b"
                printf 'homelab_dev_env_session_trees{kind="%s"} %s\n' "$kind" "$#"
              }
              trash=("$d"/.trash/*)
              tb=$(total "''${trash[@]}")
              fs=$(df -B1 --output=size "$d" | tail -n 1 | tr -d ' ')
              [[ $fs =~ ^[0-9]+$ ]] || { echo "df gave no size for $d" >&2; exit 1; }
              {
                emit docked "$d"/.sessions/dock/*/cur
                # retired homes and removed sessions, freed a week after they were moved there
                printf 'homelab_dev_env_trash_bytes %s\n' "$tb"
                printf 'homelab_dev_env_trash_entries %s\n' "''${#trash[@]}"
                printf 'homelab_dev_env_sessions_filesystem_bytes %s\n' "$fs"
              } > ${sessionMetrics}/sessions.prom.tmp
              mv ${sessionMetrics}/sessions.prom.tmp ${sessionMetrics}/sessions.prom
            '';
          };
        };
        timers.dev-environments-gcroots = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnBootSec = "2min";
            OnUnitActiveSec = "15min";
          };
        };
        tmpfiles.rules = [ "d ${sessionMetrics} 0755 root root -" ];
        timers.dev-env-sessions-metrics = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnBootSec = "5min";
            OnUnitActiveSec = "15min";
          };
        };
      };
      services.prometheus.exporters.node.extraFlags = [
        "--collector.textfile.directory=${sessionMetrics}"
      ];
    })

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
          services.dev-env-watch = {
            serviceConfig = sandboxed // {
              Type = "oneshot";
              StateDirectory = "dev-env-watch";
            };
            path = [
              pkgs.coreutils
              pkgs.gawk
            ];
            enableStrictShellChecks = true;
            script = ''
              rc=0
              # no cgroup file (the slice has no unit yet) leaves now empty: skip the OOM check, still check the disks
              now=$(awk '$1 == "oom_kill" { print $2 }' /sys/fs/cgroup/${slice}.slice/memory.events 2>/dev/null) || now=
              if [[ -n $now ]]; then
                was=$(cat "$STATE_DIRECTORY/oom_kill" 2>/dev/null || echo "$now")
                (( now >= was )) || was=0
                if (( now == was )) || ${cfg.alert} "$((now - was)) process(es) in ${hostName}'s pool killed by the OOM killer"; then echo "$now" > "$STATE_DIRECTORY/oom_kill"; else rc=1; fi
              fi
              for dir in ${lib.escapeShellArg cfg.stateDir} /nix; do
                # a failed df leaves free empty: skip this directory, still check the next
                free=$(df --output=avail -BG "$dir" | tail -1 | tr -dc 0-9) || free=
                seen="$STATE_DIRECTORY/disk-$(echo "$dir" | tr / _)"
                if [[ -z $free ]] || ! (( free < 10 )); then continue; fi
                [[ -e $seen ]] && (( $(date +%s) - $(stat -c %Y "$seen") < 3600 )) && continue
                if ${cfg.alert} "${hostName}: $dir has ''${free}G free"; then touch "$seen"; else rc=1; fi
              done
              exit $rc
            '';
          };
          timers.dev-env-watch = {
            wantedBy = [ "timers.target" ];
            timerConfig = {
              OnBootSec = "2min";
              OnUnitActiveSec = "2min";
            };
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
          bothRetired = lib.intersectLists cfg.retired (lib.attrNames cfg.instances);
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
            assertion = cfg.sessionSurface == null || hostUser.linger or false == true;
            message = "${p}.sessionSurface runs as ${user} in their user manager, which needs users.users.${user}.linger = true.";
          }
          {
            assertion = bothRetired == [ ];
            message = "${p}.retired: ${lib.concatStringsSep ", " bothRetired} is also declared in instances.";
          }
          {
            assertion =
              cfg.blockedNetworks == [ ]
              || !(config.networking.nftables.enable && config.networking.nftables.flushRuleset);
            message = "${p}.blockedNetworks cannot be used with networking.nftables.flushRuleset, which drops the guests' table.";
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
          assertion = builtins.match "[A-Za-z0-9_][A-Za-z0-9_.-]*" n != null && n != "ssh_host_ed25519_key";
          message = "${p}.credentials.${n}: a file name of [A-Za-z0-9_.-], and not the reserved ssh_host_ed25519_key.";
        }) cfg.credentials
        ++ lib.mapAttrsToList (n: a: {
          assertion =
            !lib.elem (baseNameOf (lib.head a.command)) [
              "bash"
              "sh"
              "fish"
              "env"
              "node"
              "python"
              "python3"
              "nix"
            ];
          message = "${p}.agents.${n}.command: its first element names the process a reset waits for, so it must be the agent's own program, not ${lib.head a.command}.";
        }) cfg.agents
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
              assertion = w.prompt == null || cfg.sessionSurface != null;
              message = "${i}.prompt needs a sessionSurface to deliver it.";
            }
            {
              assertion = !w.sessionDock || w.agent == "none";
              message = "${i}.sessionDock is set but agent is not \"none\": a docked instance gets no session surface to start it.";
            }
            {
              assertion = !w.sessionDock || cfg.dock != null;
              message = "${i}.sessionDock is set but ${p}.dock is null: its `turn` has no socket to attach to.";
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
          ++ lib.optional (!w.paused) {
            assertion = config.containers.${w.name}.config.services.openssh.enable;
            message = "${i}: a guest module disabled sshd, the only way into it.";
          }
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
            autoStart = true;
            privateNetwork = true;
            inherit (w) hostAddress;
            localAddress = w.address;
            privateUsers = if w.rootInGuest then baseOf w else "no";
            extraFlags = lib.optional w.rootInGuest "--private-users-ownership=auto";
            bindMounts = lib.mapAttrs (
              n: b:
              b
              // lib.optionalAttrs (w.rootInGuest && b.isReadOnly && n != "${creds}/ssh_host_ed25519_key") {
                mountPoint = "${n}:idmap";
              }
            ) (binds w);
            config = guest w;
          }
        ) running
      );

      systemd.slices.${slice}.sliceConfig = {
        MemoryMax = cfg.pool.memory;
        MemoryLow = if expendable then 0 else reservedMem;
        MemorySwapMax = cfg.pool.memory / 4;
      }
      // lib.optionalAttrs expendable {
        MemoryHigh = cfg.pool.memory / 10 * 9;
        CPUWeight = 50;
        ManagedOOMMemoryPressure = "kill";
        ManagedOOMMemoryPressureLimit = "40%";
      };

      systemd.services = lib.listToAttrs (
        lib.concatMap (
          w:
          [
            (lib.nameValuePair "container@${w.name}" {
              wants = [
                "dev-environments-prepare.service"
              ]
              ++ lib.optional (surfaced w) "${cfg.unitPrefix}-${cfg.sessionSurface.name}-${w.name}.service";
              requires = lib.optional guarded "dev-environments-firewall.service";
              after = [
                "dev-environments-prepare.service"
              ]
              ++ lib.optional guarded "dev-environments-firewall.service";
              reloadIfChanged = true;
              onFailure = alertOn;
              partOf = [ "${cfg.unitPrefix}-${w.name}.service" ];
              startLimitIntervalSec = 600;
              startLimitBurst = 3;
              serviceConfig = {
                Slice = lib.mkForce "${slice}.slice";
                MemoryLow = if expendable then 0 else w.memory.reserved;
                MemoryMin = if expendable then 0 else w.memory.reserved;
                CPUWeight = lib.min 10000 (100 * w.cpu.reserved);
                ExecStartPre = lib.mkBefore (
                  lib.optional (cfg.nameservers == [ ])
                    "-${pkgs.writeShellScript "worker-wait-resolv-conf" ''
                      for _ in {1..30}; do ${pkgs.gnugrep}/bin/grep -q ^nameserver /etc/resolv.conf && exit; ${pkgs.coreutils}/bin/sleep 1; done
                    ''}"
                  ++ [
                    "${if w.sessionDock then freshOnToggle else idCheck} ${cfg.stateDir}/${w.name} ${idBase w}"
                  ]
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
          ]
          ++ lib.optional (surfaced w) (
            lib.nameValuePair "${cfg.unitPrefix}-${cfg.sessionSurface.name}-${w.name}" (
              let
                surface = cfg.sessionSurface.script (w // { ctl = lib.getExe (ctl w); });
              in
              {
                description = "Session surface of developer environment ${w.name}";
                bindsTo = [ "container@${w.name}.service" ];
                wants = [ "user@${toString cfg.uid}.service" ];
                after = [
                  "container@${w.name}.service"
                  "user@${toString cfg.uid}.service"
                ];
                environment.XDG_RUNTIME_DIR = "/run/user/${toString cfg.uid}";
                restartIfChanged = false;
                onFailure = alertOn;
                serviceConfig = {
                  Type = "simple";
                  RemainAfterExit = true;
                  User = user;
                  Restart = "on-failure";
                  RestartPreventExitStatus = 2;
                  RestartSec = 10;
                  ExecStart = "${lib.getExe surface} start";
                  ExecStop = "${lib.getExe surface} stop";
                };
              }
            )
          )
        ) running
      );

      environment.systemPackages = map ctl instances;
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
      programs.ssh.extraConfig = lib.concatMapStrings (
        w:
        ''
          Host ${w.name} ${w.name}.${cfg.prefix}
            User ${user}
        ''
        + lib.concatStrings (lib.mapAttrsToList (k: v: "  ${k} ${v}\n") (hostOptions w))
      ) instances;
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

    (lib.mkIf guarded {
      systemd.services.dev-environments-firewall = {
        description = "Keep the dev environments off blockedNetworks and their host";
        wantedBy = [ "multi-user.target" ];
        reloadIfChanged = true;
        script = applyGuard;
        reload = applyGuard;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStop = "${lib.getExe pkgs.nftables} destroy table inet dev-environments";
        };
      };
    })

    (lib.mkIf (cfg.jumpHosts != { }) {
      assertions = lib.mapAttrsToList (prefix: host: {
        assertion =
          builtins.match "[a-z][a-z0-9-]*" prefix != null
          && lib.elem host (lib.concatMap (k: k.hostNames) (lib.attrValues config.programs.ssh.knownHosts));
        message = "services.devEnvironments.jumpHosts.${prefix}: the prefix is [a-z][a-z0-9-]*, and ${host} must be pinned in programs.ssh.knownHosts.";
      }) cfg.jumpHosts;
      programs.ssh.extraConfig = lib.concatStrings (
        lib.mapAttrsToList (prefix: host: ''
          Host *.${prefix}
            ProxyJump ${host}
            User ${user}
            UserKnownHostsFile ~/.ssh/known_hosts_environments
            StrictHostKeyChecking accept-new
            ConnectTimeout 10
            LogLevel ERROR
        '') cfg.jumpHosts
      );
    })
  ];
}
