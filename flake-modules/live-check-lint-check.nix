{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        live-check-lint =
          pkgs.runCommand "live-check-lint"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
              ];
            }
            ''
              cp ${../scripts/gate_probe.py} gate_probe.py
              PYTHONPATH=$PWD python3 ${../scripts/test-lint-live-check.py} ${../scripts/lint-live-check.py}
              touch $out
            '';
      };
    };
}
