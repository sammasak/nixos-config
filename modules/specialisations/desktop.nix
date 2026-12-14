_: {
  imports = [
    ../desktop/common
    ../desktop/niri
    ../desktop/sddm
  ];

  sam.desktop.enable = true;

  services.xserver.enable = true;
}
