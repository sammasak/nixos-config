# Not a machine: seed.nix makes this directory hosts/seventh of seventhFlake (flake-modules/seventh-host.nix). Only base's
# requirements: the user, a root filesystem, a platform; no secrets, so no sops recipient.
{
  sam.profile = {
    username = "lukas";
    hostname = "seventh";
    devTools = false;
  };
  fileSystems."/" = {
    device = "/dev/disk/by-label/nixos";
    fsType = "ext4";
  };
  fileSystems."/boot" = {
    device = "/dev/disk/by-label/ESP";
    fsType = "vfat";
  };
  nixpkgs.hostPlatform = "x86_64-linux";
}
