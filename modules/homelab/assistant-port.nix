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
  ports =
    map (s: lib.head (builtins.match "http://127[.]0[.]0[.]1:([0-9]+).*" s.url)) (
      lib.attrValues cfg.toolServers
    )
    ++ map toString cfg.backendPorts;
  table = pkgs.writeText "assistant-port.nft" ''
    table inet assistant-port
    delete table inet assistant-port
    table inet assistant-port {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport ${toString cfg.port} meta skuid != { ${lib.concatStringsSep ", " allowed} } reject with tcp reset${
          lib.optionalString (ports != [ ])
            "\n    ip daddr 127.0.0.1 tcp dport { ${lib.concatStringsSep ", " ports} } meta skuid != { root, assistant } reject with tcp reset"
        }
      }
    }
  '';
in
{
  options.homelab.assistant.backendPorts = lib.mkOption {
    type = lib.types.listOf lib.types.port;
    default = [ ];
    description = "Loopback ports of the assistant's own backend units that are not tool servers; like a tool server's port, only root and the assistant user open them.";
  };

  config = lib.mkIf cfg.enable {
    systemd.services.assistant-port-firewall = {
      description = "Only root and Caddy's user open homelab.assistant.port on loopback";
      wantedBy = [ "multi-user.target" ];
      before = [ "assistant.service" ];
      reloadIfChanged = true;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${nft} -f ${table}";
        ExecReload = "${nft} -f ${table}";
        ExecStop = "${nft} destroy table inet assistant-port";
      };
    };
  };
}
