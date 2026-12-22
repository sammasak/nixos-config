{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  workers = acer.services.devEnvironments;
  slots = lib.attrNames (lib.filterAttrs (_: i: i.shell) workers.instances);
  headless = lib.attrNames (lib.filterAttrs (_: i: !i.shell) workers.instances);
  unit = acer.systemd.services.worker-task-pane or null;
  sc = unit.serviceConfig;
  timer = acer.systemd.timers.worker-task-pane or null;
  herdrConfig = acer.home-manager.users.${workers.user}.xdg.configFile."herdr/config.toml".text;
  expect = name: ok: lib.assertMsg ok "worker-task-pane: ${name}";
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      pane = lib.getExe (pkgs.callPackage ../pkgs/worker-task-pane/package.nix { });
      dir = "/run/worker-task-pane";
      pre = lib.head (lib.toList sc.ExecStartPre);
      preArgs = lib.splitString " " pre;
      startArgs = lib.splitString " " sc.ExecStart;
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-task-pane =
          assert expect
            "acer has interactive slots (${toString slots}) and headless ones (${toString headless}), a worker-task-pane service and its minutely timer"
            (
              slots != [ ]
              && headless != [ ]
              && unit != null
              && timer != null
              && lib.elem "timers.target" timer.wantedBy
              && timer.timerConfig.OnCalendar == "minutely"
            );
          assert expect
            "collect runs as root but sandboxed (the ! prefix) over the shell slots alone; report runs as the Herdr owner with HOME for its socket"
            (
              sc.Type == "oneshot"
              && unit.script or "" == ""
              && sc.User == workers.user
              && sc.User == acer.sam.profile.username
              && unit.environment.HOME == workers.paths.home
              && lib.length (lib.toList sc.ExecStartPre) == 1
              && lib.hasPrefix "!${pane} collect " pre
              && lib.hasPrefix "${pane} report " sc.ExecStart
              && lib.all (s: lib.elem s preArgs && lib.elem s startArgs) slots
              && lib.all (s: !lib.elem s preArgs && !lib.elem s startArgs) headless
              && lib.elem workers.stateDir preArgs
              && lib.elem dir preArgs
              && lib.elem dir startArgs
              && lib.elem (lib.getExe pkgs.herdr) startArgs
            );
          assert expect
            "sandboxed: every hardening key the unit sets, only CAP_DAC_READ_SEARCH, a read-only system but its summary dir, no network, bounded; summaries readable by the Herdr owner's group alone"
            (
              removeAttrs sc [
                "Type"
                "User"
                "ExecStartPre"
                "ExecStart"
              ] == {
                Nice = 10;
                CapabilityBoundingSet = "CAP_DAC_READ_SEARCH";
                NoNewPrivileges = true;
                ProtectSystem = "strict";
                ReadWritePaths = [ dir ];
                PrivateTmp = true;
                PrivateDevices = true;
                PrivateNetwork = true;
                RestrictAddressFamilies = "AF_UNIX";
                ProtectKernelTunables = true;
                ProtectKernelModules = true;
                ProtectControlGroups = true;
                RestrictNamespaces = true;
                LockPersonality = true;
                MemoryMax = "64M";
                TimeoutStartSec = 50;
              }
              && lib.elem "d ${dir} 2750 root ${acer.users.users.${workers.user}.group} -" acer.systemd.tmpfiles.rules
            );
          assert expect "the Herdr sidebar renders the task tokens on the space and agent rows" (
            lib.all (t: lib.hasInfix ''"${t}"'' herdrConfig) [
              "$issue"
              "$handoff"
              "$task"
              "$branch"
              "$session"
            ]
          );
          pkgs.runCommand "worker-task-pane" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            python3 ${../scripts/test-worker-task-pane.py} ${pane} >&2
            echo "worker-task-pane: pass" > $out
          '';
      };
    };
}
