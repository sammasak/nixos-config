dir:
let
  entry = {
    hostDir = "seventh";
    inherit dir;
    roles = [ "base" ];
    deploy.remoteBuild = true;
  };
  table = import ../../../flake-modules/hosts.nix;
in
{
  configurations.nixos.seventh = entry;
  flake.modules.nixos.role-base = {
    imports = [ ./fleet.nix ];
    _module.args.hostsTable = table // {
      configurations = table.configurations // {
        nixos = table.configurations.nixos // {
          seventh = entry;
        };
      };
    };
  };
}
