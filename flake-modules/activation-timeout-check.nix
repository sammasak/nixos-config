{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      timeoutCheck =
        name: activationTimeout: start:
        pkgs.runCommand name { nativeBuildInputs = [ pkgs.systemd ]; } ''
          systemd-analyze timespan ${lib.escapeShellArg start} | awk -v at=${toString activationTimeout} '
            $1 == "μs:" { us = $2 }
            END { exit !(us ~ /^[0-9]+$/ && us + 0 > 0 && length(us) < 19 && at * 1000000 > us + 0) }
          ' || {
            echo "acer-activation-timeout: acer's deploy activationTimeout ${toString activationTimeout} s is not above assistant.service's finite, non-zero TimeoutStartSec ${start}: a slow migration in its pre-start step is rolled back mid-run"
            exit 1
          }
          touch $out
        '';
      start = toString acer.config.systemd.services.assistant.serviceConfig.TimeoutStartSec;
      seed =
        name: activationTimeout: start:
        pkgs.testers.testBuildFailure' {
          inherit name;
          drv = timeoutCheck "${name}-drv" activationTimeout start;
          expectedBuilderLogEntries = [
            "acer-activation-timeout: acer's deploy activationTimeout ${toString activationTimeout} s is not above"
          ];
        };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        acer-activation-timeout =
          timeoutCheck "acer-activation-timeout"
            config.flake.deploy.nodes.acer-swift.profiles.system.activationTimeout
            start;
        acer-activation-timeout-seed = seed "acer-activation-timeout-seed" 180 start;
        acer-activation-timeout-equal-seed = seed "acer-activation-timeout-equal-seed" 900 "15min";
        acer-activation-timeout-infinity-seed =
          seed "acer-activation-timeout-infinity-seed" 1200
            "infinity";
        acer-activation-timeout-zero-seed = seed "acer-activation-timeout-zero-seed" 1200 "0";
      };
    };
}
