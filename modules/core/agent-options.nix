# Imported next to system.nix by roles/base.nix and the fleet guest (workers/default.nix): the agent options, declared
# beside the Home Manager modules that read them, and cliTools, which gate whole modules in flake-modules/nixos-configurations.nix.
{ lib, ... }:
let
  inherit (lib) mkOption types;
in
{
  imports = [
    ../programs/cli/herdr/options.nix
    ../programs/cli/claude-code/options.nix
  ];

  # Not under sam.profile: a developer environment's guest copies its host's profile (modules/workers).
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
