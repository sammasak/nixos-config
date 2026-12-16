{ self, lib, ... }:
let
  kinds = [
    "checks"
    "deploy"
    "formatter"
    "legacyPackages"
    "nixosConfigurations"
    "overlays"
    "packages"
    "seventhFlake"
    "seventhUnpinned"
    "templates"
  ];
  empty = v: builtins.isAttrs v && (v == { } || lib.all (x: x == { }) (lib.attrValues v));
  outputs = lib.filter (k: !empty self.outputs.${k}) (lib.attrNames self.outputs);
  drvPaths = lib.mapAttrs (_: d: builtins.unsafeDiscardStringContext d.drvPath);
  pkgsDir = system: drvPaths self.legacyPackages.${system}.pkgsDir;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        flake-shape =
          assert lib.assertMsg (outputs == kinds)
            "flake-shape: the flake's output kinds are ${builtins.toJSON outputs}, the gate knows ${builtins.toJSON kinds} (flake-modules/flake-shape-checks.nix): check the new kind's outputs, then list it there";
          assert lib.assertMsg (lib.all builtins.isFunction (lib.attrValues self.overlays))
            "flake-shape: overlays ${
              toString (lib.attrNames (lib.filterAttrs (_: o: !builtins.isFunction o) self.overlays))
            } are not functions";
          assert lib.assertMsg (lib.all (t: builtins.pathExists t.path && builtins.isString t.description) (
            lib.attrValues self.templates
          )) "flake-shape: a template's path is missing or it has no description";
          pkgs.writeText "flake-shape" (builtins.toJSON outputs);
        pkgs-dir-x86_64-linux = pkgs.writeText "pkgs-dir-x86_64-linux" (
          builtins.toJSON (pkgsDir "x86_64-linux")
        );
        pkgs-dir-aarch64-linux = pkgs.writeText "pkgs-dir-aarch64-linux" (
          builtins.toJSON (pkgsDir "aarch64-linux")
        );
        deploy-eval-black-pi = pkgs.writeText "deploy-eval-black-pi" (
          builtins.toJSON (
            drvPaths (
              lib.getAttrs [ "deploy-activate-black-pi" "deploy-schema-black-pi" ] self.checks.aarch64-linux
            )
          )
        );
      };
    };
}
