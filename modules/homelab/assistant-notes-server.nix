{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  port = 8098;
in
{
  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = options.homelab.assistant ? notes && options.homelab.assistant.notes ? directory;
        message = "homelab.assistant: the notes server needs homelab.assistant.notes.directory, declared by modules/homelab/assistant-notes.nix through fleetModules.";
      }
    ];

    homelab.assistant.toolServers.notes = {
      name = "Notes";
      description = "Read-only project notes: the Markdown docs and ADRs of nixos-config and the owner's pinned repositories, as of acer's last deploy";
      type = "mcp";
      url = "http://127.0.0.1:${toString port}/mcp";
      functions = [
        "list_directory"
        "search_files"
        "read_text_file"
      ];
    };

    sam.memory.expendable."assistant-notes.slice" =
      "the assistant's notes tool: stateless and read-only, so a kill fails one notes read and the unit restarts; the assistant keeps answering";

    systemd.slices.assistant-notes.sliceConfig.MemoryMax = "128M";

    systemd.services.assistant-notes = {
      description = "mcp-server-filesystem, read-only, over the assistant's notes on loopback";
      wantedBy = [ "multi-user.target" ];
      after = [ "assistant-port-firewall.service" ];
      before = [ "assistant.service" ];
      environment = {
        HOST = "127.0.0.1";
        PORT = toString port;
      };
      serviceConfig = {
        ExecStart = "${lib.getExe pkgs.mcp-server-filesystem} --transport streamable-http --read-only ${cfg.notes.directory}";
        DynamicUser = true;
        Restart = "on-failure";
        RestartSec = 5;
        Slice = "assistant-notes.slice";
        OOMScoreAdjust = 500;
        IPAddressDeny = "any";
        IPAddressAllow = "localhost";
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
