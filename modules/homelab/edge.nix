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
  assistant = "127.0.0.1:${toString config.homelab.assistant.port}";
  artexUi = "${hosts.${listeners.artex-ui.host}.address}:${toString listeners.artex-ui.port}";
  artexRoutes = (lib.importJSON ./artex-routes.json).routes;
  artexPolicy = lib.concatStringsSep "; " [
    "default-src 'self'"
    "script-src 'self' 'unsafe-inline'"
    "style-src 'self' 'unsafe-inline'"
    "img-src 'self' data:"
    "font-src 'self'"
    "connect-src 'self'"
    "frame-src 'none'"
    "object-src 'none'"
    "worker-src 'none'"
    "base-uri 'self'"
    "form-action 'self'"
    "frame-ancestors 'self'"
  ];
  artexPattern =
    path:
    lib.concatMapStringsSep "/" (
      s: if lib.hasPrefix "{" s then "[^/]*[^./][^/]*" else lib.escapeRegex s
    ) (lib.splitString "/" path);
  artexServed =
    method:
    "^(${
      lib.concatMapStringsSep "|" (r: artexPattern r.path) (
        lib.filter (r: r.served && r.method == method) artexRoutes
      )
    })$";
  artexEdgeTable = pkgs.writeText "artex-edge.nft" ''
    table inet artex-edge
    delete table inet artex-edge
    table inet artex-edge {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr ${
          hosts.${listeners.artex-ui.host}.address
        } tcp dport ${toString listeners.artex-ui.port} meta skuid != ${caddy.user} reject with tcp reset
      }
    }
  '';
  sites = {
    artex = {
      about = "ARTEX, the assessment console (ADR 0100)";
      host = listeners.artex-ui.host;
      caddy = ''
        header >Content-Security-Policy "${artexPolicy}"
        route {
          @outside not remote_ip ${config.sam.fleet.lanCidr}
          respond @outside 403
          @unclean vars_regexp {http.request.uri} ^[^?]*(%|//|/[.][.]?(/|[?]|$))
          respond @unclean 404
          import authentik
          @read {
            method GET HEAD
            path_regexp read ${artexServed "GET"}
          }
          @write {
            method POST
            path_regexp write ${artexServed "POST"}
          }
          @ui {
            method GET HEAD
            not path /api /api/*
          }
          vars @read artex_served 1
          vars @write artex_served 1
          vars @ui artex_served 1
          @served vars artex_served 1
          reverse_proxy @served ${artexUi}
          respond 404
        }
      '';
    };
    auth = {
      about = "Authentik, the sign-in every gated name sends you to";
      host = config.networking.hostName;
      caddy = ''
        respond /outpost.goauthentik.io/auth/* 404
        reverse_proxy ${authentik} {
          ${authentikHost}
        }
      '';
    };
    chat = {
      about = "Open WebUI, the assistant chat";
      host = config.networking.hostName;
      caddy = ''
        route {
          @outside not remote_ip ${config.sam.fleet.lanCidr}
          respond @outside 403
          request_header -X-Authentik-*
          reverse_proxy ${assistant}
        }
      '';
    };
    grafana = {
      about = "Grafana, the dashboards and alerts";
      host = listeners.grafana.host;
      caddy = ''
        route {
          import authentik
          reverse_proxy ${hosts.${listeners.grafana.host}.address}:${toString listeners.grafana.port}
        }
      '';
    };
    llm-gateway = {
      about = "The LLM gateway's /v1 API, by project key";
      host = listeners.gateway-api.host;
      caddy = ''
        @api path /v1 /v1/*
        handle @api {
          reverse_proxy 127.0.0.1:${toString listeners.gateway-api.port}
        }
        handle {
          respond 404
        }
      '';
    };
    # alloy-otlp checks the bearer token itself
    otlp = {
      about = "OTLP intake for the harnesses' telemetry, fleet only";
      host = config.networking.hostName;
      caddy = ''
        @denied not remote_ip ${lib.concatStringsSep " " otlpSources}
        handle @denied {
          respond 403
        }
        handle {
          reverse_proxy 127.0.0.1:${toString config.sam.fleet.otlpPort}
        }
      '';
    };
    ntfy = {
      about = "ntfy, the fleet's push notifications";
      inherit (ntfy) host;
      caddy = "reverse_proxy ${hosts.${ntfy.host}.address}:${toString ntfy.port}";
    };
    # herman's deploy/nginx.conf: hashed wasm/js/css that exist immutable and never the SPA fallback, the rest no-cache
    herman = {
      about = "herman, a static web app from its Nix build";
      host = config.networking.hostName;
      caddy = ''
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
  };
  fleetHosts = lib.mapAttrs' (
    name: h:
    lib.nameValuePair (h.hostDir or name) {
      inherit name;
      inherit (h) roles;
    }
  ) (import ../../flake-modules/hosts.nix).configurations.nixos;
  powerOf =
    h:
    if h.power != null then
      "wakes ${h.power.wake}, off ${h.power.off}" + lib.optionalString h.power.manualOff " or by hand"
    else if h.alwaysOnUntilOwnerSays != null then
      "kept on since ${h.alwaysOnUntilOwnerSays}"
    else if h.quiet != null then
      "always on, throttled ${config.sam.fleet.night.start} to ${config.sam.fleet.night.end}"
    else
      "always on";
  dashboards = map (d: import d { inherit lib; }) [
    ./monitoring/dashboards/factory-map.nix
    ./monitoring/dashboards/home.nix
  ];
  esc = lib.escapeXML;
  apexMap =
    c:
    let
      served = lib.filter (n: lib.hasSuffix ".${domain}" n && !lib.hasPrefix "*." n) (
        lib.attrNames c.services.caddy.virtualHosts
      );
      siteOf =
        n:
        {
          about = "";
          host = c.networking.hostName;
        }
        // sites.${lib.removeSuffix ".${domain}" n} or { };
      card = n: ''
        <li><a href="https://${esc n}/">${esc n}</a><span>${esc (siteOf n).about}</span></li>
      '';
      hostCard =
        hostName: h:
        let
          mine = lib.filter (n: (siteOf n).host == hostName) served;
          entry =
            fleetHosts.${hostName} or {
              name = hostName;
              roles = [ ];
            };
        in
        ''
          <section>
          <h2>${esc entry.name}</h2>
          <p class="meta">${esc hostName} · ${esc h.address} · ${esc (lib.concatStringsSep ", " entry.roles)} · ${esc (powerOf h)}</p>
          ${
            if mine == [ ] then
              "<p class=\"meta\">No site of its own.</p>"
            else
              "<ul>${lib.concatMapStrings card mine}</ul>"
          }
          </section>
        '';
    in
    pkgs.writeTextDir "index.html" ''
      <!doctype html>
      <html lang="en">
      <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>${esc domain}</title>
      <style>
      :root { color-scheme: light dark; font-family: system-ui, sans-serif; line-height: 1.4; }
      body { max-width: 44rem; margin: 0 auto; padding: 1rem; }
      .dash { display: flex; flex-wrap: wrap; gap: .5rem; padding: 0; list-style: none; }
      .dash a { display: block; padding: .75rem 1rem; border: 2px solid currentColor; border-radius: .5rem; font-weight: 600; text-decoration: none; }
      section { border-top: 1px solid #8884; padding-top: .5rem; margin-top: 1rem; }
      h2 { margin: 0; }
      .meta { margin: .25rem 0; opacity: .75; font-size: .9rem; }
      ul { padding-left: 1.2rem; }
      li span { display: block; opacity: .75; font-size: .9rem; }
      </style>
      </head>
      <body>
      <h1>${esc domain}</h1>
      <ul class="dash">
      ${lib.concatMapStrings (
        d: "<li><a href=\"https://grafana.${esc domain}/d/${esc d.uid}\">${esc d.title}</a></li>"
      ) dashboards}
      </ul>
      ${lib.concatStrings (lib.mapAttrsToList hostCard c.sam.fleet.hosts)}
      </body>
      </html>
    '';
in
{
  imports = [
    ./acme.nix
    ./assistant.nix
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
        @fragment vars_regexp {http.request.uri} ^[^/]|[#]
        respond @fragment 400
        respond /outpost.goauthentik.io/auth/* 404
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
        name: site:
        lib.nameValuePair "${name}.${domain}" {
          useACMEHost = domain;
          extraConfig = site.caddy;
        }
      ) sites
      // {
        # a name the wildcard DNS and certificate cover but no site serves; Caddy's own answer would be an
        # empty 200. The default log name would carry the literal `*`
        ${domain} = {
          useACMEHost = domain;
          extraConfig = ''
            route {
              @outside not remote_ip ${config.sam.fleet.lanCidr}
              respond @outside 403
              import authentik
              root * ${apexMap config}
              file_server
            }
          '';
        };
        "*.${domain}" = {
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
  systemd.services.artex-edge-firewall = {
    description = "Only Caddy opens sam.fleet.listeners.artex-ui, past Authentik and the artex site's route list (ADR 0100)";
    wantedBy = [ "multi-user.target" ];
    reloadIfChanged = true;
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${lib.getExe pkgs.nftables} -f ${artexEdgeTable}";
      ExecReload = "${lib.getExe pkgs.nftables} -f ${artexEdgeTable}";
      ExecStop = "${lib.getExe pkgs.nftables} destroy table inet artex-edge";
    };
  };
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
        artex = artexUi;
        auth = authentik;
        chat = assistant;
        grafana = "${hosts.${listeners.grafana.host}.address}:${toString listeners.grafana.port}";
        llm-gateway = "127.0.0.1:${toString listeners.gateway-api.port}";
        otlp = "127.0.0.1:${toString config.sam.fleet.otlpPort}";
        ntfy = "${hosts.${ntfy.host}.address}:${toString ntfy.port}";
      };
      fleet = otlpSources;
      inherit (config.sam.fleet) lanCidr;
      metricsPort = listeners.edge-metrics.port;
      inherit authentikMetrics;
      apexRoot = "${apexMap config}";
      planted = [ ];
    })
  ];

  sam.checks = {
    edge-inside-names =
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
    apex-map =
      let
        declared =
          c:
          lib.filter (n: n != domain && !lib.hasInfix "*" n && !lib.hasInfix "://" n) (
            lib.attrNames c.services.caddy.virtualHosts
          );
        planted =
          (extendModules {
            modules = [
              {
                services.caddy.virtualHosts."planted.${domain}" = {
                  useACMEHost = domain;
                  extraConfig = "respond 200";
                };
              }
            ];
          }).config;
        lists = c: ''
          ${lib.concatMapStrings (n: ''
            grep -qF 'href="https://${n}/"' ${apexMap c}/index.html || { echo "${apexMap c}/index.html misses ${n}"; exit 1; }
          '') (declared c)}
        '';
      in
      pkgs.runCommandLocal "apex-map-check" { } ''
        ${lists config}
        ${lists planted}
        touch $out
      '';
  };
}
