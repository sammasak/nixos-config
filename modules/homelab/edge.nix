# The *.sammasak.dev edge on acer (#420): Caddy terminates TLS with one DNS-01 wildcard from security.acme and
# proxies each name to its backend, with forward auth through the native Authentik (authentik.nix) for
# grafana. The admin API answers only on a socket only caddy may write to, so no other local process can load a
# config without forward_auth; a config change or renewal reloads Caddy.
# herman is a static site from its Nix build.
{
  config,
  extendModules,
  factsCheck,
  failedAssertions,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet)
    hosts
    ntfy
    listeners
    ;
  # Authentik's server and worker metrics listeners, on loopback (authentik.nix); black-pi reaches them through the
  # metrics site below
  authentikMetrics = {
    server =
      lib.head
        (builtins.fromJSON (
          builtins.unsafeDiscardStringContext config.environment.etc."authentik/config.yml".text
        )).listen.metrics;
    worker = config.systemd.services.authentik-worker.environment.AUTHENTIK_LISTEN__METRICS;
  };
  inherit (config.sam.fleet) domain;
  caddy = config.services.caddy;
  # every name Caddy serves or ACME certifies, in sam.fleet.zone: a route or certificate would reach the inside names
  # from wherever the edge is reachable, without Authentik
  inZone = d: lib.hasSuffix ".${config.sam.fleet.zone}" d || d == config.sam.fleet.zone;
  insideServed = lib.filter inZone (
    lib.concatLists (
      lib.mapAttrsToList (
        n: v:
        [ (lib.head (lib.splitString ":" (lib.removePrefix "https://" (lib.removePrefix "http://" n)))) ]
        ++ v.serverAliases
      ) caddy.virtualHosts
    )
    ++ lib.concatLists (
      lib.mapAttrsToList (_: c: [ c.domain ] ++ c.extraDomainNames) config.security.acme.certs
    )
  );
  adminSocket = "unix//run/caddy/admin.sock|0200";
  authentik = "127.0.0.1:${toString config.homelab.authentik.port}";
  # the only OTLP pushers: each host's native-otel-relay, and black-pi's blackbox probe
  otlpSources = map (h: h.address) (lib.attrValues hosts);
  # Authentik's embedded outpost labels its metrics with the Host it gets (X-Forwarded-Host first), and any client can
  # put a port on it: the name alone, as the route matched it, keeps that label to the names served. Caddy's adapter
  # calls the X-Forwarded-Host line unnecessary; without it the upstream still gets the Host with its port
  authentikHost = ''
    header_up Host {host}
    header_up X-Forwarded-Host {host}
  '';
  sites = {
    auth = ''
      reverse_proxy ${authentik} {
        ${authentikHost}
      }
    '';
    grafana = ''
      route {
        import authentik
        reverse_proxy ${hosts.${listeners.grafana.host}.address}:${toString listeners.grafana.port}
      }
    '';
    llm-gateway = ''
      @api path /v1 /v1/*
      handle @api {
        reverse_proxy 127.0.0.1:${toString listeners.gateway-api.port}
      }
      handle {
        respond 404
      }
    '';
    # alloy-otlp checks the bearer token itself
    otlp = ''
      @denied not remote_ip ${lib.concatStringsSep " " otlpSources}
      handle @denied {
        respond 403
      }
      handle {
        reverse_proxy 127.0.0.1:${toString config.sam.fleet.otlpPort}
      }
    '';
    ntfy = "reverse_proxy ${hosts.${ntfy.host}.address}:${toString ntfy.port}";
    # herman's deploy/nginx.conf: hashed wasm/js/css that exist immutable and never the SPA fallback, the rest no-cache
    herman = ''
      root * ${pkgs.hermanWeb}
      @hashed {
        path *.wasm *.js *.css
        not path /sw.js
        file
      }
      header @hashed Cache-Control "public, max-age=31536000, immutable"
      header ?Cache-Control no-cache
      @spa {
        not path *.wasm *.js *.css /manifest.json /favicon.ico
        not file
      }
      rewrite @spa /index.html
      encode gzip
      file_server {
        precompressed gzip
      }
    '';
  };
in
{
  imports = [
    ./acme.nix
    ./failure-pages.nix
  ];

  homelab.acme.enable = true;
  security.acme.certs.${domain}.extraDomainNames = [ "*.${domain}" ];

  services.caddy = {
    enable = true;
    # 80/tcp, 443/tcp and 443/udp on every interface
    openFirewall = true;
    # a TCP admin API would let any local process load a config; with none, a change restarts (every site drops)
    # no per_host: Caddy labels any HTTPS Host as sent (a random name under the wildcard, a name with a port), so any
    # client could grow the series without bound; the named servers split public from scrape traffic instead
    globalConfig = ''
      admin ${adminSocket}
      grace_period 10s
      metrics
      servers :443 {
        name public
      }
      servers :${toString listeners.edge-metrics.port} {
        name metrics
      }
    '';
    # Caddy deletes a client-sent copy of each copied header before it sets the outpost's value.
    extraConfig = ''
      (authentik) {
        reverse_proxy /outpost.goauthentik.io/* ${authentik} {
          ${authentikHost}
        }
        forward_auth ${authentik} {
          uri /outpost.goauthentik.io/auth/caddy
          ${authentikHost}
          copy_headers X-Authentik-Username X-Authentik-Groups X-Authentik-Email X-Authentik-Name X-Authentik-Uid
        }
      }
    '';
    virtualHosts =
      lib.mapAttrs' (
        name: extraConfig:
        lib.nameValuePair "${name}.${domain}" {
          useACMEHost = domain;
          inherit extraConfig;
        }
      ) sites
      // {
        # a name the wildcard DNS and certificate cover but no site serves, the apex too; Caddy's own answer would be an
        # empty 200. The default log name would carry the literal `*`
        "*.${domain}" = {
          serverAliases = [ domain ];
          useACMEHost = domain;
          logFormat = "output file ${config.services.caddy.logDir}/access-unserved.log";
          extraConfig = "respond 404";
        };
        # plain HTTP for black-pi's scrape alone (sam.fleet.listeners.edge-metrics), on every address: bound to the DHCP Wi-Fi address,
        # a start before the address exists exits 1, which the unit never restarts (RestartPreventExitStatus), and
        # every name would stay down
        "http://:${toString listeners.edge-metrics.port}" = {
          logFormat = "output discard";
          extraConfig = ''
            metrics /metrics
            ${lib.concatStrings (
              lib.mapAttrsToList (part: listen: ''
                handle /authentik/${part}/metrics {
                  rewrite * /metrics
                  reverse_proxy ${listen}
                }
              '') authentikMetrics
            )}
          '';
        };
      };
  };

  systemd.services.caddy.serviceConfig.RuntimeDirectory = "caddy";
  homelab.failurePages.caddy = {
    unit = "caddy";
    message = "caddy failed on ${config.networking.hostName}: every *.${domain} name is down";
  };

  assertions = [
    {
      assertion = lib.attrNames sites == lib.sort lib.lessThan config.sam.fleet.sites;
      message = "modules/homelab/edge.nix serves ${toString (lib.attrNames sites)}, but sam.fleet.sites is ${toString config.sam.fleet.sites}: black-pi probes sam.fleet.sites.";
    }
    {
      # lenovo's *.sammasak.dev rewrite and every OTLP relay send here by sam.fleet.edge
      assertion = config.networking.hostName == config.sam.fleet.edge;
      message = "modules/homelab/edge.nix runs on ${config.networking.hostName}, but sam.fleet.edge is ${config.sam.fleet.edge}: the DNS rewrite and the OTLP relays would point at the wrong host.";
    }
    {
      assertion = listeners.gateway-api.host == config.networking.hostName;
      message = "modules/homelab/edge.nix: llm-gateway.${domain} proxies to the gateway-api listener on loopback, but sam.fleet.listeners.gateway-api.host is ${listeners.gateway-api.host}.";
    }
    {
      assertion =
        lib.filter (l: lib.hasPrefix "admin" l) (map lib.trim (lib.splitString "\n" caddy.globalConfig))
        == [
          "admin ${adminSocket}"
        ];
      message = "modules/homelab/edge.nix: keep Caddy's admin API on ${adminSocket} alone; any local process could otherwise load a config without forward_auth.";
    }
    {
      assertion =
        lib.hasInfix "\nX-Reload-Triggers=" config.systemd.units."caddy.service".text
        && !lib.elem caddy.configFile config.systemd.services.caddy.restartTriggers;
      message = "modules/homelab/edge.nix: a Caddyfile change must reload Caddy, not restart it (every site drops): the rendered caddy.service needs X-Reload-Triggers and the Caddyfile out of its restartTriggers.";
    }
    {
      assertion = insideServed == [ ];
      message = "modules/homelab/edge.nix: ${toString insideServed} is in sam.fleet.zone, the inside names with no Authentik: the edge must not serve or certify one.";
    }
  ];

  system.checks = [
    (factsCheck pkgs "caddy-edge" ./test-caddy-edge.py {
      inherit domain;
      caddy = lib.getExe caddy.package;
      caddyfile = caddy.configFile;
      names = lib.attrNames sites;
      backends = {
        auth = authentik;
        grafana = "${hosts.${listeners.grafana.host}.address}:${toString listeners.grafana.port}";
        llm-gateway = "127.0.0.1:${toString listeners.gateway-api.port}";
        otlp = "127.0.0.1:${toString config.sam.fleet.otlpPort}";
        ntfy = "${hosts.${ntfy.host}.address}:${toString ntfy.port}";
      };
      fleet = otlpSources;
      metricsPort = listeners.edge-metrics.port;
      inherit authentikMetrics;
      planted = [ ];
    })
  ];

  sam.checks.edge-inside-names =
    pkgs.runCommand "edge-inside-names-check" { nativeBuildInputs = [ pkgs.python3 ]; }
      ''
        python3 -I ${./test-edge.py} ${
          pkgs.writeText "edge-inside-names-facts.json" (
            builtins.toJSON {
              inherit (config.sam.fleet) zone;
              failing = {
                host = failedAssertions config;
                edgeSite =
                  failedAssertions
                    (extendModules {
                      modules = [
                        { services.caddy.virtualHosts."loki.${config.sam.fleet.zone}".extraConfig = "respond 200"; }
                      ];
                    }).config;
              };
            }
          )
        }
        touch $out
      '';
}
