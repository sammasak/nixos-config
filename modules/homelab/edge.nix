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
  dial = backend: "${hosts.${backend.host}.address}:${toString backend.port}";
  backendsOf = c: c.sam.fleet.listeners // { inherit (c.sam.fleet) ntfy; };
  backends = backendsOf config;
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
  sitesOf =
    c:
    lib.mapAttrs (
      _: site:
      removeAttrs site [ "backend" ]
      // {
        host = if site ? backend then (backendsOf c).${site.backend}.host else c.networking.hostName;
      }
    ) siteBackends;
  sites = sitesOf config;
  siteBackends = {
    artex = rec {
      icon = "status/security-high";
      about = "ARTEX, the assessment console (ADR 0100)";
      backend = "artex-ui";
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
          reverse_proxy @served ${dial backends.${backend}}
          respond 404
        }
      '';
    };
    auth = {
      icon = "status/dialog-password";
      about = "Authentik, the sign-in every gated name sends you to";
      caddy = ''
        respond /outpost.goauthentik.io/auth/* 404
        reverse_proxy ${authentik} {
          ${authentikHost}
        }
      '';
    };
    chat = {
      icon = "actions/chat-message-new";
      about = "Open WebUI, the assistant chat";
      caddy = ''
        route {
          @outside not remote_ip ${config.sam.fleet.lanCidr}
          respond @outside 403
          request_header -X-Authentik-*
          reverse_proxy ${assistant}
        }
      '';
    };
    grafana = rec {
      icon = "actions/view-grid";
      about = "Grafana, the dashboards and alerts";
      backend = "grafana";
      caddy = ''
        route {
          header >Content-Security-Policy "frame-ancestors 'self' https://${domain}"
          import authentik
          route /signed-in.svg {
            forward_auth ${dial backends.${backend}} {
              uri /api/user
            }
            header Content-Type image/svg+xml
            header Cache-Control no-store
            respond `<svg xmlns="http://www.w3.org/2000/svg"/>` 200
          }
          reverse_proxy ${dial backends.${backend}}
        }
      '';
    };
    llm-gateway = rec {
      icon = "status/network-transmit-receive";
      about = "The LLM gateway's /v1 API, by project key";
      backend = "gateway-api";
      caddy = ''
        @api path /v1 /v1/*
        handle @api {
          reverse_proxy 127.0.0.1:${toString backends.${backend}.port}
        }
        handle {
          respond 404
        }
      '';
    };
    # alloy-otlp checks the bearer token itself
    otlp = {
      icon = "status/network-receive";
      about = "OTLP intake for the harnesses' telemetry, fleet only";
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
    ntfy = rec {
      icon = "legacy/preferences-system-notifications";
      about = "ntfy, the fleet's push notifications";
      backend = "ntfy";
      caddy = "reverse_proxy ${dial backends.${backend}}";
    };
    # herman's deploy/nginx.conf: hashed wasm/js/css that exist immutable and never the SPA fallback, the rest no-cache
    herman = {
      icon = "legacy/web-browser";
      about = "herman, a static web app from its Nix build";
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
  apexMap =
    c:
    import ./apex-map { inherit lib pkgs; } {
      inherit domain;
      sites = sitesOf c;
      inherit (c.sam.fleet) hosts night;
      edge = c.networking.hostName;
      roles = fleetHosts;
      vhosts = lib.attrNames c.services.caddy.virtualHosts;
      probed = c.sam.fleet.sites;
      dashboards =
        map (d: import d { inherit lib; }) [
          ./monitoring/dashboards/factory-map.nix
          ./monitoring/dashboards/home.nix
        ]
        ++ [
          {
            uid = "factory-workers";
            title = "Factory workers";
          }
        ];
      probes = lib.importJSON ./monitoring/dashboards/edge.json;
      live = [
        (panelOf ./monitoring/dashboards/fleet.json "Who was up, asleep or down")
        (panelOf ./monitoring/dashboards/edge.json "Public names now")
      ];
      status = lib.importJSON ./monitoring/dashboards/hosts.json;
    };
  panelOf =
    file: title:
    let
      d = lib.importJSON file;
    in
    {
      inherit (d) uid;
      inherit title;
      inherit
        (lib.findFirst (
          p: p.title or null == title
        ) (throw "apex-map: ${toString file} has no panel ${title}") d.panels)
        id
        ;
    };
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
        artex = dial listeners.artex-ui;
        auth = authentik;
        chat = assistant;
        grafana = dial listeners.grafana;
        llm-gateway = "127.0.0.1:${toString listeners.gateway-api.port}";
        otlp = "127.0.0.1:${toString config.sam.fleet.otlpPort}";
        ntfy = dial ntfy;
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
          ${lib.concatMapStrings (h: ''
            grep -qF 'var-node=${h}"' ${apexMap c}/index.html || { echo "${apexMap c}/index.html links no live status for ${h}"; exit 1; }
          '') (lib.attrNames c.sam.fleet.hosts)}
          test "$(grep -cE '<iframe (data-)?src="https://grafana.${domain}/d-solo/' ${apexMap c}/index.html)" = 2 || { echo "${apexMap c}/index.html embeds not both live panels"; exit 1; }
          test "$(grep -c '<iframe src="https://grafana.${domain}/d-solo/' ${apexMap c}/index.html)" = 1 || { echo "${apexMap c}/index.html starts more than one Grafana sign-in at once"; exit 1; }
        '';
        moved =
          (extendModules {
            modules = [ { sam.fleet.listeners.grafana.host = lib.mkForce "msi-ms7758"; } ];
          }).config;
        under = c: hostName: site: ''
          awk '/<section class="host" data-text="([^"]* )?${hostName} /{on=1} on&&/<\/section>/{on=0} on' ${apexMap c}/index.html \
            | grep -qF 'href="https://${site}.${domain}/"' \
            || { echo "${apexMap c}/index.html lists ${site}.${domain} outside ${hostName}"; exit 1; }
        '';
      in
      pkgs.runCommandLocal "apex-map-check" { nativeBuildInputs = [ pkgs.nodejs ]; } ''
        ${lists config}
        ${lists planted}
        ${under config listeners.grafana.host "grafana"}
        ${under moved "msi-ms7758" "grafana"}
        ${under config config.networking.hostName "herman"}
        cp ${./apex-map/plan.js} plan.js
        cp ${./apex-map/test-plan.js} test-plan.js
        echo '{"type": "module"}' > package.json
        node --test test-plan.js
        touch $out
      '';
  };
}
