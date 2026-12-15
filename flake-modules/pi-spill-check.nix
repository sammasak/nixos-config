{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pi-spill = pkgs.runCommand "pi-spill" { nativeBuildInputs = [ pkgs.nodejs_24 ]; } ''
          cp ${../modules/programs/cli/pi/spill}/*.ts .
          node --test spill.test.ts
          touch $out
        '';
      };
    };
}
