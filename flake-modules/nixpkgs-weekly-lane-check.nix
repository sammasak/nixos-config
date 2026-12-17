{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  unit = lenovo.systemd.services.nixpkgs-weekly-lane.serviceConfig;
  timer = lenovo.systemd.timers.nixpkgs-weekly-lane.timerConfig;
  expect = name: ok: lib.assertMsg ok "nixpkgs-weekly-lane: ${name}";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixpkgs-weekly-lane =
          assert expect "lenovo runs the lane Mon 11:00, no catch-up" (
            timer.OnCalendar == "Mon 11:00" && timer.Persistent == false
          );
          assert expect "the lane skips while msi or acer does not answer, and never wakes either" (
            lib.length unit.ExecCondition == 2
            && lib.all (lib.hasInfix "/bin/deploy-due --reachable ") unit.ExecCondition
            && lib.hasSuffix " msi-ms7758" (lib.head unit.ExecCondition)
            && lib.hasSuffix " acer-swift" (lib.last unit.ExecCondition)
          );
          assert expect
            "the lane builds on msi, pulls on acer, asks acer's cache, as the owner with no new credential"
            (
              unit.User == "lukas"
              && lib.hasInfix " --builder msi-ms7758 --puller acer-swift --cache ${lenovo.sam.fleet.listeners.store-cache-acer-swift.url} " unit.ExecStart
              && lib.hasInfix " --update nixos-config-flake-update " unit.ExecStart
            );
          pkgs.runCommand "nixpkgs-weekly-lane" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-nixpkgs-weekly-lane.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/nixpkgs-weekly-lane/package.nix { })
            } > $out
            cat $out
          '';
      };
    };
}
