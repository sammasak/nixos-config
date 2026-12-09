{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  cfg = config.homelab.execPool;
  dev = config.services.devEnvironments;
  slotNames = map (n: "pool${toString n}") (lib.range 1 cfg.slots);
  lightSlots = lib.drop (cfg.slots - cfg.light.slots) slotNames;
  isLight = n: lib.elem n lightSlots;
  slotAgents = n: lib.remove "none" cfg.slotAgents.${n};
  declaredElsewhere = lib.unique (
    lib.concatMap (d: lib.attrNames d.value) (
      lib.filter (
        d: !lib.hasSuffix "/modules/workers/execution-pool.nix" d.file
      ) options.services.devEnvironments.instances.definitionsWithLocations
    )
  );
  collisions = lib.intersectLists slotNames (declaredElsewhere ++ dev.retired);
  pkg = pkgs.callPackage ../../pkgs/exec-pool/package.nix { };
  probeChecks =
    n: [ "dns" ] ++ lib.optional (lib.elem "claude" (slotAgents n)) "model" ++ [ "github" ];
  probe = {
    description = "Probe each running pool slot's DNS, model proxy and GitHub proxy from inside it";
    after = [ "dev-env-egress.service" ] ++ map (n: "container@${n}.service") slotNames;
    path = [ config.systemd.package ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = lib.escapeShellArgs (
        [
          (lib.getExe' pkg "exec-pool-slot-probe")
          "run"
          "--user"
          dev.user
          "--textfile"
          "/run/node-exporter-textfile/exec-pool-slot-probe.prom"
          "--model-port"
          (toString dev.egress.anthropic.port)
          "--github-port"
          (toString dev.egress.github.port)
          "--repo"
          (lib.head cfg.repos)
        ]
        ++ map (n: "${n}=${lib.concatStringsSep "," (probeChecks n)}") slotNames
      );
      TimeoutStartSec = 180;
      PrivateTmp = true;
      ProtectHome = true;
      ProtectSystem = "strict";
      ReadWritePaths = [ "/run/node-exporter-textfile" ];
      NoNewPrivileges = true;
    };
  };
  poolWait = pkgs.runCommand "pool-wait" { } ''
    install -D ${pkg}/bin/pool-wait $out/bin/pool-wait
  '';

  inventory = pkgs.writeShellApplication {
    name = "worker-pool-inventory";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.gnused
      pkgs.jq
      config.systemd.package
    ];
    text = ''
      slots=(${lib.escapeShellArgs slotNames})
      for n in "''${slots[@]}"; do
        u=container@$n.service
        jq -cn --arg slot "$n" \
          --arg state "$(systemctl show -P ActiveState "$u")" \
          --arg sub "$(systemctl show -P SubState "$u")" \
          --arg closure "$(sed -n 's/^SYSTEM_PATH=//p' /etc/nixos-containers/"$n".conf)" \
          --arg memoryMin "$(systemctl show -P MemoryMin "$u")" \
          --arg memoryLow "$(systemctl show -P MemoryLow "$u")" \
          --arg cpuWeight "$(systemctl show -P CPUWeight "$u")" \
          --arg slice "$(systemctl show -P Slice "$u")" \
          '{ $slot, $state, $sub, $closure, memory: { min: $memoryMin, low: $memoryLow }, cpu: { weight: $cpuWeight }, $slice }'
      done
    '';
  };
in
{
  imports = [ ../homelab/exec-pool-options.nix ];

  config = lib.mkIf cfg.enable {
    services.devEnvironments = {
      instances = lib.genAttrs slotNames (n: {
        agent = "none";
        telemetry = config.sam.profile.nativeOtel && slotAgents n != [ ];
        headlessAgents = slotAgents n;
        egress = {
          github.repos = cfg.repos;
          github.ownRefs = lib.mkIf cfg.ownRefsOnly "/run/exec-pool-runner/${n}/manifest.json";
          inherit (cfg) monitoring;
        };
        sessionDock = true;
        rootInGuest = cfg.slot.privateUsers;
        ownNixCache = true;
        scratch = [
          "attempts"
          ".cache"
        ];
        scratchChecked = [ ".cache/wt" ];
        memory.reserved = if isLight n then cfg.light.memory else cfg.slot.memory;
        cpu.reserved = if isLight n then cfg.light.cpu else cfg.slot.cpu;
        nix.idleExtraJobs = if isLight n then 0 else cfg.slot.nixIdleExtraJobs;
      });
      parkedSessions = true;
      dock = {
        socket = lib.trim (builtins.readFile ../../pkgs/exec-pool/agent-socket);
        agent = "claude";
      };
    };
    systemd = {
      services =
        lib.genAttrs
          (map (n: "container@${n}") (
            lib.filter (n: dev.instances ? ${n} && !dev.instances.${n}.paused) lightSlots
          ))
          (_: {
            serviceConfig.CPUQuota = cfg.light.cpuQuota;
          })
        // lib.optionalAttrs (cfg.slots > 0) { exec-pool-slot-probe = probe; };

      units = lib.genAttrs (map (n: "dev-env-reset@${n}.service") slotNames) (_: {
        overrideStrategy = "asDropin";
        text = ''
          [Unit]
          StartLimitIntervalSec=0
        '';
      });
      timers.exec-pool-slot-probe = lib.mkIf (cfg.slots > 0) {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "5min";
          OnUnitActiveSec = "5min";
        };
      };
    };

    environment.systemPackages = lib.optional (cfg.slots > 0) inventory;

    services.devEnvironments.guestModules = [
      (
        {
          devEnvironment,
          config,
          pkgs,
          ...
        }:
        let
          lane =
            name: real: text:
            lib.hiPrio (
              pkgs.writeShellScriptBin name ''
                ${refusal name}light() {
                  # CLASS COMMAND...: COMMAND under the light lock, within 900 s; not on scheduled-gate.lock, which would
                  # stall a turn for the gate's whole run, two hours and more. The lock is this shell's, closed in COMMAND
                  # as flock -o would; each call, a timed-out one included, is one kind=lock record of its wait apart from
                  # its hold, in the spool the host ships.
                  local class=$1 start=$SECONDS rc=0 fd held
                  shift
                  exec {fd}</run/work-locks/light-work.lock
                  ${pkgs.util-linux}/bin/flock -w 900 -E 75 "$fd" || rc=$?
                  [ "$rc" -ne 75 ] || echo "${name}: /run/work-locks/light-work.lock still held after 900 s" >&2
                  held=$SECONDS
                  if [ "$rc" -eq 0 ]; then
                    WORK_LOCKS_HELD=1 "$@" {fd}<&-
                    rc=$?
                  fi
                  exec {fd}<&-
                  PLATFORM_RECORD_SHIPPER=host PLATFORM_RECORD_SPOOL=${spool} ${lib.getExe record} lock lane=light class="$class" wait_seconds=$((held - start)) seconds=$((SECONDS - held)) rc="$rc" >&2 || :
                  return "$rc"
                }
                if [ -z "''${WORK_LOCKS_HELD:-}" ] && [ -e /run/work-locks/light-work.lock ]; then
                  ${text}
                fi
                exec ${real} "$@"
              ''
            );
          nix = lib.getExe config.nix.package;
          devenv = lib.getExe pkgs.devenv;
          heavyTasks = {
            "nixos:seventh-host-test" = "5.6 GB (its slot's peak, one host's evaluation 4.8 GiB)";
            "nixos:qa" = "the 5.6 GB of nixos:seventh-host-test, one of its gates";
          };
          refusal =
            name:
            lib.optionalString (name == "devenv" && isLight devEnvironment.name) ''
              r=
              for a; do
                case $r:$a in
                  :tasks) r=t ;;
                  t:run) r=r ;;
                  t:-*) ;;
                  t:*) r= ;;
                  ${lib.concatStrings (
                    lib.mapAttrsToList (t: need: ''
                      r:${t})
                        echo "devenv: ${t} refused in ${devEnvironment.name}, a light slot reserving ${cfg.light.memory}: it needs ${need}; run it in a full slot (${cfg.slot.memory} reserved) or leave it to the scheduled gate" >&2
                        exit 77 ;;
                    '') heavyTasks
                  )}
                esac
              done
            '';
          record = dev.records.recorder;
          spool = "${config.users.users.${dev.user}.home}/.local/state/platform-records";
          cargoJobs = toString (
            lib.max 1 (dev.instances.${devEnvironment.name}.memory.reserved / 1073741824)
          );
        in
        lib.mkIf (lib.elem devEnvironment.name slotNames) {
          environment.systemPackages = [
            poolWait
            (lane "nix" nix ''
              # the subcommand after any `--option k v`, which goes on to the evaluation
              n=1
              while [ "''${!n:-}" = --option ]; do n=$((n + 3)); done
              m=$((n + 1))
              case ''${!n:-} in
                eval | path-info | derivation) light "nix-''${!n}" ${nix} "$@"; exit ;;
                # check builds as it evaluates: wholly under the lock
                flake) case ''${!m:-} in show | metadata | info | check) light "nix-flake-''${!m}" ${nix} "$@"; exit ;; esac ;;
                build)
                  all=("$@")
                  # each flake attribute's drvPath, or each attribute's of one --expr or --file, under the lock, its build
                  # outside; another form runs unlocked
                  flags=("''${@:1:n-1}") evalflags=("''${@:1:n-1}") attrs=() src=() whole=
                  shift "$n"
                  while [ $# -gt 0 ]; do
                    case $1 in
                      # a value missing: nix's own refusal
                      -o | --out-link | --expr | -f | --file | --arg | --argstr) [ $# -ge 2 ] || whole=1 ;;&
                      --arg | --argstr) [ $# -ge 3 ] || whole=1 ;;&
                      -o | --out-link) flags+=("$1" "''${2:-}"); shift ;;
                      # the newline ends a trailing comment in E, which nix build reads but --apply would extend
                      --expr) [ ''${#src[@]} -eq 0 ] || whole=1; src=(--expr "''${2:-}"$'\n'); shift ;;
                      -f | --file) [ ''${#src[@]} -eq 0 ] || whole=1; src=(--file "''${2:-}"); shift ;;
                      --arg | --argstr) evalflags+=("$1" "''${2:-}" "''${3:-}"); shift; shift ;;
                      --impure | --show-trace | --no-write-lock-file) flags+=("$1"); evalflags+=("$1") ;;
                      --no-link | -L | --print-build-logs | --print-out-paths | --keep-going | -k | --json | --rebuild | --dry-run) flags+=("$1") ;;
                      -*) whole=1 ;;
                      *^* | *'#') whole=1 ;;
                      *) attrs+=("$1") ;;
                    esac
                    shift
                  done
                  # with --expr or --file a positional is an attribute of it, without one a flake reference
                  for a in "''${attrs[@]}"; do
                    case $a in *'#'*) [ ''${#src[@]} -eq 0 ] || whole=1 ;; *) [ ''${#src[@]} -gt 0 ] || whole=1 ;; esac
                  done
                  [ -z "$whole" ] && [ $((''${#attrs[@]} + ''${#src[@]})) -gt 0 ] || exec ${nix} "''${all[@]}"
                  # drv^ the outputs nix build would pick (outputSpecified, then meta.outputsToInstall), not ^* (every
                  # output); with neither, a flake attribute's out and a file's or expression's every output. Anything but
                  # one derivation (a function to call, a set or list of them) prints nothing: nix build runs it whole.
                  fallback='[ "out" ]'
                  [ ''${#src[@]} -eq 0 ] || fallback='d.outputs or [ d.outputName ]'
                  apply="d: if builtins.isAttrs d && d.type or null == \"derivation\" then d.drvPath + \"^\" + builtins.concatStringsSep \",\" (if d.outputSpecified or false then [ d.outputName ] else d.meta.outputsToInstall or $fallback) else \"\""
                  [ ''${#attrs[@]} -gt 0 ] || attrs=("")
                  # every evaluation in one hold, not a wait on the lock per attribute. A drv is unrooted from its
                  # evaluation to the build (a guest's roots dangle on the host): a host collection between them fails it.
                  picks=$(light nix-build-eval ${pkgs.bash}/bin/bash -c '
                    nix=$1 apply=$2 k=$3; shift 3; flags=("''${@:1:k}"); shift "$k"; s=$1; shift; src=("''${@:1:s}"); shift "$s"
                    for a; do
                      d=$("$nix" eval "''${flags[@]}" --raw "''${src[@]}" "$a" --apply "$apply") || exit
                      [ -n "$d" ] || exit 64
                      echo "$d"
                    done
                  ' pick ${nix} "$apply" ''${#evalflags[@]} "''${evalflags[@]}" ''${#src[@]} "''${src[@]}" "''${attrs[@]}")
                  rc=$?
                  [ "$rc" -ne 64 ] || exec ${nix} "''${all[@]}"
                  [ "$rc" -eq 0 ] || exit "$rc"
                  readarray -t drvs <<<"$picks"
                  exec ${nix} build "''${flags[@]}" "''${drvs[@]}" ;;
              esac
            '')
            (lane "nix-instantiate" "${config.nix.package}/bin/nix-instantiate" ''
              light nix-instantiate ${config.nix.package}/bin/nix-instantiate "$@"; exit
            '')
            (lane "nix-build" "${config.nix.package}/bin/nix-build" ''
              light nix-build ${config.nix.package}/bin/nix-build "$@"; exit
            '')
            (lane "devenv" devenv ''
              warm_key() {
                local f v db=$1/nix-eval-cache.db files=()
                [ -f "$1/input-paths.txt" ] && [ -f "$db" ] || return
                {
                  echo ${devenv}
                  ${pkgs.coreutils}/bin/stat -c 'db %d:%i' "$db"
                  { printf '%s\n' HOME DEVENV_CONTAINER SECRETSPEC_SECRETS NIXPKGS_ALLOW_UNFREE NIXPKGS_ALLOW_INSECURE \
                      NIXPKGS_ALLOW_BROKEN NIXPKGS_ALLOW_NONSOURCE NIXPKGS_ALLOW_UNSUPPORTED_SYSTEM
                    ${pkgs.sqlite}/bin/sqlite3 -readonly "$db" 'SELECT DISTINCT name FROM eval_env_input' 2>/dev/null
                  } | ${pkgs.coreutils}/bin/sort -u | while IFS= read -r v; do
                    case $v in "" | [0-9]* | *[!A-Za-z0-9_]*) continue ;; esac
                    if [ -n "''${!v+set}" ]; then printf 'env %s=%s\n' "$v" "''${!v}"; else echo "env $v unset"; fi
                  done
                  while IFS= read -r f; do
                    if [ -d "$f" ]; then echo "$f dir $(${pkgs.coreutils}/bin/ls -A "$f" | ${pkgs.coreutils}/bin/sha256sum)"
                    elif [ -e "$f" ]; then files+=("$f")
                    else echo "$f absent"; fi
                  done <"$1/input-paths.txt"
                  [ ''${#files[@]} -eq 0 ] || ${pkgs.coreutils}/bin/sha256sum -- "''${files[@]}" 2>/dev/null
                } | ${pkgs.coreutils}/bin/sha256sum
              }
              case ''${1:-} in
                eval | info | search | direnv-export) light "devenv-$1" ${devenv} "$@"; exit ;;
                shell | tasks | test | up | processes | build)
                  # devenv's root: the nearest directory up with a devenv.nix, as devenv finds it
                  d=$PWD
                  while [ "$d" != / ] && [ ! -e "$d/devenv.nix" ]; do d=''${d%/*} d=''${d:-/}; done
                  d=$d/.devenv
                  k=$(warm_key "$d")
                  if [ -z "$k" ] || [ "$(${pkgs.coreutils}/bin/cat "$d/light-warm" 2>/dev/null)" != "$k" ]; then
                    if light devenv-warm-up ${devenv} shell -- true >&2 && [ -n "$k" ] && [ "$(warm_key "$d")" = "$k" ]; then
                      { echo "$k" >"$d/light-warm.$$" && ${pkgs.coreutils}/bin/mv "$d/light-warm.$$" "$d/light-warm"; } 2>/dev/null || :
                    fi
                  else
                    # a stamp hit: no lock taken, one record so the hits can be counted against the warm-ups; in the
                    # background, so the command never waits on it or fails with it
                    PLATFORM_RECORD_SHIPPER=host PLATFORM_RECORD_SPOOL=${spool} ${lib.getExe record} lock lane=light class=devenv-warm-up-skipped wait_seconds=0 seconds=0 rc=0 >/dev/null 2>&1 &
                  fi ;;
              esac
            '')
          ];
          environment.sessionVariables.CARGO_BUILD_JOBS = cargoJobs;
          systemd.settings.Manager.DefaultEnvironment = "CARGO_BUILD_JOBS=${cargoJobs}";
          users.users.${dev.user}.extraGroups = lib.mkForce [ ];
          security.sudo.enable = false;
        }
      )
    ];

    assertions = [
      {
        assertion = lib.all (i: !lib.elem "id_ed25519" i.credentials && i.egress.github.repos != [ ]) (
          lib.attrValues (
            lib.getAttrs (lib.intersectLists slotNames (lib.attrNames dev.instances)) dev.instances
          )
        );
        message = "homelab.execPool: a slot reaches GitHub through the host's proxy (repos), never with the host user's SSH key (slot.credentials).";
      }
      {
        assertion = dev.records != null;
        message = "homelab.execPool: a slot records with services.devEnvironments.records.recorder, but services.devEnvironments.records is null.";
      }
      {
        assertion = cfg.ownRefsOnly -> lib.elem "runner" cfg.roles;
        message = "homelab.execPool.ownRefsOnly: a slot's task is read from its runner's manifest, and this host has no runner role.";
      }
      {
        assertion =
          cfg.slots == 0 || (cfg.repos != [ ] && config.services.prometheus.exporters.node.enable);
        message = "homelab.execPool: exec-pool-slot-probe lists a repository of homelab.execPool.repos through each slot's GitHub proxy and writes node-exporter's textfile directory: set repos and import modules/homelab/monitoring/node-exporter.nix.";
      }
      {
        assertion =
          lib.all
            (
              n:
              lib.any (
                p: lib.getName p == "pi-offload"
              ) config.containers.${n}.config.home-manager.users.${dev.user}.home.packages
            )
            (
              lib.filter (
                n:
                dev.instances ? ${n} && lib.elem "pi" dev.instances.${n}.headlessAgents && config.containers ? ${n}
              ) slotNames
            );
        message = "homelab.execPool: a slot offering pi runs a task's check through pi-offload, which is not in its guest's packages.";
      }
      {
        assertion = collisions == [ ];
        message = "homelab.execPool: ${lib.concatStringsSep ", " collisions} is a pool slot's name, also declared in services.devEnvironments.instances or retired.";
      }
    ];
  };
}
