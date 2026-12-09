# lenovo and the environment hosts serve their own /nix/store to their callers (harmonia), so what one machine
# built the others download. Each signs with a key made on the host that never leaves it; sam.fleet has its public half.
{
  config,
  factsCheck,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.sam.storeCache;
  inherit (config.sam.fleet) listeners;
  host = config.networking.hostName;
  dir = "/var/lib/store-cache";
  caches = lib.mapAttrs (name: h: {
    publicKey = h.storeCacheKey;
    inherit (h) sleeps;
    inherit (listeners."store-cache-${name}") port url;
  }) (lib.filterAttrs (_: h: h.storeCacheKey != null) config.sam.fleet.hosts);
  # a sleeping host (sam.fleet): an absent cache costs every path lookup the connect timeout, so nobody asks it
  peers = lib.filter (c: !c.sleeps) (lib.attrValues (removeAttrs caches [ host ]));
  served = caches ? ${host};
  caller =
    !served && (config.sam.fleet.hosts.${host} or { storeCacheCaller = false; }).storeCacheCaller;
  callerSettings = {
    substituters = map (c: c.url) peers;
    trusted-public-keys = map (c: c.publicKey) peers;
    # a peer that is rebooting: give up quickly and build
    connect-timeout = 3;
    fallback = true;
    # the default hour hides a path a neighbour built a minute after it was asked for
    narinfo-cache-negative-ttl = 300;
  };
in
{
  options.sam.storeCache = {
    enable = lib.mkEnableOption "serving this host's Nix store as a signed binary cache to its callers in sam.fleet (docs/adr/0085-store-cache-callers.md); a serving host also substitutes from the awake caches, and a host that only calls them sets storeCacheCaller in sam.fleet instead";
  };

  config = lib.mkMerge [
    (lib.mkIf caller { nix.settings = callerSettings; })
    {
      assertions = [
        {
          assertion = cfg.enable == served;
          message = "modules/core/store-cache.nix: sam.storeCache.enable is ${lib.boolToString cfg.enable} on ${host}, so sam.fleet.hosts.${host}.storeCacheKey must be ${
            if cfg.enable then "its key" else "null"
          } (modules/core/fleet.nix).";
        }
        {
          assertion = lib.all (c: c.sleeps -> !lib.elem c.url config.nix.settings.substituters) (
            lib.attrValues caches
          );
          message = "modules/core/store-cache.nix: a host sam.fleet marks sleeps is a substituter here; every lookup would wait the connect timeout while it is off.";
        }
      ];
    }
    (lib.mkIf cfg.enable {
      sam.checks.store-cache = factsCheck pkgs "store-cache" ./test-store-cache.py {
        inherit host;
        inherit (config.services.harmonia.cache) enable;
        bindAddress = config.services.harmonia.cache.settings.bind;
        listener = listeners."store-cache-${host}";
        prometheusHost = listeners.prometheus.host;
        inherit (config.sam.fleet.hosts.${host}) sleeps;
      };
      services.harmonia.cache = {
        enable = true;
        signKeyPaths = [ "${dir}/secret-key" ];
        # ahead of cache.nixos.org (40): a path a neighbour holds comes over the LAN
        settings = {
          bind = "[::]:${toString caches.${host}.port}";
          priority = 30;
        };
      };
      systemd.services.store-cache-key = {
        description = "Signing key of this host's store cache";
        requiredBy = [ "harmonia.service" ];
        before = [ "harmonia.service" ];
        unitConfig.ConditionPathExists = "!${dir}/secret-key";
        serviceConfig = {
          Type = "oneshot";
          StateDirectory = "store-cache";
          UMask = "0077";
        };
        path = [ config.nix.package ];
        enableStrictShellChecks = true;
        script = ''
          nix key generate-secret --key-name ${host}-store-1 > ${dir}/secret-key.new
          nix key convert-secret-to-public < ${dir}/secret-key.new > ${dir}/public-key
          chmod 0644 ${dir}/public-key
          mv ${dir}/secret-key.new ${dir}/secret-key
        '';
      };
      nix.settings = callerSettings;
    })
  ];
}
