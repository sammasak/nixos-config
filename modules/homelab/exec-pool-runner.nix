{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.execPool;
  dev = config.services.devEnvironments;
  guestHome = config.users.users.${dev.user}.home or "/home/${dev.user}";
  routeVars = lib.concatMap (e: lib.attrNames e.guest.env) (lib.attrValues dev.egress);
  agentEnv =
    lib.foldl' (
      env: n:
      env
      // lib.filterAttrs (k: _: lib.elem k routeVars) config.containers.${n}.config.environment.variables
    ) { } slotNames
    // {
      PATH = "/run/wrappers/bin:/etc/profiles/per-user/${dev.user}/bin:/run/current-system/sw/bin";
    };
  pkg = pkgs.callPackage ../../pkgs/exec-pool/package.nix { };
  exe = "${pkg}/bin/exec-pool-runner";
  offered = lib.unique (lib.concatLists (lib.attrValues cfg.slotAgents));
  marked = lib.filterAttrs (a: _: lib.elem a offered) cfg.agentMarkers;
  run = pkgs.writeShellApplication {
    name = "exec-pool-runner-run";
    runtimeInputs = [ pkgs.jq ];
    text =
      lib.concatStrings (
        lib.mapAttrsToList (a: f: ''
          if [[ ! -e ${f} ]]; then
            EXEC_POOL_SLOT=$(jq -c '.agents -= ["${a}"]' <<<"$EXEC_POOL_SLOT")
            echo "${a} is not offered: ${f} is absent" >&2
          fi
        '') marked
      )
      + ''
        export EXEC_POOL_SLOT
        exec ${exe} run
      '';
  };
  slotNames = map (n: "pool${toString n}") (lib.range 1 cfg.slots);
  execDir = "/var/lib/exec-pool-exec";
  execTimeout = "infinity";
  leaseSecs = 300;
  inherit (cfg) drainSecs;
  claimSecs = drainSecs + 300;
  lightSlots = lib.drop (cfg.slots - cfg.light.slots) slotNames;
  slot =
    n:
    builtins.toJSON (
      {
        schema_version = 1;
        host = config.networking.hostName;
        id = n;
        state = "idle";
        capabilities = cfg.capabilities ++ [ "host-${lib.toLower config.networking.hostName}" ];
        agents = cfg.slotAgents.${n};
      }
      // lib.optionalAttrs (cfg.light.reservedFor != null && lib.elem n lightSlots) {
        reserved = cfg.light.reservedFor;
      }
    );
  arm =
    n:
    let
      c = config.containers.${n}.config.sam.claude;
    in
    builtins.toJSON {
      variant = if c.autoCompactWindow == null then "default" else toString c.autoCompactWindow;
      shunt = if c.bulkReader.enable then "on" else "off";
    };
  remote = cfg.queueListener != null;
  listener = config.sam.fleet.listeners.${cfg.queueListener};
  db =
    if remote then
      "host=${
        config.sam.fleet.hosts.${listener.host}.address
      } port=${toString listener.port} dbname=exec_pool user=exec_pool_runner"
    else
      "host=/run/postgresql dbname=exec_pool user=exec_pool";
  offTimer = "${lib.head (lib.splitString "-" config.networking.hostName)}-scheduled-shutdown.timer";
  powersOff = config.systemd.timers ? ${lib.removeSuffix ".timer" offTimer};
  window = lib.optionalAttrs (cfg.claimWindow != null) {
    exec-pool-claims-open = cfg.claimWindow.start;
    exec-pool-claims-close = cfg.claimWindow.end;
  };
  units = lib.concatMap (n: [
    "exec-pool-exec@${n}.service"
    "dev-env-reset@${n}.service"
  ]) slotNames;
  resets = map (n: "dev-env-reset@${n}.service") slotNames;
  drain = pkgs.writeShellApplication {
    name = "exec-pool-drain";
    runtimeInputs = [
      pkgs.coreutils
      config.systemd.package
    ];
    text = ''
      marker=/run/exec-pool-runner/drain
      case "''${1:-}" in
        on)
          umask 022
          mkdir -p "''${marker%/*}"
          echo "$(($(date +%s) + ''${2:-7200}))" >"$marker.tmp"
          mv "$marker.tmp" "$marker"
          ;;
        off) rm -f "$marker" ;;
        wait)
          sleep 15
          exec ${exe} drain-wait "''${marker%/*}" "''${2:-900}" "''${3:-60}"
          ;;
        *)
          echo "usage: exec-pool-drain on [SECS] | off | wait [SECS [ONE_SHOT_SECS]]" >&2
          exit 2
          ;;
      esac
    '';
  };
