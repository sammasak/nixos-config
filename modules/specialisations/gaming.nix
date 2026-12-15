{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.gaming) streaming;
  host = config.networking.hostName;
  fleetHost = config.sam.fleet.hosts.${host};
  base = fleetHost.sunshine;
in
{
  imports = [ ./desktop.nix ];

  options.sam.gaming.streaming = lib.mkOption {
    type = lib.types.bool;
    description = "Run Sunshine for Moonlight clients on the LAN, on the base port sam.fleet.hosts.<hostName>.sunshine states, which must then be set; without it, it must be null.";
  };

  config = lib.mkMerge [
    {
      boot.loader.grub.configurationName = "gaming";

      home-manager.users.${config.sam.profile.username}.services.hypridle.enable = lib.mkForce false;

      programs.steam.enable = true;
      programs.gamemode.enable = true;

      systemd.timers = lib.mkIf config.sam.powerSchedule.poweroff.enable {
        "${lib.head (lib.splitString "-" host)}-scheduled-shutdown".enable = lib.mkForce false;
      };

      assertions = [
        {
          assertion = streaming == (base != null);
          message = "modules/specialisations/gaming.nix: sam.gaming.streaming is ${lib.boolToString streaming} on ${host}, so sam.fleet.hosts.${host}.sunshine must be ${
            if streaming then "Sunshine's base port" else "null"
          } (modules/core/fleet.nix).";
        }
      ];
    }

    (lib.mkIf streaming {
      services = {
        sunshine = {
          enable = true;
          settings.port = base;
          package = pkgs.sunshine.override { cudaSupport = true; };
          capSysAdmin = true;
          applications.apps = [
            { name = "Desktop"; }
            {
              name = "Steam Big Picture";
              detached = [
                "${lib.getExe' pkgs.util-linux "setsid"} ${lib.getExe config.programs.steam.package} steam://open/bigpicture"
              ];
            }
          ];
        };
        avahi.enable = false;

        displayManager.autoLogin = {
          enable = true;
          user = config.sam.profile.username;
        };
      };

      sam.firewall.lanPorts = map (p: { inherit (p) proto port; }) fleetHost.sunshinePorts;
    })
  ];
}
