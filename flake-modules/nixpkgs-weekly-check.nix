{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nixpkgs-weekly = pkgs.runCommand "nixpkgs-weekly" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          cp ${../scripts/gate_probe.py} gate_probe.py
          PYTHONPATH=$PWD python3 ${../scripts/test-nixpkgs-weekly.py} ${
            lib.getExe (pkgs.callPackage ../pkgs/nixpkgs-weekly/package.nix { })
          } > $out
          cat $out
        '';
      };
    };
}
