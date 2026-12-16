{
  configurations.nixos.seventh = {
    hostDir = "../scripts/fixtures/seventh-host";
    roles = [ "base" ];
    deploy.remoteBuild = true;
  };
  flake.modules.nixos.role-base = ./fleet.nix;
}
