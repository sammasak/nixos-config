{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-outcomes =
          pkgs.runCommand "factory-outcomes"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
              ];
              passthru.selectedBy = [
                ../pkgs/factory-machine/factory_machine.py
                ../pkgs/factory-machine/table.json
              ];
            }
            ''
              mkdir -p scripts/fixtures pkgs/factory-pick
              cp ${../pkgs/factory-pick/factory_pick.py} pkgs/factory-pick/factory_pick.py
              cp ${../scripts/gate_probe.py} scripts/gate_probe.py
              cp ${../scripts/test-factory-outcomes.py} scripts/test-factory-outcomes.py
              cp -r ${../scripts/fixtures/factory-outcomes} scripts/fixtures/factory-outcomes
              python3 scripts/test-factory-outcomes.py ${
                lib.getExe (pkgs.callPackage ../pkgs/factory-outcomes/package.nix { })
              } ${lib.getExe' pkgs.prometheus.cli "promtool"} "$PWD/labels"
              mkdir $out
              grep . labels | sort -u > $out/labels
            '';
      };
    };
}
