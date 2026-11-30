{ config, ... }:
let
  hasDesktop = config.sam.desktop.enable;
in
{
  imports = [
    ../hardware/thermal.nix
  ];

  # Desktop-only: a tray applet needs a tray, and acpilight's backlight udev
  # rules only matter to an interactive session. upower and
  # power-profiles-daemon stay ungated: both are headless-useful (battery
  # state, thermal/power policy).
  programs.nm-applet.enable = hasDesktop;
  hardware.acpilight.enable = hasDesktop;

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
