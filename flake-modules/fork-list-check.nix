{ lib, ... }:
let
  list = import ../lib/forks.nix;
  lower = lib.toLower;
  forks = lib.mapAttrs' (n: f: lib.nameValuePair (lower n) (f // { name = n; })) list.forks;
  own = map lower list.own;
  repoOf =
    o:
    if o.type or null == "github" && lower (o.owner or "") == "sammasak" then
      o.repo
    else if o.type or null == "git" then
      let
        m = builtins.match ".*github\\.com[/:]sammasak/([^/?#]+).*" (lower (o.url or ""));
      in
      if m == null then null else lib.removeSuffix ".git" (lib.head m)
    else
      null;
  inputProblems =
    file: node: n:
    let
      repo = repoOf (n.original or { });
      key = lower repo;
      f = forks.${key};
      ref = n.original.ref or null;
      at = "${file} input ${node}";
    in
    if repo == null || lib.elem key own then
      [ ]
    else if !(forks ? ${key}) then
      [
        "${at} points at sammasak/${repo}, which lib/forks.nix lists neither as a fork nor as own"
      ]
    else if !f.run then
      [ "${at} points at sammasak/${f.name}, a fork lib/forks.nix marks not run" ]
    else if ref != f.patchBranch then
      [
        "${at} pins sammasak/${f.name} at ${
          if ref == null then "its default branch" else "ref ${ref}"
        }, not its patch branch ${f.patchBranch}"
      ]
    else
      [ ];
  lockProblems =
    file: lock: lib.concatLists (lib.mapAttrsToList (inputProblems file) (lock.nodes or { }));
  dataProblems = lib.concatLists (
    lib.mapAttrsToList (
      _: f:
      lib.optional (
        f.run != (f.patchBranch != null)
      ) "lib/forks.nix: ${f.name} must have a patch branch exactly when it is run"
      ++ lib.optional (
        f.patchBranch == "main"
      ) "lib/forks.nix: ${f.name}'s patch branch is main, which only mirrors ${f.parent}"
      ++ lib.optional (
        builtins.match "[^/]+/[^/]+" f.parent == null
      ) "lib/forks.nix: ${f.name}'s parent ${f.parent} is not owner/repo"
    ) forks
    ++ map (r: "lib/forks.nix: ${r} is listed both as a fork and as own") (
      lib.filter (r: forks ? ${r}) own
    )
  );
  real =
    lockProblems "flake.lock" (lib.importJSON ../flake.lock)
    ++ lockProblems "devenv.lock" (lib.importJSON ../devenv.lock)
    ++ dataProblems;
  git = url: ref: {
    original = {
      type = "git";
      inherit url;
    }
    // lib.optionalAttrs (ref != null) { inherit ref; };
  };
  seeds = {
    unlisted = {
      nodes.wiki = git "ssh://git@github.com/sammasak/WikibaseIntegrator2.git" null;
      expect = [
        "seed input wiki points at sammasak/wikibaseintegrator2, which lib/forks.nix lists neither as a fork nor as own"
      ];
    };
    not-run = {
      nodes.api.original = {
        type = "github";
        owner = "sammasak";
        repo = "FastAPI";
      };
      expect = [ "seed input api points at sammasak/fastapi, a fork lib/forks.nix marks not run" ];
    };
    other-branch = {
      nodes.artex = git "https://github.com/sammasak/ARTEX" "main";
      expect = [ "seed input artex pins sammasak/ARTEX at ref main, not its patch branch homelab" ];
    };
    default-branch = {
      nodes.artex = git "ssh://git@github.com/sammasak/artex" null;
      expect = [
        "seed input artex pins sammasak/ARTEX at its default branch, not its patch branch homelab"
      ];
    };
    clean = {
      nodes = {
        artex = git "ssh://git@github.com/sammasak/ARTEX" "homelab";
        factum = git "ssh://git@github.com/sammasak/factum" null;
        nixpkgs.original = {
          type = "github";
          owner = "NixOS";
          repo = "nixpkgs";
        };
        root.inputs = { };
      };
      expect = [ ];
    };
  };
  failedSeeds = lib.filterAttrs (_: s: lockProblems "seed" { inherit (s) nodes; } != s.expect) seeds;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        fork-list =
          assert lib.assertMsg (real == [ ]) "fork-list: ${lib.concatStringsSep "; " real}";
          assert lib.assertMsg (failedSeeds == { })
            "fork-list: seeds not caught as expected: ${
              lib.concatStringsSep "; " (
                lib.mapAttrsToList (
                  n: s: "${n} gave ${builtins.toJSON (lockProblems "seed" { inherit (s) nodes; })}"
                ) failedSeeds
              )
            }";
          pkgs.writeText "fork-list" (builtins.toJSON (lib.attrNames seeds));
      };
    };
}
