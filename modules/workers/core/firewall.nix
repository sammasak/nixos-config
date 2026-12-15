{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.services.devEnvironments;
  octet = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])";
  cidr = types.strMatching "${octet}\\.${octet}\\.${octet}\\.${octet}/([0-9]|[12][0-9]|3[0-2])";
  lanCaches = map lib.head (
    lib.filter (m: m != null) (
      map (builtins.match "http://([0-9.]+):[0-9]+/?") config.nix.settings.substituters
    )
  );
in
{
  options.services.devEnvironments.blockedNetworks = mkOption {
    type = types.listOf cidr;
    default = [ ];
    example = [ "192.168.10.0/24" ];
    description = "Networks the instances cannot reach, IPv6 with any set, as IPAddressDeny on each `container@<name>`; localhost, the nameservers and the hosts of the `http://<address>:<port>` substituters are allowed, on every port.";
  };

  config = lib.mkIf (cfg.blockedNetworks != [ ]) {
    systemd.services = lib.genAttrs (map (n: "container@${n}") (lib.attrNames cfg.instances)) (_: {
      serviceConfig = {
        IPAddressDeny = cfg.blockedNetworks ++ [ "::/0" ];
        IPAddressAllow = [ "localhost" ] ++ lib.unique (cfg.nameservers ++ lanCaches);
      };
    });
  };
}
