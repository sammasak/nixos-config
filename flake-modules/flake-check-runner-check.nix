{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        flake-check-runner =
          pkgs.runCommand "flake-check-runner" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              cp ${../scripts/gate_probe.py} gate_probe.py
              PYTHONPATH=$PWD python3 ${../scripts/test-flake-check.py} ${
                lib.getExe (pkgs.callPackage ../pkgs/flake-check/package.nix { })
              } ${../modules/homelab/flake-check.nix} > $out
              cat $out
            '';
      };
    };
}
