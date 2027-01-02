{
  config,
  inputs,
  lib,
  ...
}:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  pkg = acer.pkgs.openWebuiMaps;
  server = builtins.readFile "${inputs.open-webui}/extensions/maps/open_webui_maps/server.py";
  flags = [
    "--geocoder"
    "--router"
    "--tiles"
    "--local-data"
  ];
  facts = {
    connections = lib.filter (c: c.info.id == "maps") (
      builtins.fromJSON acer.config.systemd.services.assistant.environment.TOOL_SERVER_CONNECTIONS
    );
    unit = acer.config.systemd.services.assistant-maps.serviceConfig;
    cap = acer.config.systemd.slices.assistant-maps.sliceConfig.MemoryMax;
    expendable = acer.config.sam.memory.expendable ? "assistant-maps.slice";
    assistantCap = acer.config.systemd.services.assistant.serviceConfig.MemoryMax;
    flags = lib.filter (f: lib.hasInfix ''"${f}"'' server) flags;
  };
  dataOf = unit: lib.last (lib.splitString " " unit.ExecStart);
  localData = dataOf facts.unit;
  execStart = lib.escapeShellArgs [
    (lib.getExe pkg)
    "--port"
    "8099"
    "--db"
    "/var/lib/assistant-maps/maps.db"
    "--leaflet"
    "${pkg}/share/leaflet"
  ];
  ok =
    f:
    f.connections == [
      {
        type = "mcp";
        url = "http://127.0.0.1:8099/mcp";
        path = "";
        auth_type = "none";
        key = "";
        config = {
          enable = true;
          function_name_filter_list = "plan_trip,search_places,get_itinerary";
        };
        info = {
          id = "maps";
          name = "Maps";
          inherit (acer.config.homelab.assistant.toolServers.maps) description;
        };
      }
    ]
    && f.flags == flags
    && f.unit.ExecStart == "${execStart} --local-data ${dataOf f.unit}"
    && lib.hasPrefix "${builtins.storeDir}/" (dataOf f.unit)
    && f.unit.DynamicUser
    && f.unit.Slice == "assistant-maps.slice"
    && f.unit.OOMScoreAdjust == 500
    && f.unit.IPAddressDeny == "any"
    && f.unit.IPAddressAllow == "localhost"
    && f.unit.MemoryDenyWriteExecute
    && !f.unit ? MemoryMax
    && f.cap == "144M"
    && f.expendable
    && f.assistantCap == "1920M";
  unitWith = attrs: facts // { unit = facts.unit // attrs; };
  seeds = {
    cap = facts // {
      cap = "160M";
    };
    dynamicUser = unitWith { DynamicUser = false; };
    egress = unitWith { IPAddressDeny = ""; };
    provider = unitWith {
      ExecStart = "${facts.unit.ExecStart} --geocoder https://nominatim.openstreetmap.org";
    };
    noLocal = unitWith { ExecStart = execStart; };
    mutableLocal = unitWith { ExecStart = "${execStart} --local-data /var/lib/assistant-maps/local"; };
    entry = facts // {
      connections = [ ];
    };
    granted = facts // {
      connections = map (c: c // { access_grants = [ ]; }) facts.connections;
    };
    oldPin = facts // {
      flags = [ ];
    };
    noLocalPin = facts // {
      flags = lib.remove "--local-data" flags;
    };
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-maps =
          assert lib.assertMsg (ok facts)
            "assistant-maps: acer's maps server is not the admin-only MCP connection on loopback 8099 with its three tools, local data only (--local-data, no provider flag, and the pinned fork's server has --geocoder, --router, --tiles and --local-data), egress denied to all but localhost, a DynamicUser in its own 144M expendable slice beside the assistant's 1920M";
          pkgs.runCommand "assistant-maps" { } ''
            test -s ${pkg}/share/leaflet/leaflet.js
            test -s ${pkg}/share/leaflet/leaflet.css
            ${lib.getExe pkg} --help > /dev/null
            test -s ${localData}/places.db
            test -s ${localData}/countries.geojson
            touch $out
          '';
        assistant-maps-seed =
          assert lib.assertMsg (lib.all (s: !ok s) (lib.attrValues seeds))
            "assistant-maps-seed: an altered cap, DynamicUser, egress deny, provider flag, missing local data, connection entry, access grant or fork pin still passes: ${
              toString (lib.attrNames (lib.filterAttrs (_: ok) seeds))
            }";
          pkgs.writeText "assistant-maps-seed" "ok";
        assistant-maps-vm = import ../tests/assistant-maps-vm.nix { acerPkgs = acer.pkgs; };
      };
    };
}
