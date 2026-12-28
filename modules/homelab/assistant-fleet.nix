{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  inherit (config.sam.fleet) edge;
  cfg = config.homelab.assistant.fleet;
  checks = lib.attrNames config.homelab.fleetStatus.checks;
  targets = lib.filterAttrs (_: h: !h.sleeps) config.sam.fleet.hosts;
  sockets = "/run/fleet-status";
  pairs = lib.concatMap (host: map (check: { inherit host check; }) checks) (lib.attrNames targets);
  id = p: "${p.host}-${p.check}";
  each = f: lib.listToAttrs (map (p: lib.nameValuePair "fleet-status-${id p}" (f p)) pairs);
  nft = lib.getExe pkgs.nftables;
  table = pkgs.writeText "fleet-status-port.nft" ''
    table inet fleet-status-port
    delete table inet fleet-status-port
    table inet fleet-status-port {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport ${toString cfg.port} meta skuid != { root, assistant } reject with tcp reset
      }
    }
  '';
  sandbox = {
    Slice = "assistant-fleet.slice";
    OOMScoreAdjust = 500;
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    NoNewPrivileges = true;
    CapabilityBoundingSet = "";
    RestrictNamespaces = true;
    RestrictSUIDSGID = true;
    LockPersonality = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectControlGroups = true;
    SystemCallArchitectures = "native";
    SystemCallFilter = [
      "@system-service"
      "~@privileged"
    ];
    IPAddressDeny = "any";
  };
  spec = {
    openapi = "3.1.0";
    info = {
      title = "Fleet status";
      version = "1";
    };
    paths."/{host}-{check}".get = {
      operationId = "fleet_status";
      description = "Read one status check of the owner's NixOS host, read-only. uptime: uptime and load; failed: failed systemd units; generation: the running system's store path. msi-ms7758 and asus-b460m are not reachable.";
      parameters = [
        {
          name = "host";
          "in" = "path";
          required = true;
          schema = {
            type = "string";
            enum = lib.attrNames targets;
          };
        }
        {
          name = "check";
          "in" = "path";
          required = true;
          schema = {
            type = "string";
            enum = checks;
          };
        }
      ];
    };
  };
in
{
  options.homelab.assistant.fleet.port = mkOption {
    type = types.port;
    default = 8097;
    readOnly = true;
    description = "The loopback port of the fleet status tool server (webhook), which only root and the assistant user open.";
  };

  config = {
    sam.memory.expendable."assistant-fleet.slice" =
      "the assistant's fleet status tool: stateless, so a kill fails one status read and the next call starts afresh; the assistant keeps answering";

    homelab.assistant.toolServers.fleet = {
      type = "openapi";
      url = "http://127.0.0.1:${toString cfg.port}/hooks";
      spec = builtins.toJSON spec;
      name = "Fleet status";
      description = "Read-only status of the owner's always-on hosts.";
    };

    services.webhook = {
      enable = true;
      ip = "127.0.0.1";
      inherit (cfg) port;
      verbose = false;
      hooks = lib.listToAttrs (
        map (
          p:
          lib.nameValuePair (id p) {
            execute-command = lib.getExe pkgs.socat;
            pass-arguments-to-command =
              map
                (name: {
                  source = "string";
                  inherit name;
                })
                [
                  "-u"
                  "UNIX-CONNECT:${sockets}/${id p}.sock"
                  "STDOUT"
                ];
            include-command-output-in-response = true;
            http-methods = [ "GET" ];
            response-headers = [
              {
                name = "Content-Type";
                value = "text/plain";
              }
            ];
          }
        ) pairs
      );
    };

    systemd = {
      slices.assistant-fleet.sliceConfig.MemoryMax = "96M";
      services = {
        webhook.serviceConfig = sandbox // {
          IPAddressAllow = "localhost";
          RestrictAddressFamilies = [
            "AF_INET"
            "AF_INET6"
            "AF_UNIX"
          ];
        };
        fleet-status-port-firewall = {
          description = "Only root and the assistant open the fleet status port on loopback";
          wantedBy = [ "multi-user.target" ];
          before = [ "webhook.service" ];
          reloadIfChanged = true;
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = "${nft} -f ${table}";
            ExecReload = "${nft} -f ${table}";
            ExecStop = "${nft} destroy table inet fleet-status-port";
          };
        };
      }
      // lib.mapAttrs' (n: v: lib.nameValuePair "${n}@" v) (
        each (p: {
          description = "Read ${p.check} on ${p.host} over its read-only SSH key";
          serviceConfig = sandbox // {
            ExecStart = "-${lib.getExe' pkgs.openssh "ssh"} -F none -T -i %d/key -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/dev/null -o GlobalKnownHostsFile=/etc/ssh/ssh_known_hosts -o ConnectTimeout=5 fleet-status-${p.check}@${targets.${p.host}.address}";
            LoadCredential = "key:/etc/ssh/ssh_host_ed25519_key";
            DynamicUser = true;
            StandardInput = "null";
            StandardOutput = "socket";
            StandardError = "socket";
            RuntimeMaxSec = 20;
            CollectMode = "inactive-or-failed";
            IPAddressAllow = targets.${p.host}.address;
            RestrictAddressFamilies = [
              "AF_INET"
              "AF_UNIX"
            ];
          };
        })
      );
      sockets = each (p: {
        description = "The ${p.check} check of ${p.host}, for the fleet status tool server";
        wantedBy = [ "sockets.target" ];
        listenStreams = [ "${sockets}/${id p}.sock" ];
        socketConfig = {
          Accept = true;
          MaxConnections = 1;
          SocketUser = "root";
          SocketGroup = config.services.webhook.group;
          SocketMode = "0660";
        };
      });
    };

    assertions = [
      {
        assertion = config.networking.hostName == edge && config.homelab.assistant.enable;
        message = "modules/homelab/assistant-fleet.nix serves the assistant on sam.fleet.edge (${edge}), whose host key the fleet-status users trust; import it there, with homelab.assistant.enable.";
      }
      {
        assertion = config.users.users ? fleet-status-uptime;
        message = "modules/homelab/assistant-fleet.nix: ${edge} is one of the targets, so it imports modules/homelab/fleet-status.nix too.";
      }
      {
        assertion = lib.all (h: h.power == null) (lib.attrValues targets);
        message = "modules/homelab/assistant-fleet.nix reaches only hosts with no power window; a host that sleeps is never contacted.";
      }
    ];
  };
}
