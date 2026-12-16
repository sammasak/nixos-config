# Stock NixOS aarch64 SD image (nixos/modules/installer/sd-card): U-Boot on FIRMWARE loads
# extlinux.conf from /boot on root. Labels, not UUIDs: the image stamps a fixed 4444…-8888 root UUID.
{
  config,
  lib,
  pkgs,
  ...
}:
{
  options.sam.hardware.piSdImage.enable =
    lib.mkEnableOption "a Raspberry Pi booting the stock SD image: extlinux on the root label, root locked while its password is empty, and the store, build and journal limits of an SD card";

  config = lib.mkMerge [
    {
      assertions = [
        {
          assertion =
            config.sam.hardware.piSdImage.enable == (config.nixpkgs.hostPlatform.system == "aarch64-linux");
          message = "sam.hardware.piSdImage: the SD-image boot is the aarch64 hosts' and only theirs (${config.networking.hostName} is ${config.nixpkgs.hostPlatform.system}, enable ${lib.boolToString config.sam.hardware.piSdImage.enable}).";
        }
      ];
    }
    (lib.mkIf config.sam.hardware.piSdImage.enable {
      assertions = [
        {
          assertion =
            let
              s = config.nix.settings;
              loader = config.boot.loader;
            in
            s.min-free == 3 * 1024 * 1024 * 1024
            && s.max-free == 8 * 1024 * 1024 * 1024
            && s.max-jobs == 1
            && s.cores == 2
            && lib.toList config.nix.gc.dates == [ "weekly" ]
            && config.nix.gc.options == "--delete-older-than 7d"
            && config.services.journald.settings.Journal.SystemMaxUse == "200M"
            && loader.generic-extlinux-compatible.enable
            && !loader.systemd-boot.enable
            && !loader.grub.enable
            && config.fileSystems."/".device == "/dev/disk/by-label/NIXOS_SD"
            && config.hardware.enableRedistributableFirmware;
          message = "sam.hardware.piSdImage on ${config.networking.hostName}: the SD card's limits (min-free 3G, max-free 8G, one job, 2 cores, a weekly 7-day GC, a 200M journal), extlinux alone on the NIXOS_SD root and the redistributable firmware must hold as rendered; another module overrode one.";
        }
      ];
      # Without it the brcmfmac onboard radio and most USB Wi-Fi adapters have no firmware.
      hardware.enableRedistributableFirmware = true;

      fileSystems."/" = {
        device = "/dev/disk/by-label/NIXOS_SD";
        fsType = "ext4";
      };

      # Firmware and U-Boot only; nothing at runtime needs it mounted.
      fileSystems."/boot/firmware" = {
        device = "/dev/disk/by-label/FIRMWARE";
        fsType = "vfat";
        options = [
          "nofail"
          "noauto"
        ];
      };

      nixpkgs.hostPlatform = lib.mkDefault "aarch64-linux";

      # No UEFI: the Pi firmware chains U-Boot, which reads /boot/extlinux.
      # https://wiki.nixos.org/wiki/NixOS_on_ARM/Raspberry_Pi
      boot.loader = {
        systemd-boot.enable = false;
        grub.enable = false;
        generic-extlinux-compatible.enable = true;
      };

      # The fleet's 30-day GC (modules/core/automation.nix) or one build can fill the SD card; parallel builds OOM a Pi.
      nix = {
        gc = {
          dates = "weekly";
          options = "--delete-older-than 7d";
        };
        settings = {
          min-free = lib.mkDefault (3 * 1024 * 1024 * 1024);
          max-free = lib.mkDefault (8 * 1024 * 1024 * 1024);
          max-jobs = lib.mkDefault 1;
          cores = lib.mkDefault 2;
        };
      };
      services.journald.settings.Journal.SystemMaxUse = "200M";

      # The image ships root with an empty password, and with mutableUsers a hashedPassword never reaches
      # a user the image already made: lock root at activation while still empty, closing console/serial
      # login and leaving a deliberately set password alone.
      system.activationScripts.lockEmptyRootPassword = {
        deps = [ "users" ];
        text = ''
          if [ -z "$(${pkgs.getent}/bin/getent shadow root | ${pkgs.coreutils}/bin/cut -d: -f2)" ]; then
            ${pkgs.shadow}/bin/usermod -p '!' root
          fi
        '';
      };
    })
  ];
}
