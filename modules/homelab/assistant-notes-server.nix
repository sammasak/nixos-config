{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant.notes;
  inherit (config.sam.fleet) hosts;
  listener = config.sam.fleet.listeners.assistant-notes;
  callers = lib.concatMap (h: [ hosts.${h}.address ] ++ hosts.${h}.extraAddresses) listener.from;
in
{
  options.homelab.assistant.notes.serve =
    lib.mkEnableOption "the assistant's notes tool server, mcp-server-filesystem read-only over homelab.assistant.notes.directory, on this host's LAN address at sam.fleet.listeners.assistant-notes; the kernel admits only that listener's callers (IPAddressAllow), as the firewall does (modules/core/network.nix)";

  config = lib.mkIf cfg.serve {
    assertions = [
      {
        assertion = options.homelab.assistant ? notes && options.homelab.assistant.notes ? directory;
        message = "homelab.assistant.notes.serve: the notes server needs homelab.assistant.notes.directory, declared by modules/homelab/assistant-notes.nix through fleetModules.";
      }
      {
        assertion = listener.host == config.networking.hostName;
        message = "homelab.assistant.notes.serve is set on ${config.networking.hostName}, but sam.fleet.listeners.assistant-notes is served by ${listener.host}; the firewall rule and the assistant's URL follow the listener, so move the listener with the server.";
      }
    ];

    sam.memory.expendable."assistant-notes.slice" =
      "the assistant's notes tool: stateless and read-only, so a kill fails one notes read on acer's assistant and the unit restarts; the assistant keeps answering";

    systemd.slices.assistant-notes.sliceConfig.MemoryMax = "144M";

    systemd.services.assistant-notes = {
      description = "mcp-server-filesystem, read-only, over the assistant's notes, for the assistant host only";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      environment = {
        HOST = hosts.${listener.host}.address;
        PORT = toString listener.port;
      };
      serviceConfig = {
        ExecStart = "${lib.getExe pkgs.mcp-server-filesystem} --transport streamable-http --read-only ${cfg.directory}";
        DynamicUser = true;
        Restart = "on-failure";
        RestartSec = 5;
        Slice = "assistant-notes.slice";
        OOMScoreAdjust = 500;
        IPAddressDeny = "any";
        IPAddressAllow = callers;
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
