{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.devEnvironments;
  octet = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
  cidr = types.strMatching "${octet}\\.${octet}\\.${octet}\\.${octet}/([0-9]|[12][0-9]|3[0-2])";
  lanCaches = lib.filter (m: m != null) (
    map (builtins.match "http://([0-9.]+):([0-9]+)/?") config.nix.settings.substituters
  );
  guarded = cfg.blockedNetworks != [ ] && cfg.instances != { };
  hostPorts = lib.sort lib.lessThan (lib.unique (map (n: cfg.egress.${n}.port) cfg.hostEgress));
  listenerPorts = lib.unique (lib.concatMap (l: l.ports) cfg.egressListeners);
  setOf = ports: "{ ${lib.concatMapStringsSep ", " toString ports} }";
  guardChain = hook: first: rules: ''
    chain ${hook} {
      type filter hook ${hook} priority filter; policy accept;
      ${lib.concatMapStrings (r: "${r}\n  ") first}iifname != "ve-*" accept
      ${lib.concatStringsSep "\n  " rules}
    }
  '';
  cacheRules = map (m: "ip daddr ${lib.head m} tcp dport ${lib.last m} accept") lanCaches;
  applyGuard = ''
    ${lib.getExe pkgs.nftables} -f - <<'EOF'
    add table inet dev-environments
    delete table inet dev-environments
    table inet dev-environments {
    ${lib.optionalString guarded (
      guardChain "forward" [ ] (
        [
          "meta nfproto ipv6 drop"
          "meta l4proto { tcp, udp } th dport 53 accept"
        ]
        ++ cacheRules
        ++ map (c: "ip daddr ${c} drop") cfg.blockedNetworks
      )
    )}
    ${lib.optionalString (hostPorts != [ ]) ''
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport ${setOf hostPorts} meta skuid != ${toString cfg.uid} reject
      }
    ''}
    ${lib.optionalString guarded (
      guardChain "input"
        (lib.optional (
          listenerPorts != [ ]
        ) "ip daddr 10.233.0.0/16 tcp dport ${setOf listenerPorts} iifname != \"ve-*\" drop")
        (
          [
            "meta l4proto ipv6-icmp accept"
            "meta nfproto ipv4 meta l4proto { tcp, udp } th dport 53 accept"
          ]
          ++ cacheRules
          ++ map (
            l: "iifname \"${l.veth}\" ip daddr ${l.hostAddress} tcp dport ${setOf l.ports} accept"
          ) cfg.egressListeners
          ++ [ "ct state new drop" ]
        )
    )}
    }
    EOF
  '';
in
{
  options.services.devEnvironments.egressListeners = mkOption {
    internal = true;
    type = types.listOf (
      types.submodule {
        options = {
          veth = mkOption {
            type = types.str;
            description = "The host side of the instance's veth, ve-<name>.";
          };
          hostAddress = mkOption {
            type = types.str;
            description = "Its address, 10.233.<index>.1, where the instance's egress sites listen.";
          };
          ports = mkOption {
            type = types.listOf types.port;
            description = "The ports of the instance's egress sites.";
          };
        };
      }
    );
    default = [ ];
    description = "Each egressed instance's listener (modules/workers/core.nix): the input chain drops these ports to 10.233.0.0/16 from anything but a veth, then admits each instance to its own address and ports only (ADR 0067).";
  };

  options.services.devEnvironments.blockedNetworks = mkOption {
    type = types.listOf cidr;
    default = [ ];
    example = [ "192.168.10.0/24" ];
    description = "Networks the instances cannot reach through the host, and with any set not the host itself either, DNS (port 53) and the host's `http://<address>:<port>` substituters excepted; not with networking.nftables.flushRuleset.";
  };

  config = lib.mkMerge [
    (lib.mkIf (cfg.instances != { }) {
      assertions = [
        {
          assertion =
            cfg.blockedNetworks == [ ]
            || !(config.networking.nftables.enable && config.networking.nftables.flushRuleset);
          message = "services.devEnvironments.blockedNetworks cannot be used with networking.nftables.flushRuleset, which drops the guests' table.";
        }
      ];
    })
    (lib.mkIf (guarded || hostPorts != [ ]) {
      systemd.services = {
        dev-environments-firewall = {
          description = "Keep the dev environments off blockedNetworks and their host, and the host's own egress listeners (hostEgress) to its user";
          wantedBy = [ "multi-user.target" ];
          onFailure = lib.optional (cfg.alert != null) "dev-env-alert@%n.service";
          reloadIfChanged = true;
          script = applyGuard;
          reload = applyGuard;
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStop = "${lib.getExe pkgs.nftables} destroy table inet dev-environments";
          };
        };
      }
      // lib.genAttrs (map (n: "container@${n}") (lib.attrNames cfg.instances)) (_: {
        requires = [ "dev-environments-firewall.service" ];
        after = [ "dev-environments-firewall.service" ];
      });
    })
  ];
}
