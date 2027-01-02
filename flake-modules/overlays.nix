{ inputs, lib, ... }:
let
  overlay = lib.composeManyExtensions [
    inputs.rust-overlay.overlays.default
    (
      final: _:
      let
        factumToolchain = final.rust-bin.fromRustupToolchainFile "${inputs.factum}/rust-toolchain.toml";
        factumRustPlatform = final.makeRustPlatform {
          cargo = factumToolchain;
          rustc = factumToolchain;
        };
        # the wasm-bindgen-cli matching the wasm-bindgen crate in a repo's Cargo.lock
        wasmBindgenCli =
          src:
          let
            crate =
              lib.findSingle (p: p.name == "wasm-bindgen") (throw "${src}: no wasm-bindgen in Cargo.lock")
                (throw "${src}: two wasm-bindgen versions in Cargo.lock")
                (lib.importTOML "${src}/Cargo.lock").package;
          in
          final."wasm-bindgen-cli_${lib.replaceStrings [ "." ] [ "_" ] crate.version}";
      in
      {
        factum = final.callPackage ../pkgs/factum/package.nix {
          clippy = factumToolchain;
          rustfmt = factumToolchain;
          rustPlatform = factumRustPlatform;
          src = inputs.factum;
        };
        llmGateway = final.callPackage ../pkgs/llm-gateway/package.nix {
          src = inputs.llm-gateway;
        };
        nixAudit = final.callPackage ../pkgs/nix-audit/package.nix {
          src = inputs.nix-audit;
          inherit (inputs.nix-audit) rev;
        };
        piHarness = final.callPackage ../pkgs/pi-harness/package.nix {
          src = inputs.pi-harness;
          inherit (inputs.pi-harness) rev;
        };
        openWebui = (inputs.open-webui.overlays.default final { }).open-webui.override {
          buildNpmPackage = args: final.buildNpmPackage (args // { preferLocalBuild = true; });
        };
        openWebuiMaps = (inputs.open-webui.overlays.default final { }).open-webui-maps;
        openWebuiSettings = import "${inputs.open-webui}/nix/settings/render.nix" {
          inherit (final) lib formats;
          registry = lib.importJSON "${inputs.open-webui}/nix/settings/v${(lib.importJSON "${inputs.open-webui}/package.json").version}.json";
        };
        authentik = final.callPackage ../pkgs/authentik/package.nix { };
        artex = inputs.artex.packages.${final.stdenv.hostPlatform.system}.default;
        piOffload = final.callPackage ../pkgs/pi-offload/package.nix {
          src = inputs.devenv-platform;
        };
        hermanWeb = final.callPackage ../pkgs/herman-web/package.nix {
          src = inputs.herman;
          inherit (inputs.herman) rev;
          wasmBindgenCli = wasmBindgenCli inputs.herman;
        };
        # The fork's own recipe and Cargo.lock (the serving branch keeps both unchanged, or cargoSetupHook fails
        # the build), over the serving branch's code; no default features, as measured on asus: PDF rendering off.
        paddockRunner = inputs.paddock.packages.x86_64-linux.paddock-runner.overrideAttrs {
          src = lib.cleanSourceWith {
            src = inputs.paddock-serve;
            name = "paddock-serve-source";
            filter = path: _: !lib.hasPrefix "/docs" (lib.removePrefix "${inputs.paddock-serve}" path);
          };
          cargoBuildNoDefaultFeatures = true;
          doCheck = false;
        };
        paddockCudaSm86 = inputs.paddock.packages.x86_64-linux.paddock-cuda-pack.override {
          cudaArches = [ "86" ];
        };
      }
    )
  ];
in
{
  perSystem = { system, pkgs, ... }: {
    _module.args.pkgs = import inputs.nixpkgs {
      inherit system;
      overlays = [ overlay ];
    };
    # hosts.nix stays one row per host, a table nixfmt would unfold.
    formatter = pkgs.nixfmt-tree.override {
      settings.formatter.nixfmt.excludes = [ "flake-modules/hosts.nix" ];
    };
  };

  flake.overlays.default = overlay;
}
