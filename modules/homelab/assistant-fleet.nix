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
  systemctl = lib.getExe' config.systemd.package "systemctl";
  targets = lib.filterAttrs (_: h: !h.sleeps || h.power != null) config.sam.fleet.hosts;
  windowed = lib.filterAttrs (_: h: h.power != null && h.alwaysOnUntilOwnerSays == null) targets;
  side = host: s: "fleet-status-${host}-${s}";
  sockets = "/run/fleet-status";
  pairs = lib.concatMap (host: map (check: { inherit host check; }) checks) (lib.attrNames targets);
  id = p: "${p.host}-${p.check}";
  each = f: lib.listToAttrs (map (p: lib.nameValuePair "fleet-status-${id p}" (f p)) pairs);
  eachOff =
    f:
    lib.listToAttrs (
      map (p: lib.nameValuePair "fleet-status-${id p}-off" (f p)) (
        lib.filter (p: windowed ? ${p.host}) pairs
      )
    );
  eachWindow =
    f:
    lib.concatMapAttrs (
      host: h: lib.mapAttrs' (s: lib.nameValuePair (side host s)) (f host h)
    ) windowed;
  socket = p: {
    listenStreams = [ "${sockets}/${id p}.sock" ];
    socketConfig = {
      Accept = true;
      MaxConnections = 1;
      SocketUser = "root";
      SocketGroup = config.services.webhook.group;
      SocketMode = "0660";
    };
  };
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
      description = "Read one status check of the owner's NixOS host, read-only. uptime: uptime and load; failed: failed systemd units; generation: the running system's store path; factory: the software factory's metrics (item counts by state, worker slots, WIP batches, PRs awaiting a live check, unattended merges, PRs merged in 24 h, the picker's last tick), answered by lenovo-21CB001PMX only.${
        lib.concatMapStrings (
          host:
          " ${host} is read only inside its power window (${
             lib.concatStringsSep ", " (lib.toList windowed.${host}.power.wake)
           } to ${windowed.${host}.power.off}); outside it every check answers off and the host is not contacted."
        ) (lib.attrNames windowed)
      }";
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
    description = "The loopback port of the fleet status tool server (webhook), which only root and the assistant user open (modules/homelab/assistant-port.nix).";
  };

  config = {
    sam.memory.expendable."assistant-fleet.slice" =
      "the assistant's fleet status tool: stateless, so a kill fails one status read and the next call starts afresh; the assistant keeps answering";

    homelab.assistant.toolServers.fleet = {
      type = "openapi";
      url = "http://127.0.0.1:${toString cfg.port}/hooks";
      spec = builtins.toJSON spec;
      name = "Fleet status";
      description = "Read-only status of the owner's hosts.";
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
        webhook.after = [ "assistant-port-firewall.service" ];
        webhook.serviceConfig = sandbox // {
          IPAddressAllow = [ "localhost" ];
          RestrictAddressFamilies = [
            "AF_INET"
            "AF_INET6"
            "AF_UNIX"
          ];
        };
      }
      // eachWindow (
        host: _: {
          boot = {
            description = "Answer off for ${host}'s checks from boot until its next power-on time";
            wantedBy = [ "multi-user.target" ];
            restartIfChanged = false;
            serviceConfig = {
              Type = "oneshot";
              RemainAfterExit = true;
              ExecStart = "${systemctl} start --no-block ${side host "off"}.target";
            };
          };
        }
      )
      // lib.mapAttrs' (n: v: lib.nameValuePair "${n}@" v) (
        eachOff (p: {
          description = "Answer off for ${p.check} on ${p.host}, outside its power window, without contacting it";
          serviceConfig = sandbox // {
            ExecStart = "${lib.getExe' pkgs.coreutils "echo"} off";
            DynamicUser = true;
            StandardInput = "null";
            StandardOutput = "socket";
            RuntimeMaxSec = 20;
            CollectMode = "inactive-or-failed";
            RestrictAddressFamilies = [ "AF_UNIX" ];
          };
        })
        // each (p: {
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
      sockets =
        each (
          p:
          socket p
          // {
            description = "The ${p.check} check of ${p.host}, for the fleet status tool server";
          }
          // (
            if windowed ? ${p.host} then
              {
                wantedBy = [ "${side p.host "on"}.target" ];
                after = [ "fleet-status-${id p}-off.socket" ];
                conflicts = [ "fleet-status-${id p}-off.socket" ];
              }
            else
              { wantedBy = [ "sockets.target" ]; }
          )
        )
        // eachOff (
          p:
          socket p
          // {
            description = "The ${p.check} check of ${p.host} outside its power window: it answers off";
            wantedBy = [ "${side p.host "off"}.target" ];
          }
        );
      targets = eachWindow (
        host: _: {
          on = {
            description = "Read ${host}'s checks over SSH, inside its power window";
            conflicts = [ "${side host "off"}.target" ];
          };
          off.description = "Answer off for ${host}'s checks, outside its power window";
        }
      );
      timers = eachWindow (
        host: h: {
          on = {
            description = "Read ${host}'s checks from its power-on time";
            wantedBy = [ "timers.target" ];
            timerConfig = {
              OnCalendar = h.power.wake;
              Unit = "${side host "on"}.target";
            };
          };
          off = {
            description = "Answer off for ${host}'s checks from its power-off time";
            wantedBy = [ "timers.target" ];
            timerConfig = {
              OnCalendar = h.power.off;
              Unit = "${side host "off"}.target";
            };
          };
        }
      );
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
        assertion = lib.all (
          p:
          windowed ? ${p.host}
          -> config.systemd.sockets."fleet-status-${id p}".wantedBy == [ "${side p.host "on"}.target" ]
        ) pairs;
        message = "modules/homelab/assistant-fleet.nix: a host with a power window (sam.fleet.hosts.<h>.power) is read over SSH only once its power-on timer starts fleet-status-<h>-on.target; at boot and from its power-off time its checks answer off, so it is never contacted outside its window.";
      }
    ];
  };
}
