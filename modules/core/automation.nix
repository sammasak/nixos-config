{
  config,
  lib,
  pkgs,
  ...
}:
let
  username = config.sam.profile.username;
  hmCacheDirs = lib.unique (
    map (f: dirOf f.target) (
      lib.filter (f: f.enable && lib.hasPrefix ".cache/" f.target) (
        lib.attrValues config.home-manager.users.${username}.home.file
      )
    )
  );
  host = config.networking.hostName;
  window = (config.sam.fleet.hosts.${host} or { power = null; }).power;
  edge =
    name:
    let
      m = builtins.match "([^ ]+) ([01][0-9]|2[0-3]):([0-5][0-9])" window.${name};
    in
    if m == null then
      throw "modules/core/automation.nix: sam.fleet.hosts.${host}.power.${name} is \"${window.${name}}\"; the GC and optimise slots need it as \"<days> HH:MM\"."
    else
      {
        days = lib.elemAt m 0;
        minute = lib.toIntBase10 (lib.elemAt m 1) * 60 + lib.toIntBase10 (lib.elemAt m 2);
      };
  wake = edge "wake";
  off = edge "off";
  mid = (wake.minute + off.minute) / 2;
  inWindow =
    date:
    if off.minute <= wake.minute then
      throw "modules/core/automation.nix: ${host}'s power window crosses midnight; the GC and optimise slots fall in its middle on the wake days."
    else
      "${wake.days} ${date}${
        lib.fixedWidthNumber 2 (mid / 60)
      }:${lib.fixedWidthNumber 2 (lib.mod mid 60)}";
in
{
  assertions = [
    {
      assertion = !config.system.autoUpgrade.enable;
      message = "system.autoUpgrade must stay off: an unattended switch from main bypasses deploy-rs rollback and the health check; deploy with `just deploy HOST` (docs/records/k3s-to-nixos-native.md).";
    }
  ];

  nix.gc = {
    automatic = true;
    dates = lib.mkDefault (if window == null then "monthly" else inWindow "*-*-01..07 ");
    options = lib.mkDefault "--delete-older-than 30d";
  };

  nix.optimise = {
    automatic = true;
    dates = lib.mkDefault (if window == null then [ "weekly" ] else [ (inWindow "") ]);
  };

  systemd = {
    services = {
      cleanup-hm-backups = {
        description = "Clean up old home-manager backup files";
        serviceConfig = {
          Type = "oneshot";
          User = username;
        };
        enableStrictShellChecks = true;
        # -exec, not -delete: -delete implies -depth, under which find refuses -prune.
        # The podman store's subuid-owned dirs are unreadable to the user and fail the walk, as do other
        # sessions' dirs under ~/.cache; there only the dirs Home Manager links into are read, one level deep.
        script = ''
          ${pkgs.findutils}/bin/find "$HOME" -path "$HOME/.local/share/containers" -prune \
            -o -path "$HOME/.cache" -prune \
            -o -name "*.backup" -type f -mtime +7 -exec ${pkgs.coreutils}/bin/rm -- {} +
          cacheDirs=(${lib.concatMapStringsSep " " (d: ''"$HOME"/${lib.escapeShellArg d}'') hmCacheDirs})
          if [ ''${#cacheDirs[@]} -eq 0 ]; then
            echo "no Home Manager dir under ~/.cache: refusing a find with no start path, which walks the cwd" >&2
            exit 1
          fi
          ${pkgs.findutils}/bin/find "''${cacheDirs[@]}" -maxdepth 1 -name "*.backup" -type f -mtime +7 \
            -exec ${pkgs.coreutils}/bin/rm -- {} +
          echo "Cleaned up home-manager backups older than 7 days"
        '';
      };

      nix-gc.serviceConfig = {
        Nice = 19;
        IOSchedulingClass = "idle";
        IOWeight = 10;
      };

      nix-optimise.serviceConfig = {
        Nice = 19;
        IOSchedulingClass = "idle";
        IOWeight = 10;
      };
    };

    timers.cleanup-hm-backups = {
      description = "Timer for cleaning up home-manager backups";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "weekly";
        Persistent = true;
      };
    };
  };
}
