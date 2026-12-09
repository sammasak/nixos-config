# GRUB beside Windows on Windows' own ESP, for a host that enables it: the ESP is too small for systemd-boot's
# kernels, so only GRUB's EFI loader goes there, its directory stays on root (/boot-nix), and Windows is
# a hand-written entry (os-prober off) that finds bootmgfw.efi on whichever partition holds it.
{
  config,
  extendModules,
  factsCheck,
  failedAssertions,
  lib,
  pkgs,
  ...
}:
let
  esps = map (b: b.efiSysMountPoint) config.boot.loader.grub.mirroredBoots;
  notEsp = lib.filter (m: (config.fileSystems.${m}.fsType or null) != "vfat") esps;
in
{
  options.sam.hardware.windowsDualBoot.enable =
    lib.mkEnableOption "GRUB on Windows' ESP with a Windows Boot Manager entry, in place of systemd-boot";

  config = lib.mkIf config.sam.hardware.windowsDualBoot.enable {
    assertions = [
      {
        assertion = notEsp == [ ];
        message = "windows-dual-boot.nix: GRUB's efiSysMountPoint ${toString notEsp} is not a vfat filesystem in fileSystems; it must be Windows' ESP, which holds bootmgfw.efi and GRUB's loader, or the firmware boots Windows only.";
      }
    ];

    sam.checks.dual-boot =
      let
        grub = config.boot.loader.grub;
      in
      factsCheck pkgs "dual-boot" ./test-windows-dual-boot.py {
        grub = {
          inherit (grub)
            enable
            extraEntries
            mirroredBoots
            configurationLimit
            ;
          systemdBoot = config.boot.loader.systemd-boot.enable;
        };
        failing = {
          host = failedAssertions config;
          notVfat =
            failedAssertions
              (extendModules { modules = [ { fileSystems."/boot".fsType = lib.mkForce "ext4"; } ]; }).config;
          noMount =
            failedAssertions
              (extendModules {
                modules = [
                  {
                    boot.loader.grub.mirroredBoots = lib.mkOverride 10 [
                      {
                        path = "/boot-nix";
                        efiSysMountPoint = "/efi";
                        devices = [ "nodev" ];
                      }
                    ];
                  }
                ];
              }).config;
        };
      };

    boot.loader.systemd-boot.enable = false;
    boot.loader.grub = {
      enable = true;
      device = "nodev";
      efiSupport = true;
      # mkForce: grub.nix mirrors any device, "nodev" (no BIOS GRUB) included, to /boot, which is the ESP here.
      mirroredBoots = lib.mkForce [
        {
          path = "/boot-nix";
          inherit (config.boot.loader.efi) efiSysMountPoint;
          devices = [ "nodev" ];
        }
      ];
      extraEntries = ''
        menuentry "Windows Boot Manager" {
          insmod part_gpt
          insmod fat
          insmod chain
          search --no-floppy --file --set=root /EFI/Microsoft/Boot/bootmgfw.efi
          chainloader /EFI/Microsoft/Boot/bootmgfw.efi
        }
      '';
    };
  };
}
