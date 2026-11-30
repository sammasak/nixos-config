{ pkgs, ... }:
{
  programs.niri.enable = true;

  # X11 clients under niri need an external Xwayland shim; the nixpkgs niri module installs none.
  environment.systemPackages = [ pkgs.xwayland-satellite ];
}
