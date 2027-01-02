{
  config,
  inputs,
  lib,
  ...
}:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  pkg = acer.pkgs.openWebui;
  allowed = acer.config.nixpkgs.config.allowUnfreePredicate;
  env = acer.pkgs.python3.withPackages (ps: [ (ps.toPythonModule pkg) ]);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        open-webui-package =
          assert lib.assertMsg (
            pkg.version == "0.14.3"
          ) "open-webui-package: version ${pkg.version}, not 0.14.3";
          assert lib.assertMsg (
            pkg.drvPath == ((inputs.open-webui.overlays.default acer.pkgs { }).open-webui.override {
              buildNpmPackage = args: acer.pkgs.buildNpmPackage (args // { preferLocalBuild = true; });
            }).drvPath
          ) "open-webui-package: the overlay's openWebui is not the fork's package";
          assert lib.assertMsg pkg.frontend.preferLocalBuild
            "open-webui-package: the frontend may leave acer for a smaller builder";
          assert lib.assertMsg (
            "${pkg.drvAttrs.src}" == "${import "${inputs.open-webui}/nix/source.nix" { inherit lib; }}"
          ) "open-webui-package: the source is not the fork's tree";
          assert lib.assertMsg (!pkg.meta.license.free) "open-webui-package: the licence is no longer unfree";
          assert lib.assertMsg (
            !acer.config.nixpkgs.config.allowUnfree
            && allowed pkg
            && !allowed { pname = "open-webui-unlisted"; }
          ) "open-webui-package: open-webui is not opted in by name alone";
          assert lib.assertMsg (
            !(builtins.tryEval pkgs.openWebui.drvPath).success
          ) "open-webui-package: a package set without the predicate evaluates open-webui";
          pkgs.runCommand "open-webui-package"
            {
              nativeBuildInputs = [ pkgs.ruff ];
            }
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../scripts/test-open-webui-package.py}
              export HOME="$TMPDIR/home" DATA_DIR="$TMPDIR/data" PYTHONDONTWRITEBYTECODE=1
              export WEBUI_SECRET_KEY=open-webui-package-check STATIC_DIR="$TMPDIR/static"
              export FRONTEND_BUILD_DIR=${pkg.frontend}/share/open-webui
              mkdir -p "$HOME" "$DATA_DIR"
              ${env}/bin/python3 -I ${../scripts/test-open-webui-package.py} ${pkg} ${pkg.frontend}
              touch $out
            '';
      };
    };
}
