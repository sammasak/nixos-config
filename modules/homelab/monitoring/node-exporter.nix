{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) hosts;
  host = config.networking.hostName;
  listener = "node-exporter-${host}";
  served = config.sam.fleet.listeners ? ${listener};
  textfiles = "/run/node-exporter-textfile";
in
{
  imports = [ ./gpu-exporter.nix ];

  services.prometheus.exporters.node = {
    enable = true;
    listenAddress = lib.mkIf served hosts.${host}.address;
    port = lib.mkIf served config.sam.fleet.listeners.${listener}.port;
    extraFlags = [
      "--collector.textfile.directory=${textfiles}"
      "--collector.systemd.enable-restarts-metrics"
    ];
    enabledCollectors = [ "systemd" ];
  };
  systemd.tmpfiles.rules = [ "d ${textfiles} 0755 root root -" ];

  system.activationScripts.nixosTextfile.text = ''
    ${
      lib.getExe (pkgs.callPackage ../../../pkgs/nixos-textfile/package.nix { })
    } ${textfiles} "$systemConfig" /nix/var/nix/profiles || true
  '';

  systemd.services.prometheus-node-exporter = {
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    serviceConfig = {
      RestartSec = 5;
      MemoryMax = "64M";
    };
  };

  assertions = [
    {
      assertion = served;
      message = "modules/homelab/monitoring/node-exporter.nix: ${host} has no sam.fleet listener ${listener} (modules/core/fleet.nix generates one per sam.fleet host): import this module on fleet hosts only, or add the host to sam.fleet.hosts.";
    }
  ];
}
