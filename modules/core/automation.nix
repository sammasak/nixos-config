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
    dates = lib.mkDefault "monthly";
    options = lib.mkDefault "--delete-older-than 30d";
  };

  nix.optimise = {
    automatic = true;
    dates = [ "weekly" ];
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
