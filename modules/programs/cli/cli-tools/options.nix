# Not under sam.profile: a developer environment's guest copies its host's profile (modules/workers).
{ lib, ... }:
let
  inherit (lib) mkOption types;
in
{
  options.sam.cliTools = {
    factum.enable = mkOption {
      type = types.bool;
      default = false;
      description = "Install factum for the user (Home Manager).";
    };
    nixAudit.enable = mkOption {
      type = types.bool;
      default = false;
      description = "Install nix-audit, grype and vulnix for the user (Home Manager; docs/nix-audit-pilot.md).";
    };
  };
}
