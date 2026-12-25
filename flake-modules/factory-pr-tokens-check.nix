{ lib, inputs, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-pr-tokens =
          pkgs.runCommand "factory-pr-tokens"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.git
              ];
            }
            ''
              mkdir scripts
              cp ${../scripts/gate_probe.py} scripts/gate_probe.py
              cp ${../scripts/test-factory-pr-tokens.py} scripts/test-factory-pr-tokens.py
              python3 scripts/test-factory-pr-tokens.py ${
                lib.getExe (pkgs.callPackage ../pkgs/factory-outcomes/package.nix { })
              } ${inputs.skills}/skills/factory-loop
              touch $out
            '';
      };
    };
}
