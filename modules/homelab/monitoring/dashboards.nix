# The provisioned dashboards, parsed, with their host variables filled from sam.fleet.hosts: a dashboard declares
# `{"name": "node", "type": "custom"}` and gets the fleet's hosts as its options, so no dashboard
# lists a host by hand. `dashboards` is what grafana.nix provisions; flake-modules/grafana-dashboards-check.nix checks
# them and seeds `render`.
{ lib, hosts }:
let
  inherit (import ./lib.nix { inherit lib; }) jsonFiles;
  hostNames = lib.attrNames hosts;
  fillHosts =
    f: v:
    assert lib.assertMsg (v.type or null == "custom" && !(v ? query || v ? options || v ? current))
      "dashboards/${f}: variable ${v.name} is filled from sam.fleet.hosts; declare it as {\"name\": \"${v.name}\", \"type\": \"custom\"} without query, options or current";
    v
    // {
      query = lib.concatStringsSep "," hostNames;
      options = map (h: {
        text = h;
        value = h;
        selected = false;
      }) hostNames;
      current =
        if v.multi or false then
          {
            text = [ "All" ];
            value = [ "$__all" ];
          }
        else
          {
            text = lib.head hostNames;
            value = lib.head hostNames;
          };
    };
  render =
    f: d:
    d
    // lib.optionalAttrs (d ? templating) {
      templating = d.templating // {
        list = map (v: if v.name == "node" then fillHosts f v else v) d.templating.list;
      };
    };
in
{
  inherit render;
  dashboards = lib.mapAttrs render (jsonFiles ./dashboards);
}
