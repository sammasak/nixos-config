{
  config,
  lib,
  inputs,
  ...
}:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-pick = pkgs.runCommand "factory-pick" { nativeBuildInputs = [ pkgs.python3 ]; } ''
          mkdir scripts
          cp ${../scripts/gate_probe.py} scripts/gate_probe.py
          cp ${../scripts/test-factory-pick.py} scripts/test-factory-pick.py
          python3 scripts/test-factory-pick.py ${
            lib.getExe (pkgs.callPackage ../pkgs/factory-pick/package.nix { })
          } --unit ${pkgs.writeText "factory-pick-execstart" lenovo.systemd.user.services.factory-pick.serviceConfig.ExecStart} --skills ${inputs.skills} | tee log
          grep -c '^PASS' log > $out
        '';
      };
    };
}
