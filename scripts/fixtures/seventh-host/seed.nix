{
  configurations = {
    nixos.seventh = {
      hostDir = "../scripts/fixtures/seventh-host";
      roles = [ "base" ];
      deploy.remoteBuild = true;
    };
    extraNixosModules = [ ./fleet.nix ];
  };
}