in
{

  imports = [
    ./exec-pool-options.nix
    ./exec-pool-legacy-sessions.nix
  ];

  config = lib.mkIf (cfg.enable && lib.elem "runner" cfg.roles) {
    environment.systemPackages = [ drain ];

    systemd.services = {
      "exec-pool-exec@" = {
        description = "Run the execution pool attempt handed to slot %i";
        restartIfChanged = false;
        startLimitIntervalSec = 0;
        path = [ config.systemd.package ];
        environment = {
          EXEC_POOL_RUNTIME = "/run/exec-pool-runner/%i";
          EXEC_POOL_EXEC_DIR = execDir;
          EXEC_POOL_TIMEOUT_SECS = toString cfg.timeoutSecs;
          EXEC_POOL_GUEST_USER = config.services.devEnvironments.user;
          EXEC_POOL_GIT = lib.getExe pkgs.git;
          EXEC_POOL_ENV = "${pkgs.coreutils}/bin/env";
          EXEC_POOL_MKDIR = "${pkgs.coreutils}/bin/mkdir";
          EXEC_POOL_CP = "${pkgs.coreutils}/bin/cp";
          EXEC_POOL_FIND = "${pkgs.findutils}/bin/find";
          EXEC_POOL_INSTALL = "${pkgs.coreutils}/bin/install";
          EXEC_POOL_CAT = "${pkgs.coreutils}/bin/cat";
          EXEC_POOL_CODEX_STATE = "${pkg}/libexec/exec-pool-codex-state";
          EXEC_POOL_DTACH = "${pkgs.dtach}/bin/dtach";
          EXEC_POOL_HERDR = lib.mkIf (cfg.sessionSurface == "pane") (
            builtins.toJSON [
              "${pkgs.util-linux}/bin/setpriv"
              "--reuid=${dev.user}"
              "--regid=${config.users.users.${dev.user}.group}"
              "--init-groups"
              "--"
              "${pkgs.coreutils}/bin/env"
              "-i"
              "HOME=${guestHome}"
              "XDG_RUNTIME_DIR=/run/user/${toString dev.uid}"
              (lib.getExe pkgs.herdr)
            ]
          );
          EXEC_POOL_ATTACH = "/run/current-system/sw/bin/${dev.unitPrefix}-%i turn";
          EXEC_POOL_SESSIONS = "${dev.stateDir}/.sessions";
          EXEC_POOL_GUEST_HOME = guestHome;
          EXEC_POOL_SLOT_HOME = "${dev.stateDir}/%i/home";
          EXEC_POOL_AGENT_ENV = builtins.toJSON agentEnv;
          EXEC_POOL_PI_GUARD = builtins.toJSON cfg.piGuardPaths;
          EXEC_POOL_GIT_NAME = config.sam.userConfig.git.userName;
          EXEC_POOL_GIT_EMAIL = config.sam.userConfig.git.email;
          EXEC_POOL_TEXTFILE = "/run/node-exporter-textfile";
          EXEC_POOL_SLOT_CGROUP = "/environments.slice/container@%i.service";
        }
        // lib.optionalAttrs (powersOff || window != { }) {
          EXEC_POOL_DRAIN_SECS = toString drainSecs;
        };
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${exe} exec %i";
          StateDirectory = "exec-pool-exec";
          StateDirectoryMode = "0755";
          TimeoutStartSec = execTimeout;
        };
      };
    }
    // lib.listToAttrs (
      map (
        n:
        lib.nameValuePair "exec-pool-runner-${n}" {
          description = "Execution pool runner for slot ${n}";
          wantedBy = [ "multi-user.target" ];
          wants = [ "container@${n}.service" ] ++ lib.optional remote "network-online.target";
          requires = lib.optional (!remote) "exec-pool-migrate.service";
          after = [
            "container@${n}.service"
          ]
          ++ (
            if remote then
              [ "network-online.target" ]
            else
              [
                "postgresql.target"
                "exec-pool-migrate.service"
              ]
          );
          path = [ config.systemd.package ];
          environment = {
            EXEC_POOL_DB = db;
            EXEC_POOL_SLOT = slot n;
            EXEC_POOL_ARM = arm n;
            EXEC_POOL_LEASE_SECS = toString leaseSecs;
            EXEC_POOL_IDLE_GRACE_SECS = toString cfg.idleGraceSecs;
            EXEC_POOL_IDLE_GRACE_BUSY_SECS = toString cfg.idleGraceBusySecs;
            EXEC_POOL_RUNTIME = "/run/exec-pool-runner/${n}";
            EXEC_POOL_EXEC_DIR = execDir;
            EXEC_POOL_STATE = "/var/lib/exec-pool-runner";
          }
          // lib.optionalAttrs (powersOff || window != { }) {
            EXEC_POOL_OFF_TIMER = if powersOff then offTimer else "exec-pool-claims-close.timer";
            EXEC_POOL_CLAIM_SECS = toString claimSecs;
            EXEC_POOL_DRAIN_SECS = toString drainSecs;
          }
          // lib.optionalAttrs (window != { }) {
            EXEC_POOL_OPEN_TIMER = "exec-pool-claims-open.timer";
          };
          serviceConfig = {
            ExecStart = if marked == { } then "${exe} run" else lib.getExe run;
            User = "exec_pool";
            Group = "exec_pool";
            Restart = "always";
            RestartSec = 30;
            RuntimeDirectory = "exec-pool-runner/${n}";
            RuntimeDirectoryPreserve = "yes";
            StateDirectory = "exec-pool-runner";
            MemoryMax = "256M";
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateNetwork = !remote;
            RestrictAddressFamilies = [ "AF_UNIX" ] ++ lib.optional remote "AF_INET";
            NoNewPrivileges = true;
          }
          // lib.optionalAttrs remote {
            LoadCredential = [ "db-password:${config.sops.secrets.exec_pool_runner_password.path}" ];
          };
        }
      ) slotNames
    )
    // lib.mapAttrs (n: _: {
      description = "Mark the execution pool's claim window ${
        if n == "exec-pool-claims-open" then "opening" else "closing"
      }; the runners read its timer";
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.coreutils}/bin/true";
      };
    }) window;

    users.users.exec_pool = lib.mkIf remote {
      isSystemUser = true;
      group = "exec_pool";
    };
    users.groups.exec_pool = lib.mkIf remote { };
    sops.secrets.exec_pool_runner_password = lib.mkIf remote {
      sopsFile = ../../secrets/homelab/exec-pool-runner.yaml;
      mode = "0400";
    };
    sops.secrets.${config.sam.workers.piGatewayKey} =
      lib.mkIf (lib.elem "pi" offered && !config.sam.profile.pi)
        {
          sopsFile = config.sam.workers.piGatewayKeyFile;
          mode = "0400";
          restartUnits = [ "dev-env-egress.service" ];
        };

    systemd = {
      timers = lib.mapAttrs (_: at: {
        wantedBy = [ "timers.target" ];
        timerConfig.OnCalendar = "*-*-* ${at}:00";
      }) window;
      tmpfiles.rules = [
        "e ${execDir} - - - 30d"
        "x ${execDir}/*/*/native-state/body - - - -"
      ];
    };

    security.polkit.extraConfig = ''
      polkit.addRule(function (action, subject) {
        var units = ${builtins.toJSON units};
        var resets = ${builtins.toJSON resets};
        if (action.id == "org.freedesktop.systemd1.manage-units" && subject.user == "exec_pool" &&
            ((action.lookup("verb") == "start" && units.indexOf(action.lookup("unit")) >= 0) ||
             (action.lookup("verb") == "reset-failed" && resets.indexOf(action.lookup("unit")) >= 0))) {
          return polkit.Result.YES;
        }
      });
    '';

    assertions = [
      {
        assertion =
          !remote
          || (
            config.sam.fleet.listeners ? ${cfg.queueListener}
            && listener.host != config.networking.hostName
            && lib.elem config.networking.hostName listener.from
          );
        message = "homelab.execPool.queueListener: ${toString cfg.queueListener} must be a sam.fleet listener on another host whose `from` names ${config.networking.hostName}.";
      }
    ];
  };
}
