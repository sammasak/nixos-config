{ config, ... }:
{
  imports = [ ../core/wifi.nix ];

  programs.nm-applet.enable = config.sam.desktop.enable;
  sam.thermal.enable = true;

  services = {
    power-profiles-daemon.enable = true;
    upower.enable = true;
  };
}
