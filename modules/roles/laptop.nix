{ config, ... }:
{
  imports = [
    ../core/wifi.nix
    ../hardware/thermal.nix
  ];

  programs.nm-applet.enable = config.sam.desktop.enable;

  services = {
    power-profiles-daemon.enable = true;
    upower.enable = true;
  };
}
