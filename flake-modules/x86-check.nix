{
  config,
  inputs,
  lib,
  ...
}:
let
  scaffold =
    { config, ... }:
    {
      options.x86Checks = lib.mkOption {
        type = lib.types.lazyAttrsOf (lib.types.functionTo lib.types.package);
        default = { };
        description = ''
          Flake checks for x86_64-linux alone, each a function of the perSystem pkgs and self'.
        '';
      };
      config.perSystem =
        {
          system,
          pkgs,
          self',
          ...
        }:
        {
          checks = lib.optionalAttrs (system == "x86_64-linux") (
            lib.mapAttrs (_: check: check { inherit pkgs self'; }) config.x86Checks
          );
        };
    };
  seeded = inputs.flake-parts.lib.mkFlake { inherit inputs; } {
    inherit (config) systems;
    imports = [ scaffold ];
    x86Checks.seed = { pkgs, ... }: pkgs.emptyFile;
  };
in
{
  imports = [ scaffold ];
  x86Checks.x86-checks =
    { pkgs, ... }:
    assert lib.assertMsg (
      lib.mapAttrs (_: lib.attrNames) seeded.checks
      == lib.genAttrs config.systems (s: lib.optional (s == "x86_64-linux") "seed")
    ) "x86-check: a seeded x86Checks entry is not a check on x86_64-linux alone";
    pkgs.writeText "x86-checks" "";
}
