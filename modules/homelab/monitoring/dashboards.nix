# The provisioned dashboards, parsed, with `node` filled from sam.fleet.hosts: a dashboard declares it as a custom
# multi variable with includeAll and gets the fleet's hosts as options, so no dashboard lists a host by hand.
# grafana.nix provisions `dashboards`; flake-modules/grafana-dashboards-check.nix renders its seeds with `render`.
{ lib, hosts }:
let
  inherit (import ./lib.nix { inherit lib; }) jsonFiles;
  hostNames = lib.attrNames hosts;
  fillHosts =
    f: v:
    assert lib.assertMsg
      (
        v.type or null == "custom"
        && v.multi or false
        && v.includeAll or false
        && !(v ? query || v ? options || v ? current)
      )
      "dashboards/${f}: variable node is filled from sam.fleet.hosts; declare it as {\"name\": \"node\", \"type\": \"custom\", \"multi\": true, \"includeAll\": true} without query, options or current";
    v
    // {
      query = lib.concatStringsSep "," hostNames;
      options = map (h: {
        text = h;
        value = h;
        selected = false;
      }) hostNames;
      current = {
        text = [ "All" ];
        value = [ "$__all" ];
      };
    };
  noData = {
    type = "special";
    options = {
      match = "null+nan";
      result.color = "text";
    };
  };
  marksNoData = lib.any (
    m: m.type or null == "special" && lib.hasPrefix "null" (m.options.match or "")
  );
  inherit (import ./rules/limits { inherit lib; }) panel;
  greyWhenEmpty =
    q:
    let
      p = panel q;
    in
    p
    // lib.optionalAttrs (p ? panels) { panels = map greyWhenEmpty p.panels; }
    //
      lib.optionalAttrs
        (
          lib.elem (p.type or null) [
            "stat"
            "bargauge"
          ]
          && !marksNoData (p.fieldConfig.defaults.mappings or [ ])
        )
        {
          fieldConfig = lib.recursiveUpdate (p.fieldConfig or { }) {
            defaults.mappings = (p.fieldConfig.defaults.mappings or [ ]) ++ [ noData ];
          };
        };
  render =
    f: d:
    d
    // lib.optionalAttrs (d ? panels) { panels = map greyWhenEmpty d.panels; }
    // lib.optionalAttrs (d ? templating) {
      templating = d.templating // {
        list = map (v: if v.name == "node" then fillHosts f v else v) d.templating.list;
      };
    };
in
{
  inherit render;
  dashboards = import ./dashboard-descriptions.nix { inherit lib; } (
    lib.mapAttrs render (
      jsonFiles ./dashboards
      // {
        "factory-limits.json" = import ./dashboards/factory-limits.nix { inherit lib; };
        "factory-throughput.json" = import ./dashboards/factory-throughput.nix { inherit lib; };
        "factory-map.json" = import ./dashboards/factory-map.nix { inherit lib; };
        "factory-workers.json" = import ./dashboards/factory-workers.nix { inherit lib; };
        "factory-work-item.json" = import ./dashboards/factory-work-item.nix { inherit lib; };
        "home.json" = import ./dashboards/home.nix { inherit lib; };
        "project.json" = import ./dashboards/project.nix { inherit lib; } { };
      }
    )
  );
}
