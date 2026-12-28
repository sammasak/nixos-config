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
in
{
  config = lib.mkIf cfg.enable {
    homelab.assistant.toolServers.maps = {
      name = "Maps";
      description = "Travel planning on OpenStreetMap: find places, route between stops, show pins and the route on a map in the chat, keep a named itinerary";
      type = "mcp";
      url = "http://127.0.0.1:${toString port}/mcp";
      functions = [
        "plan_trip"
        "search_places"
        "get_itinerary"
      ];
    };

    sam.memory.expendable."assistant-maps.slice" =
      "the assistant's maps tool: a kill fails one map answer and the unit restarts; trips and the geocode cache are on disk";

    systemd.slices.assistant-maps.sliceConfig.MemoryMax = "160M";

    systemd.services.assistant-maps = {
      description = "Maps MCP server for the assistant on loopback; its code calls only nominatim.openstreetmap.org and routing.openstreetmap.de";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [
        "network-online.target"
        "assistant-port-firewall.service"
      ];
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
        ];
        DynamicUser = true;
        StateDirectory = "assistant-maps";
        StateDirectoryMode = "0700";
        Restart = "on-failure";
        RestartSec = 5;
        Slice = "assistant-maps.slice";
        OOMScoreAdjust = 500;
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
