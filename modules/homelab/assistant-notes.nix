sources:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  port = 8098;
  markdown =
    name: src: top:
    builtins.path {
      name = "assistant-notes-${name}";
      path = src;
      filter =
        path: type:
        let
          rel = lib.removePrefix "${toString src}/" (toString path);
        in
        if type == "directory" then
          rel == "docs" || lib.hasPrefix "docs/" rel
        else
          lib.hasSuffix ".md" rel && (lib.hasPrefix "docs/" rel || top rel);
    };
  notes = pkgs.runCommand "assistant-notes" { } (
    ''
      mkdir $out
    ''
    + lib.concatStrings (
      lib.mapAttrsToList (name: s: ''
        cp -r --no-preserve=mode ${markdown name s.src s.top} $out/${name}
      '') sources
    )
  );
in
{
  options.homelab.assistant.notes = {
    enable = lib.mkEnableOption "the assistant's read-only notes: mcp-server-filesystem over the Markdown docs of this flake and the owner's pinned inputs, built into the store at each deploy (docs/adr/0105-assistant-notes-and-calendar.md, slice 1)";
    directory = lib.mkOption {
      type = lib.types.package;
      default = notes;
      defaultText = lib.literalMD "the Markdown under `docs/` and the top-level files of each source, one directory per source";
      description = "The notes directory the server reads; a test passes acer's.";
    };
  };

  config = lib.mkIf cfg.notes.enable {
    assertions = [
      {
        assertion = cfg.enable or false;
        message = "homelab.assistant.notes.enable needs homelab.assistant.enable: the notes server is a tool of the assistant on the same host.";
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
