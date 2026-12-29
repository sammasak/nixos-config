{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  start = toString acer.config.systemd.services.assistant.serviceConfig.TimeoutStartSec;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      timeoutCheck =
        name: activationTimeout:
        pkgs.runCommand name { nativeBuildInputs = [ pkgs.systemd ]; } ''
          us=$(systemd-analyze timespan ${lib.escapeShellArg start} | awk '$1 == "μs:" { print $2 }')
          [ -n "$us" ] || { echo "acer-activation-timeout: cannot read assistant.service's TimeoutStartSec: ${start}"; exit 1; }
          if [ $((${toString activationTimeout} * 1000000)) -lt "$us" ]; then
            echo "acer-activation-timeout: acer's deploy activationTimeout ${toString activationTimeout} s is below assistant.service's TimeoutStartSec ${start}: a slow migration in its pre-start step is rolled back mid-run"
            exit 1
          fi
          touch $out
        '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        acer-activation-timeout = timeoutCheck "acer-activation-timeout" config.flake.deploy.nodes.acer-swift.profiles.system.activationTimeout;
        acer-activation-timeout-seed = pkgs.testers.testBuildFailure' {
          name = "acer-activation-timeout-seed";
          drv = timeoutCheck "acer-activation-timeout-default" 180;
          expectedBuilderLogEntries = [
            "acer-activation-timeout: acer's deploy activationTimeout 180 s is below"
          ];
        };
      };
    };
}
