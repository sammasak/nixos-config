_: {
  xdg.portal = {
    enable = true;
    # Sessions other than niri, whose config.niri the nixpkgs module sets, take the first portal found.
    config.common.default = "*";
  };

  programs.thunar.enable = true;
  programs.xfconf.enable = true;
  services.gvfs.enable = true;
}
