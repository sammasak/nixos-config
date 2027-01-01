{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        marker-grammar-lint =
          pkgs.runCommand "marker-grammar-lint"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
                pkgs.findutils
              ];
              tree = lib.fileset.toSource {
                root = ../.;
                fileset = lib.fileset.unions [
                  (lib.fileset.fileFilter (f: f.hasExt "py") ../.)
                  ../scripts/marker-grammar-baseline.json
                ];
              };
            }
            ''
              cp ${../scripts/gate_probe.py} gate_probe.py
              PYTHONPATH=$PWD python3 ${../scripts/test-lint-marker-grammar.py} ${../scripts/lint-marker-grammar.py}
              (cd "$tree" && find . -name '*.py' -printf '%P\0' | xargs -0 python3 ${../scripts/lint-marker-grammar.py})
              touch $out
            '';
      };
    };
}
