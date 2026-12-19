{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        deploy-due = pkgs.runCommand "deploy-due" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          cp ${../scripts/gate_probe.py} gate_probe.py
          set -o pipefail
          PYTHONPATH=$PWD python3 ${../scripts/test-deploy-due.py} ${
            lib.getExe (pkgs.callPackage ../pkgs/deploy-due/package.nix { })
          } ${../pkgs/platform-record/platform_record.py} | tee $out
        '';
      };
    };
}
