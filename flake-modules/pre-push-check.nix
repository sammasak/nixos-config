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
      formatCheck = config.formatter.check;
      devenvLock = lib.importJSON "${self}/devenv.lock";
      hookNixpkgs = devenvLock.nodes.${devenvLock.nodes.root.inputs.nixpkgs};
      hookPkgs = import (builtins.fetchTree hookNixpkgs.locked) { inherit system; };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pre-push = pkgs.linkFarmFromDrvs "pre-push" [
          (formatCheck (
            lib.cleanSourceWith {
              src = self;
              filter = path: _: baseNameOf path != ".gitignore";
            }
          ))
          (pkgs.runCommand "pre-push-lints"
            {
              nativeBuildInputs = [
                hookPkgs.statix
                hookPkgs.deadnix
                hookPkgs.shellcheck
              ];
              LC_ALL = "C.UTF-8";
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
            name = "pre-push-seed-unformatted";
            drv = formatCheck (pkgs.writeTextDir "unformatted.nix" "{a=1;}\n");
            expectedBuilderLogEntries = [ "unformatted.nix" ];
          })
        ];
      };
    };
}
