{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  collector = lenovo.systemd.services.fork-metrics;
  refresh = lenovo.systemd.services.fork-metrics-refresh;
  forksArg = lib.findFirst (lib.hasSuffix "-forks.json") null (
    lib.splitString " " (toString collector.serviceConfig.ExecStart)
  );
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        fork-metrics-refresh =
          assert lib.assertMsg (
            forksArg != null
          ) "fork-metrics-refresh: fork-metrics is not run on a forks.json";
          assert lib.assertMsg (
            map toString refresh.restartTriggers == [ (lib.removePrefix "'" (lib.removeSuffix "'" forksArg)) ]
          ) "fork-metrics-refresh: the refresh unit does not restart when the collector's fork list changes";
          assert lib.assertMsg
            (
              lib.elem "multi-user.target" refresh.wantedBy
              && refresh.serviceConfig.RemainAfterExit
              && lib.hasSuffix "start --no-block fork-metrics.service" refresh.serviceConfig.ExecStart
            )
            "fork-metrics-refresh: the refresh unit does not start fork-metrics at boot and on a fork list change";
          pkgs.runCommand "fork-metrics-refresh" { } "touch $out";
      };
    };
}
