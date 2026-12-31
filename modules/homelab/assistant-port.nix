{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  nft = lib.getExe pkgs.nftables;
  allowed = [ "root" ] ++ lib.optional config.services.caddy.enable config.services.caddy.user;
  servers = map (s: builtins.match "http://([0-9.]+):([0-9]+).*" s.url) (
    lib.attrValues cfg.toolServers
  );
  loopback = m: lib.head m == "127.0.0.1";
  ports = map lib.last (lib.filter loopback servers) ++ map toString cfg.backendPorts;
  remote = lib.unique (lib.filter (m: !loopback m) servers);
  table = pkgs.writeText "assistant-port.nft" ''
    table inet assistant-port
    delete table inet assistant-port
    table inet assistant-port {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport ${toString cfg.port} meta skuid != { ${lib.concatStringsSep ", " allowed} } reject with tcp reset${
          lib.optionalString (ports != [ ])
            "\n    ip daddr 127.0.0.1 tcp dport { ${lib.concatStringsSep ", " ports} } meta skuid != { root, assistant } reject with tcp reset"
        }${
          lib.concatMapStrings (
            m:
            "\n    ip daddr ${lib.head m} tcp dport ${lib.last m} meta skuid != { root, assistant } reject with tcp reset"
          ) remote
        }
      }
    }
  '';
in
{
  options.homelab.assistant = {
    backendPorts = lib.mkOption {
      type = lib.types.listOf lib.types.port;
      default = [ ];
      description = "Loopback ports of the assistant's own backend units that are not tool servers; like a tool server's port, only root and the assistant user open them.";
    };
    portTable = lib.mkOption {
      type = lib.types.package;
      default = table;
      internal = true;
      description = "The nft table assistant-port-firewall.service loads, whose text the assistant eval checks read.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.assistant-port-firewall = {
      description = "Only root and Caddy's user open homelab.assistant.port on loopback, and only root and the assistant user a tool server's port, on loopback or another host";
      wantedBy = [ "multi-user.target" ];
      before = [ "assistant.service" ];
      reloadIfChanged = true;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${nft} -f ${cfg.portTable}";
        ExecReload = "${nft} -f ${cfg.portTable}";
        ExecStop = "${nft} destroy table inet assistant-port";
      };
    };
  };
}
