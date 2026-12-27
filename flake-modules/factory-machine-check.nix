{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-machine =
          pkgs.runCommand "factory-machine"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.ruff
                pkgs.mypy
              ];
            }
            ''
              mkdir -p scripts docs pkgs/factory-machine pkgs/factory-pick pkgs/factory-outcomes
              cp ${../scripts/gate_probe.py} scripts/gate_probe.py
              cp ${../scripts/test-factory-machine.py} scripts/test-factory-machine.py
              cp ${../pkgs/factory-machine/factory_machine.py} pkgs/factory-machine/factory_machine.py
              cp ${../pkgs/factory-machine/table.json} pkgs/factory-machine/table.json
              cp ${../pkgs/factory-pick/factory_pick.py} pkgs/factory-pick/factory_pick.py
              cp ${../pkgs/factory-outcomes/factory_outcomes.py} pkgs/factory-outcomes/factory_outcomes.py
              cp ${../docs/factory-states.md} docs/factory-states.md
              ruff check --isolated --no-cache --line-length 120 --select E,F,W,I,UP,B pkgs/factory-machine/factory_machine.py
              MYPY_CACHE_DIR=$TMPDIR/mypy mypy --strict --python-executable ${lib.getExe pkgs.python3} pkgs/factory-machine/factory_machine.py
              python3 scripts/test-factory-machine.py
              touch $out
            '';
      };
    };
}
