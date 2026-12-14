{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.profile) username;

  ttyRule =
    vendor: products:
    lib.concatMapStrings (
      p:
      ''SUBSYSTEM=="tty", ATTRS{idVendor}=="${vendor}", ATTRS{idProduct}=="${p}", GROUP="dialout", MODE="0660", ENV{ID_MM_DEVICE_IGNORE}="1"''
      + "\n"
    ) products;

  serialRules =
    ttyRule "10c4" [ "ea60" ]
    + ttyRule "1a86" [
      "7523"
      "5523"
      "55d4"
      "55d3"
    ]
    + ttyRule "0403" [
      "6001"
      "6010"
      "6011"
      "6014"
      "6015"
    ];

  espressifRules =
    ''SUBSYSTEM=="tty", ATTRS{idVendor}=="303a", GROUP="dialout", MODE="0660", ENV{ID_MM_DEVICE_IGNORE}="1"''
    + "\n"
    + ''SUBSYSTEM=="usb", ATTR{idVendor}=="303a", ATTR{idProduct}=="1001", GROUP="dialout", MODE="0660"''
    + "\n";
in
{
  users.users.${username}.extraGroups = [ "dialout" ];

  services.udev.packages = [ pkgs.probe-rs-tools ];
  services.udev.extraRules = serialRules + espressifRules;

  environment.systemPackages = [ pkgs.espflash ];
}
