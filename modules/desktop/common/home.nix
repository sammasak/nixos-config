# hyprlock, hypridle and hyprpolkitagent are Hyprland-project tools; they run under niri.
{ pkgs, ... }:
{
  imports = [
    ./programs/waybar/minimal.nix
    ./programs/rofi/default.nix
    ./programs/hyprlock/default.nix
    ./programs/hypridle/default.nix
    ./programs/swaync/default.nix
    ./programs/gtk/default.nix
    ./scripts
  ];

  # Without a polkit agent, privileged desktop prompts (NetworkManager, udisks2) fail silently.
  services.hyprpolkitagent.enable = true;

  home.packages = [ pkgs.wdisplays ];
}
