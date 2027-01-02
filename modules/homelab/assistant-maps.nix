{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  port = 8099;
  pkg = pkgs.openWebuiMaps;
  cities = pkgs.fetchurl {
    url = "https://download.geonames.org/export/dump/cities500.zip";
    hash = "sha256-0Ie9eQMHiYiQ3QwcsaySsDzoDCj2dwk0MOrlc0WvmCs=";
  };
  countries = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/ca96624a56bd078437bca8184e78163e5039ad19/geojson/ne_50m_admin_0_countries.geojson";
    hash = "sha256-PkWPwDatCmZBHywebKxJxde/uByxEjvFE7IlEaK3/es=";
  };
  localData = pkgs.runCommand "assistant-maps-local-data" { } ''
    ${lib.getExe pkgs.unzip} -q ${cities} cities500.txt
    ${lib.getExe pkgs.jq} -c 'walk(if type == "number" and . == floor then . + 1e-9 else . end)' ${countries} > countries.geojson
    ${lib.getExe' pkg "open-webui-maps-build-local"} cities500.txt countries.geojson $out
  '';
in
{
  config = lib.mkIf cfg.enable {
    homelab.assistant.toolServers.maps = {
      name = "Maps";
      description = "Travel planning on a map in the chat: find places, route between stops, keep a named itinerary. Local data only, nothing leaves the server: towns and cities worldwide from a gazetteer (no street addresses, sights or businesses), straight lines between stops with distances (no road routes, no travel times), country outlines under the pins";
      type = "mcp";
      url = "http://127.0.0.1:${toString port}/mcp";
      functions = [
        "plan_trip"
        "search_places"
        "get_itinerary"
      ];
    };

    sam.memory.expendable."assistant-maps.slice" =
      "the assistant's maps tool: a kill fails one map answer and the unit restarts; trips are on disk";

    systemd.slices.assistant-maps.sliceConfig.MemoryMax = "144M";

    systemd.services.assistant-maps = {
      description = "Maps MCP server for the assistant on loopback, local data only, every public map provider off and egress denied";
      wantedBy = [ "multi-user.target" ];
      after = [ "assistant-port-firewall.service" ];
      before = [ "assistant.service" ];
      serviceConfig = {
        ExecStart = lib.escapeShellArgs [
          (lib.getExe pkg)
          "--port"
          (toString port)
          "--db"
          "/var/lib/assistant-maps/maps.db"
          "--leaflet"
          "${pkg}/share/leaflet"
          "--local-data"
          localData
        ];
        DynamicUser = true;
        StateDirectory = "assistant-maps";
        StateDirectoryMode = "0700";
        Restart = "on-failure";
        RestartSec = 5;
        Slice = "assistant-maps.slice";
        OOMScoreAdjust = 500;
        IPAddressDeny = "any";
        IPAddressAllow = "localhost";
        MemoryDenyWriteExecute = true;
        UMask = "0077";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        PrivateUsers = true;
        DevicePolicy = "closed";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        AmbientCapabilities = "";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        ProtectClock = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectControlGroups = true;
        ProtectProc = "invisible";
        ProcSubset = "pid";
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged"
        ];
      };
    };
  };
}
