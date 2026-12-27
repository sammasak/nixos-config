{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  inherit (config.sam.fleet) edge hosts;
  cfg = config.homelab.assistant.machines;
  keyDir = "/var/lib/assistant-machines";
  keyFile = "${keyDir}/id_ed25519";
  firstPort = 8100;
  ports = lib.listToAttrs (
    lib.imap0 (i: h: lib.nameValuePair h (firstPort + i)) (lib.sort lib.lessThan cfg.hosts)
  );
  unit = h: "assistant-machine-${h}";
  each = f: lib.listToAttrs (map (h: lib.nameValuePair (unit h) (f h)) cfg.hosts);
  nft = lib.getExe pkgs.nftables;
  table = pkgs.writeText "assistant-machines-port.nft" ''
    table inet assistant-machines-port
    delete table inet assistant-machines-port
    table inet assistant-machines-port {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport { ${
          lib.concatMapStringsSep ", " toString (lib.attrValues ports)
        } } meta skuid != { root, assistant } reject with tcp reset
      }
    }
  '';
  connection = h: {
    id = h;
    name = h;
    enabled = true;
    url = "http://127.0.0.1:${toString ports.${h}}";
    path = "/openapi.json";
    key = config.homelab.openTerminal.apiKey;
    auth_type = "bearer";
    forward_cookies = false;
    config = { };
  };
in
{
  imports = [ ./open-terminal.nix ];

  options.homelab.assistant.machines = {
    hosts = mkOption {
      type = types.listOf (types.enum (lib.attrNames hosts));
      default = [ ];
      description = "The fleet hosts the assistant's Machines menu reaches, each an Open Terminal server there (modules/homelab/open-terminal.nix) over SSH with this host's assistant-machines key. Only hosts that never sleep: a host with a power window is never contacted outside it.";
    };
    connections = mkOption {
      type = types.listOf types.attrs;
      readOnly = true;
      default = map connection cfg.hosts;
      description = "Open WebUI's MACHINE_CONNECTIONS, one per host on its loopback forward: no access_grants, so only an admin uses it (open_webui.utils.access_control, has_connection_access), and no open_webui_access, so no tunnel back into Open WebUI (open_webui.utils.machines.tunnel).";
    };
    ports = mkOption {
      type = types.attrsOf types.port;
      readOnly = true;
      default = ports;
      description = "The loopback port of each host's forward, which only root and the assistant user open.";
    };
  };

  config = lib.mkIf (config.homelab.assistant.enable && cfg.hosts != [ ]) {
    systemd = {
      slices.system-assistantmachines.sliceConfig.MemoryMax = "128M";
      services = {
        assistant-machines-key = {
          description = "Generate the assistant's own SSH key for the Machines menu, once, on this host";
          wantedBy = [ "multi-user.target" ];
          unitConfig.ConditionPathExists = "!${keyFile}";
          serviceConfig = {
            Type = "oneshot";
            ExecStart = "${lib.getExe' pkgs.openssh "ssh-keygen"} -q -t ed25519 -N \"\" -C assistant-machines@${edge} -f ${keyFile}";
            StateDirectory = baseNameOf keyDir;
            StateDirectoryMode = "0711";
            UMask = "0077";
            PrivateNetwork = true;
            PrivateTmp = true;
            ProtectSystem = "strict";
            ProtectHome = true;
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
          };
        };
        assistant-machines-port-firewall = {
          description = "Only root and the assistant open the Machines forwards on loopback";
          wantedBy = [ "multi-user.target" ];
          before = [ "assistant.service" ] ++ map (h: "${unit h}.socket") cfg.hosts;
          reloadIfChanged = true;
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = "${nft} -f ${table}";
            ExecReload = "${nft} -f ${table}";
            ExecStop = "${nft} destroy table inet assistant-machines-port";
          };
        };
      }
      // lib.mapAttrs' (n: v: lib.nameValuePair "${n}@" v) (
        each (h: {
          description = "Carry one Machines connection to Open Terminal on ${h} over SSH";
          after = [ "assistant-machines-key.service" ];
          serviceConfig = {
            ExecStart = "${lib.getExe' pkgs.openssh "ssh"} -F none -T -i %d/key -o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/dev/null -o GlobalKnownHostsFile=/etc/ssh/ssh_known_hosts -o ConnectTimeout=5 -o ServerAliveInterval=15 open-terminal@${hosts.${h}.address}";
            LoadCredential = "key:${keyFile}";
            DynamicUser = true;
            Slice = "system-assistantmachines.slice";
            StandardInput = "socket";
            StandardOutput = "socket";
            StandardError = "journal";
            IPAddressDeny = "any";
            IPAddressAllow = hosts.${h}.address;
            RestrictAddressFamilies = [
              "AF_INET"
              "AF_UNIX"
            ];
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
          };
        })
      );
      sockets = each (h: {
        description = "The assistant's Machines connection to ${h}";
        wantedBy = [ "sockets.target" ];
        listenStreams = [ "127.0.0.1:${toString ports.${h}}" ];
        socketConfig = {
          Accept = true;
          MaxConnections = 16;
        };
      });
    };

    assertions = [
      {
        assertion = config.networking.hostName == edge;
        message = "modules/homelab/assistant-machines.nix serves the assistant on sam.fleet.edge (${edge}), whose assistant-machines key the open-terminal users trust.";
      }
      {
        assertion = lib.all (h: !hosts.${h}.sleeps) cfg.hosts;
        message = "modules/homelab/assistant-machines.nix: ${
          toString (lib.filter (h: hosts.${h}.sleeps) cfg.hosts)
        } may be powered off; a host with a power window is not wired until its forward keeps to that window.";
      }
    ];
  };
}
