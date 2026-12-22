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
            "collect runs as root but sandboxed (the ! prefix), over the shell slots alone; report runs as the Herdr owner with HOME for its socket"
            (
              sc.Type == "oneshot"
              && unit.script or "" == ""
              && sc.User == workers.user
              && sc.User == acer.sam.profile.username
              && unit.environment.HOME == workers.paths.home
              &&
                lib.toList sc.ExecStartPre == [
                  "!${pane} collect ${workers.stateDir} ${dir} ${workers.paths.home} ${lib.escapeShellArgs slots}"
                ]
              &&
                sc.ExecStart
                == "${pane} report ${dir} ${workers.user} --herdr ${lib.getExe pkgs.herdr} --ttl-ms 180000 ${lib.escapeShellArgs slots}"
            );
          assert expect
            "sandboxed: only CAP_DAC_READ_SEARCH, no new privileges, a read-only system but its summary dir, no network, bounded"
            (
              sc.CapabilityBoundingSet == "CAP_DAC_READ_SEARCH"
              && sc.NoNewPrivileges
              && sc.ProtectSystem == "strict"
              && sc.ReadWritePaths == [ dir ]
              && sc.PrivateNetwork
              && sc.PrivateDevices
              && sc.RestrictAddressFamilies == "AF_UNIX"
              && sc.MemoryMax == "64M"
              && sc.TimeoutStartSec == 50
              && lib.elem "d ${dir} 0755 root root -" acer.systemd.tmpfiles.rules
            );
          assert expect "the Herdr sidebar renders the task tokens below the default space and agent rows" (
            lib.hasInfix ''rows = [["state_icon", "workspace"], ["branch", "git_status"], ["$issue", "$handoff"], ["$task"], ["$session"]]'' herdrConfig
            && lib.hasInfix ''rows = [["state_icon", "machine", "workspace", "tab"], ["agent"], ["$issue", "$handoff"], ["$branch"], ["$session"]]'' herdrConfig
          );
          pkgs.runCommand "worker-task-pane" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            python3 ${../scripts/test-worker-task-pane.py} ${pane} >&2
            echo "worker-task-pane: pass" > $out
          '';
      };
    };
}
