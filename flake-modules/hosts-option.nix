{ lib, ... }:
{
  options.configurations = {
    nixos = lib.mkOption {
      description = "NixOS distribution declarations.";
      default = { };
      type = lib.types.lazyAttrsOf (
        lib.types.submodule (
          { name, ... }:
          {
            options = {
              hostDir = lib.mkOption {
                type = lib.types.str;
                default = name;
                description = "Directory under hosts/ used for this distribution.";
              };

              dir = lib.mkOption {
                type = lib.types.nullOr lib.types.path;
                default = null;
                description = "The host's directory when it is not hosts/<hostDir>: a seed's fixture (scripts/fixtures/seventh-host); its configuration.nix and ssh_known_hosts are read from there.";
              };
              roles = lib.mkOption {
                type = lib.types.listOf lib.types.str;
                description = "Role modules resolved via flake.modules.nixos.role-<name>; also sets sam.profile.roles.";
              };

              deploy = {
                hostname = lib.mkOption {
                  type = lib.types.str;
                  default = name;
                  description = "Address deploy-rs connects to for this host's node.";
                };

                remoteBuild = lib.mkOption {
                  # Required, no default: lenovo has crashed building other hosts' closures, so a new host
                  # that forgets this field must fail evaluation rather than silently build on lenovo.
                  type = lib.types.bool;
                  description = "Required. Build the closure on the target instead of the deployer (lenovo).";
                };

                activationTimeout = lib.mkOption {
                  type = lib.types.ints.positive;
                  default = 180;
                  description = "deploy-rs's activationTimeout for this host's node, in seconds: a failed activation plus the re-activation of the previous generation must fit it, or a good switch is rolled back. asus sets 600: an arm switch or rollback re-hashes a ~20 GB model in paddock-verify inside its activation (110 s cold). acer sets 1200: assistant.service runs Open WebUI's migrations in its pre-start step under a 15 min TimeoutStartSec (checks.x86_64-linux.acer-activation-timeout).";
                };
              };
            };
          }
        )
      );
    };
  };
}
