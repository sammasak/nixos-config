{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.nixpkgsWeekly;
  runner = lib.getExe (pkgs.callPackage ../../pkgs/nixpkgs-weekly/package.nix { });
  power = config.sam.fleet.hosts.${config.networking.hostName}.power or null;
in
{
  options.homelab.nixpkgsWeekly = {
    build.enable = lib.mkEnableOption "nixpkgs-weekly@<sha>.service: every host's toplevel and the flake checks of nixos-config at that commit, fetched from GitHub with no credential, under the heavy-work lock; /var/lib/nixpkgs-weekly/<sha>/manifest.json holds each host's drvPath and outPath and the checks' result, an out-link per toplevel beside it is the state's only GC root, and a sha with a manifest is not built again";
    repo = lib.mkOption {
      type = lib.types.strMatching "[A-Za-z0-9-]+/[A-Za-z0-9._-]+";
      default = "sammasak/nixos-config";
      description = "The public GitHub owner/name the unit builds, as github:<repo>/<sha>.";
    };
  };

  config = lib.mkIf cfg.build.enable {
    systemd.services."nixpkgs-weekly@" = {
      description = "nixos-config's toplevels and checks at %i, a manifest and GC roots";
      path = [
        config.nix.package
        config.systemd.package
      ];
      serviceConfig = {
        Type = "oneshot";
        StateDirectory = "nixpkgs-weekly";
        Slice = "heavy.slice";
        OOMScoreAdjust = 600;
        Nice = 10;
        MemoryMax = "7G";
        MemorySwapMax = 0;
        TimeoutStartSec = "8h";
        ExecCondition = lib.mkIf (power != null) (
          lib.escapeShellArgs [
            runner
            "window"
            power.wake
            power.off
          ]
        );
        ExecStart = lib.escapeShellArgs [
          "${pkgs.util-linux}/bin/flock"
          "-w"
          "3600"
          "/run/work-locks/heavy-work.lock"
          runner
          "build"
          "%i"
          "--state"
          "/var/lib/nixpkgs-weekly"
          "--flake-base"
          "github:${cfg.repo}"
        ];
      };
    };
  };
}
