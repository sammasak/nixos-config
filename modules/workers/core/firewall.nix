{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.devEnvironments;
  running = lib.filter (n: !cfg.instances.${n}.paused) (lib.attrNames cfg.instances);
  octet = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
  cidr = types.strMatching "${octet}\\.${octet}\\.${octet}\\.${octet}/([0-9]|[12][0-9]|3[0-2])";
  lanCaches = lib.filter (m: m != null) (
    map (builtins.match "http://([0-9.]+):([0-9]+)/?") config.nix.settings.substituters
  );
  guarded = cfg.blockedNetworks != [ ] && running != [ ];
  guardChain = hook: rules: ''
    chain ${hook} {
      type filter hook ${hook} priority filter; policy accept;
      iifname != "ve-*" accept
      ${lib.concatStringsSep "\n  " rules}
    }
  '';
  cacheRules = map (m: "ip daddr ${lib.head m} tcp dport ${lib.last m} accept") lanCaches;
  applyGuard = ''
    ${lib.getExe pkgs.nftables} -f - <<'EOF'
    add table inet dev-environments
    delete table inet dev-environments
    table inet dev-environments {
    ${guardChain "forward" (
      [
        "meta nfproto ipv6 drop"
        "meta l4proto { tcp, udp } th dport 53 accept"
      ]
      ++ cacheRules
      ++ map (c: "ip daddr ${c} drop") cfg.blockedNetworks
    )}
    ${guardChain "input" (
      [
        "meta l4proto ipv6-icmp accept"
        "meta nfproto ipv4 meta l4proto { tcp, udp } th dport 53 accept"
      ]
      ++ cacheRules
      ++ [ "ct state new drop" ]
    )}
    }
    EOF
  '';
in
{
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
    (lib.mkIf guarded {
      systemd.services = {
        dev-environments-firewall = {
          description = "Keep the dev environments off blockedNetworks and their host";
          wantedBy = [ "multi-user.target" ];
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
      // lib.genAttrs (map (n: "container@${n}") running) (_: {
        requires = [ "dev-environments-firewall.service" ];
        after = [ "dev-environments-firewall.service" ];
      });
    })
  ];
}
