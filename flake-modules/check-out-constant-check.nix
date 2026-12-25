{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        check-out-constant =
          pkgs.runCommand "check-out-constant" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              python3 -I ${../scripts/test-check-out-constant.py} ${../flake-modules} ${../lib}
              touch $out
            '';
      };
    };
}
