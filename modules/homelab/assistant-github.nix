{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.assistant;
  gh = cfg.github;
  port = 8096;
  pinnedArgs = [
    "stdio"
    "--read-only"
    "--lockdown-mode"
    "--toolsets=issues,pull_requests,repos"
  ];
  servers =
    token:
    builtins.toJSON {
      mcpServers.github = {
        command = lib.getExe pkgs.github-mcp-server;
        inherit (gh) args;
        env.GITHUB_PERSONAL_ACCESS_TOKEN = token;
      };
    };
  dns = lib.findFirst (p: p.port == 53) null config.sam.fleet.public;
in
{
  options.homelab.assistant.github = {
    configFile = mkOption {
      type = types.nullOr (types.strMatching "/.+");
      default = null;
      description = "mcp-proxy's named server config outside the store, root-owned, with the owner's read-only GitHub token in github-mcp-server's environment; set by modules/homelab/assistant-secrets.nix from secrets/github/assistant-read.yaml when that file exists, and without it there is no GitHub server, connection or port.";
    };
    args = mkOption {
      type = types.listOf types.str;
      default = pinnedArgs;
      internal = true;
      description = "github-mcp-server's arguments; an assertion holds them to the pinned read-only set.";
    };
    servers = mkOption {
      type = types.functionTo types.str;
      default = servers;
      readOnly = true;
      internal = true;
      description = "mcp-proxy's named server config for a token: the sops template's content, or a test's fixture.";
    };
  };

  config = lib.mkMerge [
    (lib.mkIf (cfg.enable && gh.configFile != null) {
      homelab.assistant.toolServers.github = {
        name = "GitHub";
        description = "Read-only issues, pull requests and file contents of the repositories the owner's token can read";
        type = "mcp";
        url = "http://127.0.0.1:${toString port}/servers/github/mcp";
        functions = [
          "get_file_contents"
          "issue_read"
          "list_issues"
          "list_pull_requests"
          "pull_request_read"
        ];
      };

      sam.memory.expendable."assistant-github.slice" =
        "the assistant's GitHub tool: stateless, so a kill fails one GitHub read and the unit restarts; the assistant keeps answering";

      systemd.slices.assistant-github.sliceConfig.MemoryMax = "128M";

      systemd.services.assistant-github = {
        description = "github-mcp-server, read-only, behind mcp-proxy on loopback for the assistant";
        wantedBy = [ "multi-user.target" ];
        after = [
          "network.target"
          "assistant-port-firewall.service"
        ];
        before = [ "assistant.service" ];
        serviceConfig = {
          ExecStart = "${lib.getExe pkgs.mcp-proxy} --host 127.0.0.1 --port ${toString port} --named-server-config %d/servers";
          LoadCredential = "servers:${gh.configFile}";
          DynamicUser = true;
          Restart = "on-failure";
          RestartSec = 5;
          Slice = "assistant-github.slice";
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
          IPAddressAllow = [
            "localhost"
          ]
          ++ lib.optional (dns != null) config.sam.fleet.hosts.${dns.host}.address;
          IPAddressDeny = [
            "0.0.0.0/8"
            "10.0.0.0/8"
            "100.64.0.0/10"
            "169.254.0.0/16"
            "172.16.0.0/12"
            "192.168.0.0/16"
            "224.0.0.0/4"
            "fc00::/7"
            "fe80::/10"
            "ff00::/8"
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

      assertions = [
        {
          assertion = !lib.hasPrefix builtins.storeDir gh.configFile;
          message = "homelab.assistant.github.configFile holds the owner's GitHub token and must lie outside the Nix store.";
        }
        {
          assertion = gh.args == pinnedArgs;
          message = "homelab.assistant.github: github-mcp-server's arguments ${toString gh.args} differ from the pinned read-only set ${toString pinnedArgs}: the assistant reads issues, pull requests and contents and writes nothing.";
        }
      ];
    })
  ];
}
