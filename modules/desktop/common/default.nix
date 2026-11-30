_: {
  xdg.portal = {
    enable = true;
    # Keep pre-1.17 behavior: use the first portal implementation available.
    config.common.default = "*";
  };

  programs.thunar.enable = true;
  programs.xfconf.enable = true;
  services.gvfs.enable = true;
}
