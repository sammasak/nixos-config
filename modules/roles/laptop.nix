{ config, ... }:
{
  imports = [
    ../core/wifi.nix
    ../hardware/thermal.nix
  ];

  programs.nm-applet.enable = config.sam.desktop.enable;
  hardware.acpilight.enable = config.sam.desktop.enable;

  services = {
    power-profiles-daemon.enable = true;
    upower.enable = true;
    libinput.touchpad = {
      tapping = true;
      naturalScrolling = true;
      disableWhileTyping = true;
    };
  };
}
