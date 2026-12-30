{
  config,
  lib,
  pkgs,
  ...
}:
let
  user = config.sam.profile.username;
  dir = "/var/lib/morning-gate";
  runner = pkgs.callPackage ../../pkgs/flake-check/package.nix { };
  days = lib.head (
    lib.splitString " " config.sam.fleet.hosts.${config.sam.profile.hostname}.power.wake
  );
in
{
  options.homelab.morningGate.enable = lib.mkEnableOption "the morning lane (#2514): at 08:35 on the host's power-window days, the changed-only gate on nixos-config's origin/main, building only the checks whose drvPath has no recorded pass, under the light and heavy work locks with --max-jobs 1 in heavy.slice, the unit capped at 9G; an empty pass table builds nothing (result=unknown reason=no-baseline, #2546); no deploy reads its verdict yet";

  config = lib.mkIf config.homelab.morningGate.enable {
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 ${user} - -" ];
      services.morning-gate = {
        description = "The changed-only gate on nixos-config's origin/main";
        restartIfChanged = false;
        path = [
          config.nix.package
          pkgs.git
          "/run/current-system/sw"
        ];
        serviceConfig = {
          Type = "oneshot";
          User = user;
          Slice = "heavy.slice";
          OOMScoreAdjust = 600;
          Nice = 10;
          MemoryHigh = "8G";
          MemoryMax = "9G";
          TimeoutStartSec = "3h";
          ExecStart = lib.escapeShellArgs [
            (lib.getExe runner)
            "morning"
            "--repo"
            "https://github.com/sammasak/nixos-config.git"
            "--state"
            dir
            "--max-jobs"
            "1"
            "--light-lock"
            "/run/work-locks/light-work.lock"
            "--lock"
            "/run/work-locks/heavy-work.lock"
          ];
        };
      };
      timers.morning-gate = {
        wantedBy = [ "timers.target" ];
        timerConfig.OnCalendar = "${days} 08:35:00";
      };
    };
  };
}
