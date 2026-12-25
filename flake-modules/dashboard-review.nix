{ config, lib, ... }:
let
  pi = config.flake.nixosConfigurations.black-pi.config;
in
{
  perSystem =
    {
      pkgs,
      system,
      self',
      ...
    }:
    let
      plugins = pkgs.linkFarm "dashboard-review-plugins" (
        map
          (name: {
            inherit name;
            path = pkgs.grafanaPlugins.${name};
          })
          [
            "prometheus"
            "loki"
          ]
      );
      json =
        name: value: pkgs.writeText name (builtins.unsafeDiscardStringContext (builtins.toJSON value));
      arguments = lib.concatStringsSep " " [
        "-I"
        "${../scripts/dashboard-review.py}"
        "${pkgs.grafana}"
        "${plugins}"
        "${json "dashboards.json" pi.homelab.grafana.dashboards}"
        "${json "datasources.json" pi.services.grafana.provision.datasources.settings.datasources}"
      ];
    in
    lib.optionalAttrs (system == "x86_64-linux") {
      packages.dashboard-review =
        pkgs.runCommand "dashboard-review"
          {
            nativeBuildInputs = [ pkgs.makeWrapper ];
            meta.mainProgram = "dashboard-review";
          }
          ''
            makeWrapper ${
              pkgs.python3.withPackages (ps: [ ps.playwright ])
            }/bin/python3 $out/bin/dashboard-review \
              --set PLAYWRIGHT_BROWSERS_PATH ${pkgs.playwright-driver.browsers} \
              --add-flags ${lib.escapeShellArg arguments}
          '';
      checks.dashboard-review =
        assert lib.assertMsg (pi.services.grafana.package.version == pkgs.grafana.version)
          "dashboard-review: black-pi runs Grafana ${pi.services.grafana.package.version}, the review Grafana ${pkgs.grafana.version}";
        pkgs.runCommand "dashboard-review-check" { } ''
          ${lib.getExe self'.packages.dashboard-review} "$PWD/shots" --check
          touch $out
        '';
    };
}
