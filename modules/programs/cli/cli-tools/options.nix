# Not under sam.profile: a developer environment's guest copies its host's profile (modules/workers).
{ lib, ... }:
{
  options.sam.cliTools = {
    factum.enable = lib.mkEnableOption "factum for the user (Home Manager)";
    nixAudit.enable = lib.mkEnableOption "nix-audit, grype and vulnix for the user (Home Manager; docs/nix-audit-pilot.md)";
  };
}
