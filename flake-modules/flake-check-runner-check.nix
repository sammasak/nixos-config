{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  start = acer.systemd.services.flake-check.serviceConfig.ExecStart;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        flake-check-runner =
          assert lib.assertMsg
            (
              acer.nix.settings.builders == "@/run/nix-builders/machines"
              && lib.hasInfix " --in-window asus-b460m --in-window black-pi --builders /run/nix-builders/machines" start
            )
            "flake-check-runner: acer's gate builds asus and black-pi only in msi's builder window, the machines file its nix builders setting names (${start})";
          assert lib.assertMsg
            (!lib.hasInfix "flock" start && lib.hasInfix " --lock /run/work-locks/heavy-work.lock" start)
            "flake-check-runner: acer's ExecStart must not hold the heavy-work lock for the whole run; the runner takes it per check unit (--lock) (${start})";
          pkgs.runCommand "flake-check-runner" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-flake-check.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/flake-check/package.nix { })
            } ${../modules/homelab/flake-check.nix} ${../scripts/fixtures/gate-step-deferred.jsonl} > $out
            cat $out
          '';
      };
    };
}
