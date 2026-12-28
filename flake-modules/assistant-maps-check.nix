{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  pkg = config.flake.nixosConfigurations.acer-swift.pkgs.openWebuiMaps;
  maps = lib.findFirst (c: c.info.id == "maps") null (
    builtins.fromJSON acer.systemd.services.assistant.environment.TOOL_SERVER_CONNECTIONS
  );
  unit = acer.systemd.services.assistant-maps;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-maps =
          assert lib.assertMsg (maps != null) "assistant-maps: acer's assistant has no maps tool server";
          assert lib.assertMsg (
            maps.type == "mcp"
            && maps.url == "http://127.0.0.1:8099/mcp"
            && maps.config.function_name_filter_list == "plan_trip,search_places,get_itinerary"
            && !(maps ? access_grants)
          ) "assistant-maps: the maps connection is not admin-only MCP on loopback 8099 with its three tools";
          assert lib.assertMsg (
            unit.serviceConfig.Slice == "assistant-maps.slice"
            && acer.systemd.slices.assistant-maps.sliceConfig.MemoryMax == "160M"
            && acer.sam.memory.expendable ? "assistant-maps.slice"
            && unit.serviceConfig.DynamicUser
          ) "assistant-maps: the server is not a DynamicUser in its own capped, expendable slice";
          pkgs.runCommand "assistant-maps" { } ''
            test -s ${pkg}/share/leaflet/leaflet.js
            test -s ${pkg}/share/leaflet/leaflet.css
            ${lib.getExe pkg} --help > /dev/null
            touch $out
          '';
      };
    };
}
