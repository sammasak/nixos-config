{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.nixpkgsWeekly;
  inherit (config.sam.fleet) builder;
  host = config.networking.hostName;
  source = config.sam.fleet.listeners."store-cache-${builder}";
  runner = lib.getExe (pkgs.callPackage ../../pkgs/nixpkgs-weekly/package.nix { });
  power = config.sam.fleet.hosts.${host}.power or null;
  unit = description: limits: argv: {
    inherit description;
    restartIfChanged = false;
    path = [
      config.nix.package
      config.systemd.package
    ];
    serviceConfig = limits // {
      Type = "oneshot";
      StateDirectory = "nixpkgs-weekly";
      Slice = "heavy.slice";
      OOMScoreAdjust = 600;
      Nice = 10;
      MemoryMax = "7G";
      MemorySwapMax = 0;
      ExecStart = lib.escapeShellArgs (
        [
          "${pkgs.util-linux}/bin/flock"
          "-w"
          "3600"
          "/run/work-locks/heavy-work.lock"
          runner
        ]
        ++ argv
        ++ [
          "%i"
          "--state"
          "/var/lib/nixpkgs-weekly"
          "--flake-base"
          "github:${cfg.repo}"
        ]
      );
    };
  };
in
{
  options.homelab.nixpkgsWeekly = {
    build.enable = lib.mkEnableOption "nixpkgs-weekly@<sha>.service: every host's toplevel of nixos-config at that commit (its private inputs archived here by the lane on the deployer), each host evaluated in its own nix process with a 5000M GC heap cap, under the heavy-work lock, with no flake check (the push checks and the scheduled gate run them); /var/lib/nixpkgs-weekly/<sha>/manifest.json holds each host's drvPath and outPath, an out-link per toplevel beside it is the state's only GC root, and a sha with a manifest is not built again";
    pull.enable = lib.mkEnableOption "nixpkgs-weekly-pull@<sha>.service: the same toplevels, evaluated here, copied from sam.fleet.builder's signed store cache (its key trusted here) while its power window is open (nix-builder-window.service, Requisite), so this host's own store cache serves them; a manifest and out-links in /var/lib/nixpkgs-weekly as for build";
    repo = lib.mkOption {
      type = lib.types.strMatching "[A-Za-z0-9-]+/[A-Za-z0-9._-]+";
      default = "sammasak/nixos-config";
      description = "The public GitHub owner/name the unit builds, as github:<repo>/<sha>.";
    };
  };

  config = lib.mkMerge [
    (lib.mkIf cfg.build.enable {
      systemd.services."nixpkgs-weekly@" =
        unit "nixos-config's toplevels at %i, a manifest and GC roots"
          {
            TimeoutStartSec = "8h";
            ExecCondition = lib.mkIf (power != null) (
              lib.escapeShellArgs (
                [
                  runner
                  "window"
                ]
                ++ lib.toList power.wake
                ++ [ power.off ]
              )
            );
          }
          [
            "build"
          ];
    })
    (lib.mkIf cfg.pull.enable {
      assertions = [
        {
          assertion = lib.elem host source.from;
          message = "homelab.nixpkgsWeekly.pull: ${builder}'s store cache does not admit ${host} (sam.fleet.listeners.store-cache-${builder}.from: ${toString source.from}); only the builder's awake build clients pull from it.";
        }
      ];
      nix.settings.trusted-public-keys = [ config.sam.fleet.hosts.${builder}.storeCacheKey ];
      systemd.services."nixpkgs-weekly-pull@" =
        lib.recursiveUpdate
          (unit "nixos-config's toplevels at %i from ${builder}'s store cache, a manifest and GC roots"
            {
              TimeoutStartSec = "2h";
            }
            [
              "pull"
              "--from"
              source.url
            ]
          )
          {
            requisite = [ "nix-builder-window.service" ];
            after = [ "nix-builder-window.service" ];
          };
    })
  ];
}
