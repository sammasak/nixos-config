_: {
  x86Checks.pi-spill =
    { pkgs, ... }:
    pkgs.runCommand "pi-spill" { nativeBuildInputs = [ pkgs.nodejs_24 ]; } ''
      cp ${../modules/programs/cli/pi/spill}/*.ts .
      node --test spill.test.ts
      touch $out
    '';
}
