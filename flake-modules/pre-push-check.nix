{ lib, self, ... }:
{
  perSystem =
    {
      config,
      pkgs,
      system,
      ...
    }:
    let
      formatted = config.formatter.check;
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pre-push = pkgs.linkFarmFromDrvs "pre-push" [
          (formatted self.outPath)
          (pkgs.runCommand "pre-push-lints"
            {
              nativeBuildInputs = [
                pkgs.statix
                pkgs.deadnix
                pkgs.shellcheck
              ];
            }
            ''
              cd ${self}
              statix check
              find . -name '*.nix' -type f -print0 | xargs -0 deadnix --fail
              shellcheck scripts/*.sh
              touch $out
            ''
          )
          (pkgs.testers.testBuildFailure' {
            drv = formatted (pkgs.writeTextDir "seed.nix" "{a=1;}\n");
            expectedBuilderLogEntries = [ "seed.nix" ];
          })
        ];
      };
    };
}
