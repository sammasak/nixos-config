{ lib, ... }:
let
  factory = lib.filter (lib.hasPrefix "factory-") (lib.attrNames (builtins.readDir ../pkgs));
  tree = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions (
      [
        (lib.fileset.fileFilter (f: f.hasExt "py" || f.hasExt "sh") ../scripts)
      ]
      ++ map (n: ../pkgs + "/${n}") factory
    );
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        author-filter =
          pkgs.runCommand "author-filter"
            {
              nativeBuildInputs = [ pkgs.python3 ];
              passthru.selectedBy = [
                ../pkgs/factory-machine
                ../pkgs/factory-outcomes
                ../pkgs/factory-pick
                ../scripts/prove-pr.py
                ../scripts/shipping-metrics.py
              ];
            }
            ''
              python3 -I ${../scripts/test-author-filter.py} ${tree}
              touch $out
            '';
      };
    };
}
