{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  slots = lib.attrNames (lib.filterAttrs (_: i: i.shell) cfg.instances);
  pane = lib.getExe (pkgs.callPackage ../../pkgs/worker-task-pane/package.nix { });
  dir = "/run/worker-task-pane";
  args = lib.escapeShellArgs slots;
in
{
  config = lib.mkIf (slots != [ ] && config.sam.profile.devTools) {
    systemd = {
      tmpfiles.rules = [ "d ${dir} 2750 root ${config.users.users.${cfg.user}.group} -" ];
      services.worker-task-pane = {
        description = "Each interactive worker slot's task on its pane in the owner's Herdr server";
        environment.HOME = cfg.paths.home;
        serviceConfig = {
          Type = "oneshot";
          User = cfg.user;
          ExecStartPre = "!${pane} collect ${cfg.stateDir} ${dir} ${cfg.paths.home} ${args}";
          ExecStart = "${pane} report ${dir} ${cfg.user} --herdr ${lib.getExe pkgs.herdr} --ttl-ms 180000 ${args}";
          TimeoutStartSec = 50;
          Nice = 10;
          MemoryMax = "64M";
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
        };
      };
      timers.worker-task-pane = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "minutely";
          AccuracySec = "5s";
        };
      };
    };
  };
}
