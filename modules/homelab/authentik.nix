# Authentik on this host, from pkgs/authentik, nixpkgs' package carried at 2026.5.10 (unit layout after nix-community/authentik-nix's module.nix): Caddy
# (edge.nix) reaches the server and its embedded outpost on loopback; its database and role are in the host's
# PostgreSQL (postgresql.nix), by peer over the socket. The units start only on a restored database: an empty one
# would come up as a fresh install with an open akadmin setup flow. Restore: pg_restore of a latest.dump (here or
# lenovo's authentik-offhost copy) into an empty authentik database, as the authentik role.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  pkg = pkgs.authentik;
  # the carried copy's version; nixpkgs' own package at or past its fix level fails the build here (ADR 0103)
  version = "2026.5.10";
  nixpkgsVersion =
    (pkgs.callPackage "${pkgs.path}/pkgs/by-name/au/authentik/package.nix" { }).version;
  nixpkgsCaughtUp =
    lib.versionAtLeast nixpkgsVersion "2026.8.7"
    || (
      lib.versions.majorMinor nixpkgsVersion == "2026.5" && lib.versionAtLeast nixpkgsVersion version
    );
  py = builtins.head pkg.worker.buildInputs;
  # Blueprint cleanup must not delete consumed task parents before their first log insert.
  django = py.pkgs.authentik-django.overridePythonAttrs (old: {
    patches = (old.patches or [ ]) ++ [ ./authentik/retain-blueprint-task-history.patch ];
  });
  pyEnv = py.withPackages (_: [ django ]);
  postgres = config.services.postgresql.package;
  fw = config.networking.firewall;
  state = "/var/lib/authentik";
  backups = "/var/lib/authentik-backup";
  pullKey = "restrict,from=\"${config.sam.fleet.hosts.lenovo-21CB001PMX.address}\",command=\"cat ${backups}/latest.dump\" ${config.programs.ssh.knownHosts.lenovo-21CB001PMX.publicKey}";
  blueprints = pkgs.runCommand "authentik-blueprints" { } "cp -rL ${joinedBlueprints} $out";
  joinedBlueprints = pkgs.symlinkJoin {
    name = "authentik-blueprints";
    paths = [
      "${django}/blueprints"
      ownBlueprints
    ];
  };
  assistantSopsFile = ../../secrets/homelab/assistant.yaml;
  assistantReady = builtins.pathExists assistantSopsFile;
  googleKeys = [
    "google_oauth_client_id"
    "google_oauth_client_secret"
  ];
  sopsText = builtins.readFile sopsFile;
  googleReady = lib.all (k: lib.hasInfix "\n    ${k}: ENC[" sopsText) googleKeys;
  ownBlueprints = builtins.path {
    name = "blueprints";
    path = ./authentik/blueprints;
    filter =
      path: _:
      (assistantReady || path != toString ./authentik/blueprints/custom/open-webui.yaml)
      && (googleReady || path != toString ./authentik/blueprints/custom/google.yaml);
  };
  settings = {
    postgresql = {
      host = "/run/postgresql";
      name = "authentik";
      user = "authentik";
    };
    # 2026.5 defaults to [::], every interface
    listen = {
      http = [ "127.0.0.1:${toString config.homelab.authentik.port}" ];
      https = [ "127.0.0.1:9443" ];
      metrics = [ "127.0.0.1:9300" ];
    };
    blueprints_dir = "${blueprints}";
    storage.file.path = state;
    cert_discovery_dir = "${state}/certs";
    error_reporting.enabled = false;
    disable_update_check = true;
    disable_startup_analytics = true;
    events.context_processors = {
      geoip = "";
      asn = "";
    };
    log_level = "info";
  };
  sopsFile = ../../secrets/homelab/authentik.yaml;
  envNames = {
    AUTHENTIK_SECRET_KEY = "authentik/secret_key";
    # the grafana blueprint reads these two by name (!Env); an unset one renders empty and blanks Grafana's client
    GF_AUTH_GENERIC_OAUTH_CLIENT_ID = "authentik/grafana_oidc_client_id";
    GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET = "authentik/grafana_oidc_client_secret";
  }
  // lib.optionalAttrs assistantReady {
    OPEN_WEBUI_OAUTH_CLIENT_SECRET = "authentik/open_webui_oidc_client_secret";
  }
  // lib.optionalAttrs googleReady {
    GOOGLE_OAUTH_CLIENT_ID = "authentik/google_oauth_client_id";
    GOOGLE_OAUTH_CLIENT_SECRET = "authentik/google_oauth_client_secret";
  };
  secretSources = {
    "authentik/open_webui_oidc_client_secret" = {
      sopsFile = assistantSopsFile;
      key = "oidc_client_secret";
    };
  };
  # exit 1 (skipped, not failed) unless the database holds users: a deploy before the restore stays green
  restored = pkgs.writeShellScript "authentik-restored" ''
    n=$(${postgres}/bin/psql -h /run/postgresql -d authentik -tAc 'SELECT count(*) FROM authentik_core_user' 2>/dev/null) || exit 1
    [[ $n =~ ^[0-9]+$ && $n -gt 0 ]] || exit 1
  '';
  unit = extra: {
    # the target: postgresql.service is up before its ensureUsers setup has run
    after = [ "postgresql.target" ];
    requires = [ "postgresql.target" ];
    path = [ pyEnv ];
    environment = {
      TZ = "UTC";
      PYTHONPATH = "${pyEnv}/${py.sitePackages}";
    };
    serviceConfig = {
      User = "authentik";
      Group = "authentik";
      EnvironmentFile = config.sops.templates."authentik.env".path;
      ExecCondition = "${restored}";
      # the Go server and Python read ./authentik/lib/default.yml, gunicorn ./lifecycle/gunicorn.conf.py
      WorkingDirectory = "${django}";
      StateDirectory = "authentik";
      StateDirectoryMode = "0750";
      UMask = "0027";
      ProtectSystem = "strict";
      ProtectHome = true;
      # the server and the worker each bind $TMPDIR/authentik.sock: a shared /tmp would collide
      PrivateTmp = true;
      NoNewPrivileges = true;
      CapabilityBoundingSet = "";
      MemorySwapMax = 0;
      # below the environment pool's guests: a dev environment goes before sign-in does
      OOMScoreAdjust = -300;
    }
    // extra;
  };
  # the dir the prometheus client shares between processes, per unit under its runtime dir
  promDir = name: {
    environment.PROMETHEUS_MULTIPROC_DIR = "/run/${name}/prometheus";
    serviceConfig = {
      RuntimeDirectory = [
        name
        "${name}/prometheus"
      ];
      RuntimeDirectoryMode = "0750";
    };
  };
  backup = pkgs.writeShellScript "pg-backup" ''
    set -euo pipefail
    dir=$1 db=$2 table=$3
    out=$dir/$db-$(date +%Y%m%d-%H%M%S).dump
    trap 'rm -f "$out.partial"' EXIT
    pg_dump -h /run/postgresql -Fc -f "$out.partial" "$db"
    toc=$(pg_restore --list "$out.partial")
    if ! grep -Eq "^[0-9]+; [0-9]+ [0-9]+ TABLE DATA [^ ]+ $table " <<<"$toc"; then
      echo "refusing to rotate: the dump has no $table table (an empty or unrestored database); every kept dump stays" >&2
      exit 1
    fi
    size=$(stat -c %s "$out.partial")
    newest=$(ls -1t "$dir/$db"-*.dump 2>/dev/null | head -n 1 || true)
    if [[ -n $newest ]]; then
      prev=$(stat -c %s "$newest")
      if ((size * 2 < prev)); then
        echo "refusing to rotate: the dump ($size bytes) is under half of $newest; every kept dump stays. A real shrink: move the kept dumps out of $dir, then start this unit again" >&2
        exit 1
      fi
    fi
    mv "$out.partial" "$out"
    ln -sfn "$out" "$dir/.latest.new"
    mv -T "$dir/.latest.new" "$dir/latest.dump"
    ls -1t "$dir/$db"-*.dump | tail -n +8 | xargs -r rm -f
  '';
  # `sudo ak shell [-c CODE]`: upstream's lifecycle/ak (bin/ak re-splits its arguments) as the server unit runs,
  # with its user, environment and sandbox; systemd reads the env file, so no secret passes argv or the store
  ak =
    let
      server = config.systemd.services.authentik;
      props = lib.getAttrs [
        "EnvironmentFile"
        "WorkingDirectory"
        "StateDirectory"
        "StateDirectoryMode"
        "UMask"
        "ProtectSystem"
        "ProtectHome"
        "PrivateTmp"
        "NoNewPrivileges"
        "CapabilityBoundingSet"
      ] server.serviceConfig;
      # the live server's multiproc dir would collect a dead shell's metrics; lifecycle/ak picks one in the private /tmp
      env = removeAttrs server.environment [ "PROMETHEUS_MULTIPROC_DIR" ];
      arg =
        flag: n: v:
        "${flag} ${lib.escapeShellArg "${n}=${toString v}"}";
    in
    pkgs.writeShellScriptBin "ak" ''
      exec ${lib.getExe' config.systemd.package "systemd-run"} --quiet --collect --wait --pty --pipe \
        --uid=${server.serviceConfig.User} --gid=${server.serviceConfig.Group} -p MemoryMax=1G \
        ${lib.concatMapAttrsStringSep " " (arg "-p") props} \
        ${lib.concatMapAttrsStringSep " " (arg "-E") env} \
        ${pkgs.bash}/bin/bash ${django}/lifecycle/ak "$@"
    '';
in
{
  imports = [
    ./postgresql.nix
    ./backup-metrics.nix
  ];

  options.homelab.authentik.port = lib.mkOption {
    type = lib.types.port;
    default = 9000;
    readOnly = true;
    description = "The loopback port of the server and its embedded outpost, which Caddy (edge.nix) proxies to.";
  };

  config = {
    homelab.backupMetrics.jobs.authentik-backup = "archive_list";

    users = {
      users.authentik = {
        isSystemUser = true;
        group = "authentik";
      };
      groups.authentik = { };
      groups.authentik-backup = { };
      users.backup-pull = {
        isSystemUser = true;
        group = "authentik-backup";
        shell = pkgs.bash;
        openssh.authorizedKeys.keys = [ pullKey ];
      };
    };
    # AllowUsers is a list the other modules extend; without this sshd refuses the pull
    services.openssh.settings.AllowUsers = [ "backup-pull" ];

    environment.etc."authentik/config.yml".text = builtins.toJSON settings;
    environment.systemPackages = [ ak ];

    sops.secrets = lib.mapAttrs' (
      _: key: lib.nameValuePair key (secretSources.${key} or { inherit sopsFile; })
    ) envNames;
    sops.templates."authentik.env" = {
      content = lib.concatStrings (
        lib.mapAttrsToList (var: key: "${var}=${config.sops.placeholder.${key}}\n") envNames
      );
      restartUnits = [
        "authentik.service"
        "authentik-worker.service"
      ];
    };

    services.postgresql = {
      ensureDatabases = [ "authentik" ];
      ensureUsers = [
        {
          name = "authentik";
          ensureDBOwnership = true;
        }
      ];
    };

    systemd = {
      tmpfiles.rules = [
        "d ${state}/certs 0750 authentik authentik -"
        "d ${backups} 0750 postgres authentik-backup -"
      ];
      services = {
        authentik-migrate =
          lib.recursiveUpdate
            (unit {
              Type = "oneshot";
              RemainAfterExit = true;
              MemoryMax = "1G";
            })
            {
              description = "Authentik database migrations";
              before = [
                "authentik-worker.service"
                "authentik.service"
              ];
              serviceConfig.ExecStart = "${pyEnv}/bin/python -m lifecycle.migrate";
            };

        authentik-worker =
          lib.recursiveUpdate
            (lib.recursiveUpdate (unit {
              Restart = "on-failure";
              RestartSec = 5;
              MemoryMax = "768M";
            }) (promDir "authentik-worker"))
            {
              description = "Authentik worker";
              restartTriggers = [ config.environment.etc."authentik/config.yml".source ];
              wantedBy = [ "multi-user.target" ];
              after = [ "authentik-migrate.service" ];
              requires = [ "authentik-migrate.service" ];
              # its own listeners beside the server's; the embedded interpreter imports prometheus_client
              environment = {
                AUTHENTIK_LISTEN__HTTP = "127.0.0.1:9001";
                AUTHENTIK_LISTEN__METRICS = "127.0.0.1:9301";
              };
              serviceConfig.ExecStart = "${pkg.worker}/bin/authentik worker";
            };

        authentik =
          lib.recursiveUpdate
            (lib.recursiveUpdate (unit {
              Restart = "on-failure";
              RestartSec = 5;
              MemoryMax = "1536M";
            }) (promDir "authentik"))
            {
              description = "Authentik server and embedded outpost";
              restartTriggers = [ config.environment.etc."authentik/config.yml".source ];
              wantedBy = [ "multi-user.target" ];
              after = [
                "authentik-migrate.service"
                "authentik-worker.service"
              ];
              requires = [ "authentik-migrate.service" ];
              serviceConfig.ExecStart = "${pkg.proxy}/bin/authentik-server";
            };

        # Nightly dump: pg_restore must read it before it replaces `latest`; lenovo pulls `latest` (authentik-offhost.nix).
        authentik-backup = {
          description = "Dump Authentik's database";
          after = [ "postgresql.target" ];
          requires = [ "postgresql.target" ];
          path = [ postgres ];
          serviceConfig = {
            Type = "oneshot";
            User = "postgres";
            Group = "authentik-backup";
            UMask = "0027";
            ReadWritePaths = [ backups ];
            ProtectSystem = "strict";
            PrivateTmp = true;
            ExecStart = "${backup} ${backups} authentik authentik_core_user";
          };
        };

        authentik-state-read = {
          description = "Read Authentik's live state into the journal, read-only";
          after = [
            "postgresql.target"
            "authentik-migrate.service"
          ];
          requires = [ "postgresql.target" ];
          environment = {
            TZ = "UTC";
            PGOPTIONS = "-c default_transaction_read_only=on";
            AUTHENTIK_LOG_LEVEL = "warning";
            PYTHONDONTWRITEBYTECODE = "1";
          };
          serviceConfig = {
            Type = "oneshot";
            User = "authentik";
            Group = "authentik";
            EnvironmentFile = config.sops.templates."authentik.env".path;
            WorkingDirectory = "${django}";
            ExecStart = "${pyEnv}/bin/python -I ${../../scripts/authentik-state-read.py}";
            UMask = "0077";
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateDevices = true;
            PrivateNetwork = true;
            IPAddressDeny = "any";
            RestrictAddressFamilies = [ "AF_UNIX" ];
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
            ProtectKernelTunables = true;
            ProtectKernelModules = true;
            ProtectKernelLogs = true;
            ProtectControlGroups = true;
            ProtectClock = true;
            ProtectHostname = true;
            ProtectProc = "invisible";
            RestrictNamespaces = true;
            RestrictRealtime = true;
            RestrictSUIDSGID = true;
            LockPersonality = true;
            SystemCallArchitectures = "native";
            SystemCallFilter = [
              "@system-service"
              "~@privileged"
            ];
            MemoryMax = "512M";
            MemorySwapMax = 0;
          };
        };
      };
      timers.authentik-backup = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "*-*-* 03:00:00";
          Persistent = true;
        };
      };
    };

    system.checks = [
      # info-level SC2012 (the two ls -1t) is the only finding below warning
      (pkgs.runCommand "authentik-backup-script-check" { nativeBuildInputs = [ pkgs.shellcheck ]; } ''
        shellcheck --severity=warning ${backup}
        mkdir bin
        printf '#!%s\ncp "$FIXTURE" "$5"\n' ${pkgs.runtimeShell} > bin/pg_dump
        printf '#!%s\ncat "$2"\n' ${pkgs.runtimeShell} > bin/pg_restore
        chmod +x bin/*
        export PATH=$PWD/bin:$PATH
        { echo '3812; 0 16412 TABLE DATA public authentik_core_user authentik'; printf '%4096s\n' ""; } > good
        echo '1; 2615 2200 SCHEMA - public pg_database_owner' > empty
        echo '3812; 0 16412 TABLE DATA public authentik_core_user authentik' > shrunk
        seed() {
          rm -rf b && mkdir b
          for i in 1 2 3 4 5 6 7 8; do
            cp good b/authentik-2026010$i-030000.dump
            touch -d 2026-01-0$i b/authentik-2026010$i-030000.dump
          done
          ln -s "$PWD/b/authentik-20260108-030000.dump" b/latest.dump
        }
        run() { FIXTURE=$1 ${backup} "$PWD/b" authentik authentik_core_user; }
        kept() {
          [[ $(ls b) == "$(printf 'authentik-2026010%s-030000.dump\n' "$@"; echo latest.dump)" ]] &&
            [[ $(readlink b/latest.dump) == "$PWD/b/authentik-20260108-030000.dump" ]]
        }
        for f in empty shrunk; do
          seed
          if run $f; then echo "rotated past the $f dump" >&2; exit 1; fi
          kept 1 2 3 4 5 6 7 8 || { echo "a refused $f dump changed the kept dumps" >&2; ls -l b >&2; exit 1; }
        done
        seed
        rm b/authentik-20260108-030000.dump
        if run shrunk; then echo "rotated past the shrunk dump behind a dangling latest.dump" >&2; exit 1; fi
        kept 1 2 3 4 5 6 7
        seed
        run good
        [[ $(ls b/authentik-*.dump | wc -l) == 7 && ! -e b/authentik-20260101-030000.dump ]]
        new=$(readlink b/latest.dump)
        [[ $new != */authentik-2026010?-030000.dump ]]
        cmp good "$new"
        rm -rf b && mkdir b
        if run empty; then echo "kept the empty dump of a first run" >&2; exit 1; fi
        [[ -z $(ls -A b) ]]
        run shrunk
        [[ $(readlink b/latest.dump) == */authentik-*.dump ]]
        touch $out
      '')
      # the worker applies blueprints only after the deploy; Authentik's own parser on the directory it is given, no database
      (pkgs.runCommand "authentik-blueprints-check" { nativeBuildInputs = [ pkgs.ruff ]; } ''
        ruff check --isolated --no-cache --select F ${./authentik/check-blueprints.py}
        HOME=$TMPDIR AUTHENTIK_LOG_LEVEL=warning ${pyEnv}/bin/python -I ${./authentik/check-blueprints.py} ${blueprints}
        touch $out
      '')
    ];

    assertions = [
      {
        # the restore path: a backup that no timer starts, or a pull key another module widens, fails only when it is needed
        assertion =
          lib.elem "timers.target" config.systemd.timers.authentik-backup.wantedBy
          && lib.elem postgres config.systemd.services.authentik-backup.path
          && config.users.users.backup-pull.openssh.authorizedKeys.keys == [ pullKey ]
          && config.users.users.backup-pull.openssh.authorizedKeys.keyFiles == [ ]
          && lib.elem "backup-pull" config.services.openssh.settings.AllowUsers;
        message = "modules/homelab/authentik.nix: authentik-backup must be started by its timer with PostgreSQL on its path, and backup-pull must hold only lenovo's restricted key (from=, command=cat latest.dump) and be in AllowUsers.";
      }
      {
        assertion = pkg.version == version;
        message = "modules/homelab/authentik.nix: pkgs.authentik is ${pkg.version}, the module and the cut-over notes are for ${version}. Bump `version` on purpose, after reading the release notes.";
      }
      {
        assertion = !nixpkgsCaughtUp;
        message = "modules/homelab/authentik.nix: nixpkgs now carries authentik ${nixpkgsVersion}, at or past the fix level of the carried ${version} (2026.8.7, or ${version} in 2026.5). Delete pkgs/authentik and its line in flake-modules/overlays.nix, this assertion and nixpkgsVersion, set `version` to ${nixpkgsVersion}, and run the authentik-restore-rehearsal from ${version} (ADR 0103).";
      }
      {
        assertion = lib.all (l: lib.hasPrefix "127.0.0.1:" l) (
          settings.listen.http
          ++ settings.listen.https
          ++ settings.listen.metrics
          ++ (with config.systemd.services.authentik-worker.environment; [
            AUTHENTIK_LISTEN__HTTP
            AUTHENTIK_LISTEN__METRICS
          ])
        );
        message = "modules/homelab/authentik.nix: every Authentik listener stays on loopback; Caddy is the way in.";
      }
      {
        assertion = lib.all (i: i == "lo") fw.trustedInterfaces;
        message = "modules/homelab/authentik.nix: a trusted interface other than loopback reaches every port on this host.";
      }
      {
        assertion = lib.all (u: config.systemd.services.${u}.serviceConfig ? MemoryMax) [
          "authentik"
          "authentik-worker"
          "authentik-migrate"
        ];
        message = "modules/homelab/authentik.nix: every Authentik unit carries a MemoryMax.";
      }
      {
        assertion =
          lib.all
            (
              u:
              lib.elem config.environment.etc."authentik/config.yml".source
                config.systemd.services.${u}.restartTriggers
            )
            [
              "authentik"
              "authentik-worker"
            ];
        message = "modules/homelab/authentik.nix: the server and the worker read /etc/authentik/config.yml once at start, so a change to it (blueprints_dir included) must restart both.";
      }
    ];
  };
}
