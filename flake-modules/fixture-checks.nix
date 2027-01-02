{
  config,
  lib,
  self,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  hm = c: c.home-manager.users.${c.sam.profile.username};
  discard = v: builtins.fromJSON (builtins.unsafeDiscardStringContext (builtins.toJSON v));

  shuntFacts =
    c:
    discard {
      flags = c.services.prometheus.exporters.node.extraFlags;
      tmpfiles = c.systemd.tmpfiles.rules;
      service = c.systemd.services.shunt-metrics.serviceConfig or null;
      environment = c.systemd.services.shunt-metrics.environment or null;
      timer = c.systemd.timers.shunt-metrics.timerConfig or null;
      failing = failing c;
      stateDir = c.services.devEnvironments.stateDir;
      guests = lib.mapAttrs (n: _: {
        exec = c.systemd.services."shunt-metrics-guest-${n}".serviceConfig.ExecStart or null;
        timer = c.systemd.timers."shunt-metrics-guest-${n}".timerConfig or null;
        declared = c.containers.${n}.config.sam.claude.bulkReader.enable;
        readHook = lib.any (e: e.matcher or "" == "Read") (
          (hm c.containers.${n}.config).programs.claude-code.settings.hooks.PreToolUse or [ ]
        );
      }) c.services.devEnvironments.instances;
    };
  shuntWiring =
    h:
    let
      c = hosts.${h}.config;
    in
    {
      host = h;
      imported = hosts.${h}.options ? homelab.shuntMetrics;
      enabled = c.homelab.shuntMetrics.enable or false;
      username = c.sam.profile.username;
      facts =
        if
          lib.elem h [
            "lenovo"
            "acer-swift"
            "msi-ms7758"
          ]
        then
          shuntFacts c
        else
          { };
      offDevTools = lib.optionals (h == "black-pi") (
        failing
          (hosts.black-pi.extendModules {
            modules = [
              ../modules/homelab/shunt-metrics.nix
              { homelab.shuntMetrics.enable = true; }
            ];
          }).config
      );
    };

  hmBackups =
    h:
    let
      c = hosts.${h}.config;
      x86 = hosts.${h}.pkgs.stdenv.hostPlatform.isx86_64;
      script = c.systemd.services.cleanup-hm-backups.script or null;
    in
    {
      host = h;
      inherit x86;
      text = if script == null then null else builtins.unsafeDiscardStringContext script;
      run = if x86 then script else null;
    };

  rgbOff =
    let
      c = hosts.asus-b460m.config;
    in
    {
      unit = builtins.unsafeDiscardStringContext c.systemd.units."rgb-off.service".text;
      stop = c.systemd.services.rgb-off.serviceConfig.ExecStop;
    };

  authentikAk =
    let
      c = hosts.acer-swift.config;
    in
    {
      ak = lib.findFirst (p: (p.name or "") == "ak") null c.environment.systemPackages;
      envKeys = builtins.attrNames c.systemd.services.authentik.environment;
      units = lib.genAttrs [ "authentik" "authentik-worker" ] (n: {
        runtimeDirectory = c.systemd.services.${n}.serviceConfig.RuntimeDirectory or null;
        multiprocDir = c.systemd.services.${n}.environment.PROMETHEUS_MULTIPROC_DIR or null;
      });
    };

  otelRelay =
    let
      c = hosts.lenovo.config;
      s = c.systemd.services.native-otel-relay.serviceConfig;
    in
    {
      execStart = s.ExecStart;
      execStartPre = s.ExecStartPre or null;
      loadCredential = s.LoadCredential;
      runtimeDirectory = s.RuntimeDirectory;
      authTemplate = c.sops.templates."native-otel-relay-auth.conf".content or null;
      authRestartUnits = c.sops.templates."native-otel-relay-auth.conf".restartUnits or null;
    };

  usagePages =
    let
      c = hosts.lenovo.config;
      u = hm c;
    in
    {
      inherit (u.home) homeDirectory;
      inherit (u.programs.claude-code.settings) statusLine;
      statuslineScript = "${u.home.file.".claude/statusline".source}";
      execStart = c.systemd.user.services.usage-reset-pages.serviceConfig.ExecStart;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      run =
        name: inputs': facts: command:
        pkgs.runCommand name {
          nativeBuildInputs = [ pkgs.python3 ] ++ inputs';
          facts = builtins.toJSON facts;
          passAsFile = [ "facts" ];
        } "${command}\ntouch $out\n";
      test = name: "python3 ${self}/scripts/test-${name}.py";
      textfilePython = lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { });
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (
        lib.mapAttrs' (
          h: _:
          lib.nameValuePair "hm-backups-${h}" (
            run "hm-backups-${h}" [ pkgs.bash ] (hmBackups h) "${test "hm-backups"} \"$factsPath\""
          )
        ) hosts
        // lib.mapAttrs' (
          h: _:
          lib.nameValuePair "shunt-metrics-${h}" (
            run "shunt-metrics-${h}" [ ] (shuntWiring h) "${test "shunt-metrics"} --wiring \"$factsPath\""
          )
        ) hosts
        // {
          prom-textfile-units =
            let
              units = lib.filterAttrs (
                n: _:
                builtins.match "(nav-metrics|shunt-metrics|adguard-textfile|shipping-metrics|backup-metrics|worker-snapshot-dev[0-9]+@).*" n
                != null
              ) hosts.lenovo.config.systemd.services;
              starts = lib.mapAttrs (
                _: u: lib.hasPrefix "${textfilePython} -I " (toString u.serviceConfig.ExecStart)
              ) units;
              hooks = hosts.lenovo.config.systemd.services.authentik-offhost.serviceConfig.ExecStartPost;
              record = lib.filter (lib.hasPrefix "-${pkgs.coreutils}/bin/timeout --kill-after=2s 10s ${textfilePython} -I ") hooks;
              wrong =
                lib.attrNames (lib.filterAttrs (_: ok: !ok) starts)
                ++ lib.optional (lib.length record != 1 || lib.length hooks != 1) "authentik-offhost's record hook";
            in
            assert lib.assertMsg
              (
                lib.all (n: units ? ${n}) [
                  "adguard-textfile"
                  "shipping-metrics"
                  "backup-metrics"
                ]
                && lib.length (lib.attrNames units) >= 10
                && wrong == [ ]
              )
              "prom-textfile-units: lenovo's ${toString (lib.attrNames units)} must run under the prom-textfile python, which has the module the scripts import; wrong: ${toString wrong}";
            pkgs.runCommand "prom-textfile-units" { } "touch $out";
          shunt-metrics = run "shunt-metrics" [ pkgs.ruff pkgs.mypy ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/shunt-metrics.py ${self}/scripts/test-shunt-metrics.py
            MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/shunt-metrics.py
            ${textfilePython} ${self}/scripts/test-shunt-metrics.py
          '';
          herdr-metrics = run "herdr-metrics" [ pkgs.ruff pkgs.mypy ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/herdr-metrics.py ${self}/scripts/test-herdr-metrics.py
            MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/herdr-metrics.py
            ${textfilePython} ${self}/scripts/test-herdr-metrics.py
          '';
          fork-metrics = run "fork-metrics" [ pkgs.ruff pkgs.mypy ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/fork-metrics.py ${self}/scripts/test-fork-metrics.py
            MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/fork-metrics.py
            ${textfilePython} ${self}/scripts/test-fork-metrics.py
          '';
          fork-sync = run "fork-sync" [ pkgs.ruff pkgs.mypy ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/fork-sync.py ${self}/scripts/test-fork-sync.py
            mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/fork-sync.py
            ${test "fork-sync"}
          '';
          worker-metrics = run "worker-metrics" [ pkgs.ruff pkgs.mypy pkgs.git ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/worker-metrics.py ${self}/scripts/test-worker-metrics.py
            MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/worker-metrics.py
            ${textfilePython} ${self}/scripts/test-worker-metrics.py
          '';
          usage-reset-pages = run "usage-reset-pages" [ pkgs.ruff pkgs.mypy ] usagePages ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/usage-reset-pages.py ${self}/scripts/test-usage-reset-pages.py
            MYPYPATH=${../pkgs/prom-textfile} mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/usage-reset-pages.py
            ${textfilePython} ${self}/scripts/test-usage-reset-pages.py "$factsPath"
          '';
          rotate-secret = run "rotate-secret" [ pkgs.ruff pkgs.mypy ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/rotate-secret.py ${self}/scripts/test-rotate-secret.py
            mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/rotate-secret.py
            ${test "rotate-secret"}
          '';
          prove-pr = run "prove-pr" [ pkgs.ruff pkgs.mypy pkgs.git pkgs.util-linux ] { } ''
            ruff check --isolated --no-cache --select E4,E7,E9,F,B ${self}/scripts/prove-pr.py ${self}/scripts/test-prove-pr.py
            mypy --strict --cache-dir="$TMPDIR/mypy" ${self}/scripts/prove-pr.py
            ${test "prove-pr"}
          '';
          rgb-off-asus-b460m = run "rgb-off-asus-b460m" [
            pkgs.bash
            pkgs.coreutils
          ] rgbOff "${test "rgb-off"} \"$factsPath\"";
          authentik-ak-acer-swift =
            run "authentik-ak-acer-swift" [ ] authentikAk
              "${test "authentik-ak"} \"$factsPath\"";
          native-otel-relay-lenovo =
            run "native-otel-relay-lenovo" [ ] otelRelay
              "${test "native-otel-relay"} ${pkgs.nginx}/bin/nginx \"$factsPath\"";
        }
      );
    };
}
