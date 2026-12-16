{ lib, ... }:
{
  boot.initrd.availableKernelModules = [
    "xhci_pci"
    "usbhid"
    "usb_storage"
  ];

  nixpkgs.hostPlatform = lib.mkDefault "aarch64-linux";
}
