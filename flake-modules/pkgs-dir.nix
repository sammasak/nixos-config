# Each pkgs/<dir> as the derivation the fleet builds from it, keyed by the dir's name. legacyPackages: neither `nix flake check` nor `nix flake show`
# walks it: checks.x86_64-linux.pkgs-dir-<system> evaluates each entry's drvPath (flake-modules/flake-shape-checks.nix).
{ lib, inputs, ... }:
{
  perSystem =
    {
      pkgs,
      self',
      system,
      ...
    }:
    let
      dirs = lib.attrNames (lib.filterAttrs (_: t: t == "directory") (builtins.readDir ../pkgs));
      # a dir its own flake package or overlay entry builds, with the inputs it is called with there
      # llm-bench is a package on x86_64-linux alone: a plain inherit failed aarch64's evaluation
      built =
        lib.getAttrs (lib.intersectLists [ "llm-bench" ] (lib.attrNames self'.packages)) self'.packages
        // {
          inherit (pkgs) factum;
          llm-gateway = pkgs.llmGateway;
          nix-audit = pkgs.nixAudit;
          herman-web = pkgs.hermanWeb;
          pi-harness = pkgs.piHarness;
          pi-offload = pkgs.piOffload;
          worker-start = pkgs.callPackage ../pkgs/worker-start/package.nix {
            prompts = "${inputs.skills}/skills/factory-loop/prompts";
          };
        };
      called = lib.genAttrs (lib.filter (d: builtins.pathExists ../pkgs/${d}/package.nix) dirs) (
        d: pkgs.callPackage ../pkgs/${d}/package.nix { }
      );
    in
    {
      legacyPackages.pkgsDir =
        lib.filterAttrs (_: p: system == "x86_64-linux" || lib.meta.availableOn pkgs.stdenv.hostPlatform p)
          (called // lib.filterAttrs (d: _: lib.elem d dirs) built);
    };
}
