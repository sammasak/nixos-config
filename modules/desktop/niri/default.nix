{ pkgs, ... }:
{
  programs.niri.enable = true;

  # Bare, not mkDefault, so it never ties with another module's mkDefault.
  services.displayManager.defaultSession = "niri";

  # X11 clients under niri need an external Xwayland shim; the nixpkgs niri module installs none.
  environment.systemPackages = [ pkgs.xwayland-satellite ];
}
