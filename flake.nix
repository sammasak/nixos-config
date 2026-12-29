{
  description = "Five-host NixOS fleet: typed host table, role modules, Home Manager, sops-nix, deploy-rs";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

    flake-parts.url = "github:hercules-ci/flake-parts";

    home-manager.url = "github:nix-community/home-manager";
    home-manager.inputs.nixpkgs.follows = "nixpkgs";

    stylix.url = "github:danth/stylix";
    stylix.inputs.nixpkgs.follows = "nixpkgs";

    sops-nix.url = "github:Mic92/sops-nix";
    sops-nix.inputs.nixpkgs.follows = "nixpkgs";

    # Firefox add-ons (rycee's firefox-addons set) for declarative extensions.
    nur = {
      url = "github:nix-community/NUR";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.flake-parts.follows = "flake-parts";
    };

    # Weekly prebuilt nix-index DB: powers `, cmd` (comma) without ever
    # running nix-index locally.
    nix-index-database.url = "github:nix-community/nix-index-database";
    nix-index-database.inputs.nixpkgs.follows = "nixpkgs";

    skills.url = "git+ssh://git@github.com/sammasak/skills";
    skills.flake = false;

    factum.url = "git+ssh://git@github.com/sammasak/factum?rev=ffb32673478341e746e32adfebfb7082dc495b81";
    factum.flake = false;

    nix-audit.url = "git+ssh://git@github.com/sammasak/nix-audit?rev=873626bcb22115fc5ac2e80f518cc4c01216a132";
    nix-audit.flake = false;

    llm-gateway.url = "git+ssh://git@github.com/sammasak/llm-gateway?rev=21e0d6bcc49f3651a13484912a7338a830dda608";
    llm-gateway.flake = false;

    herman.url = "git+ssh://git@github.com/sammasak/herman?rev=6fb2fc7cb25f44d4524052eaabc954e028c0bb18";
    herman.flake = false;

    pi-harness.url = "git+ssh://git@github.com/sammasak/pi-harness?rev=176ea6c4de2ac31627d37cc5e990533f7a4ef588";
    pi-harness.flake = false;

    open-webui.url = "github:sammasak/open-webui/homelab";
    open-webui.inputs.nixpkgs.follows = "nixpkgs";
    artex.url = "git+ssh://git@github.com/sammasak/ARTEX?ref=homelab&rev=cad4ee3eb622a6e568217f63a2543009e896076f";
    artex.inputs.nixpkgs.follows = "nixpkgs";

    # The fork's flake (its own nixpkgs, CUDA 13 and toolchain) for the runner's recipe and the sm_86 kernel pack;
    # paddock-serve is the serving branch it builds the runner from (modules/homelab/paddock.nix).
    paddock.url = "git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-28f7234&rev=82728ac9cacdf262db3d49876549e5ca72a7ec63";
    paddock-serve.url = "git+ssh://git@github.com/sammasak/paddock?ref=asus/integration-28f7234&rev=82728ac9cacdf262db3d49876549e5ca72a7ec63";
    paddock-serve.flake = false;

    rust-overlay.url = "github:oxalica/rust-overlay";
    rust-overlay.inputs.nixpkgs.follows = "nixpkgs";

    # Private repo: ssh URL (github: 404s without a token). Supplies the Pi
    # router/free extension to hosts with sam.profile.pi.
    devenv-platform.url = "git+ssh://git@github.com/sammasak/devenv-platform";
    devenv-platform.flake = false;

    import-tree.url = "github:mightyiam/import-tree";

    disko.url = "github:nix-community/disko";
    disko.inputs.nixpkgs.follows = "nixpkgs";

    deploy-rs.url = "github:serokell/deploy-rs";
    deploy-rs.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs =
    inputs@{ flake-parts, import-tree, ... }:
    let
      rawFlake = flake-parts.lib.mkFlake { inherit inputs; } (import-tree ./flake-modules);
    in
    builtins.removeAttrs rawFlake [ "modules" ];
}
