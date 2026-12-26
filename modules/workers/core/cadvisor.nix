{ config, lib, ... }:
let
  cfg = config.services.devEnvironments;
  host = config.networking.hostName;
  listener = "cadvisor-${host}";
  served = config.sam.fleet.listeners ? ${listener};
  slots = config.sam.fleet.hosts.${host}.slots or false;
  root = lib.removePrefix "/sys/fs/cgroup" cfg.paths.cgroup;
in
{
  config = lib.mkMerge [
    (lib.mkIf (cfg.instances != { }) {
      services.cadvisor = {
        enable = true;
        listenAddress = lib.mkIf served config.sam.fleet.hosts.${host}.address;
        port = lib.mkIf served config.sam.fleet.listeners.${listener}.port;
        extraOptions = [
          "-docker_only=true"
          "-raw_cgroup_prefix_whitelist=${root}"
          "-enable_metrics=cpu,memory,diskIO,pressure,oom_event"
          "-store_container_labels=false"
          "-housekeeping_interval=15s"
          "-max_housekeeping_interval=30s"
          "-allow_dynamic_housekeeping=false"
        ];
      };
      systemd.services.cadvisor = {
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        serviceConfig = {
          Restart = "on-failure";
          RestartSec = 5;
          MemoryMax = "128M";
          Nice = 10;
        };
      };
    })
    {
      assertions = [
        {
          assertion = (cfg.instances != { }) == slots;
          message = "modules/workers/core/cadvisor.nix: ${host} ${
            if slots then "has no worker slots" else "runs worker slots"
          } but sam.fleet.hosts.${host}.slots is ${lib.boolToString slots} (modules/core/fleet.nix): set it to ${lib.boolToString (!slots)}, so black-pi scrapes cAdvisor exactly where slots run.";
        }
      ];
    }
  ];
}
