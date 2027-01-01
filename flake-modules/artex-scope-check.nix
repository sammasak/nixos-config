{ config, lib, ... }:
let
  inherit (config.flake.nixosConfigurations) acer-swift;
  fleetModule = ../modules/core/fleet.nix;
  scope = import ../lib/artex-scope.nix lib;
  written = (import ../modules/homelab/artex-eligible.nix).homelab.artex.eligible;
  patched =
    patch: args:
    let
      m = import fleetModule args;
    in
    m // { config = lib.recursiveUpdate m.config { sam.fleet = patch; }; };
  fixture = {
    listeners = {
      artex-fixture = {
        host = "asus-b460m";
        port = 18080;
      };
      artex-fixture-pi = {
        host = "black-pi";
        port = 18090;
      };
      ssh-fixture = {
        host = "asus-b460m";
        port = 22;
      };
      tailnet-fixture = {
        host = "lenovo-21CB001PMX";
        port = 18082;
      };
      dns-fixture = {
        host = "lenovo-21CB001PMX";
        port = 53;
      };
      udp-fixture = {
        host = "asus-b460m";
        port = 18081;
        proto = "udp";
      };
      zero-fixture = {
        host = "asus-b460m";
        port = 0;
      };
      github-egress = {
        host = "acer-swift";
        port = 18083;
      };
    };
  };
  review = {
    methods = [ "GET" ];
    routes = "/ only";
    authentication = "none";
    forwards = false;
    callsOut = false;
    writesOnGet = false;
    worstCaseGet = "one static page";
    reviewedIn = "sammasak/nixos-config#2041";
  };
  waivable = [
    "edge"
    "edge-site"
    "fixed-relay"
    "served-beyond-listeners"
  ];
  static = lib.remove "fixed-relay" waivable;
  sites = [
    "artex"
    "auth"
    "chat"
    "grafana"
    "herman"
    "llm-gateway"
    "ntfy"
    "otlp"
  ];
  enrollable = [
    "auth"
    "grafana"
    "herman"
    "otlp"
  ];
  barred = {
    artex = "assessor";
    llm-gateway = "model-endpoint";
    ntfy = "get-writes";
  };
  hits = name: if name == "herman" then static else waivable;
  site =
    name:
    review
    // {
      waives = hits name;
    };
  edge = acer-swift.config;
  caddy = edge.services.caddy;
  inherit (edge.sam.fleet) hosts listeners;
  at = l: "${hosts.${l.host}.address}:${toString l.port}";
  upstream = {
    authentik = "127.0.0.1:${toString edge.homelab.authentik.port}";
    assistant = "127.0.0.1:${toString edge.homelab.assistant.port}";
    artex-ui = at listeners.artex-ui;
    grafana = at listeners.grafana;
    gateway-api = "127.0.0.1:${toString listeners.gateway-api.port}";
    alloy-otlp = "127.0.0.1:${toString edge.sam.fleet.otlpPort}";
    ntfy = at edge.sam.fleet.ntfy;
  };
  served =
    system:
    let
      rendered = system.config.services.caddy;
    in
    system.options.services.caddy.configFile.highestPrio == (lib.mkOptionDefault null).priority
    && rendered.settings == { }
    && lib.all (name: rendered.virtualHosts.${name}.hostName == name) (
      lib.attrNames rendered.virtualHosts
    )
    && lib.all (
      name:
      let
        vhost = rendered.virtualHosts."${name}.${edge.sam.fleet.domain}";
      in
      dials vhost.extraConfig == listed name
      && vhost.serverAliases == [ ]
      && !lib.hasInfix "output net" vhost.logFormat
    ) sites;
  planted = module: acer-swift.extendModules { modules = [ module ]; };
  listed = name: lib.sort lib.lessThan (map (u: upstream.${u}) scope.siteUpstreams.${name});
  times = word: text: lib.length (lib.splitString word text) - 1;
  linesOf = text: map lib.trim (lib.splitString "\n" text);
  dialing =
    words: text:
    lib.concatMap (
      line:
      map (
        word:
        lib.filter (w: w != "" && w != "{" && w != "*" && !lib.hasPrefix "@" w && !lib.hasPrefix "/" w) (
          lib.splitString " " (lib.removePrefix "${word} " line)
        )
      ) (lib.filter (word: lib.hasPrefix "${word} " line) words)
    ) (linesOf text);
  stray =
    text:
    lib.any (line: lib.hasPrefix "to " line || lib.hasPrefix "dynamic " line) (linesOf text)
    || lib.any (word: lib.hasInfix word text) [
      "output net"
      "tracing"
    ];
  dials =
    text:
    let
      proxied = dialing [
        "reverse_proxy"
        "forward_auth"
      ] text;
      authed = lib.count (line: line == "import authentik") (linesOf text);
    in
    if
      times "reverse_proxy" text + times "forward_auth" text != lib.length proxied
      || !lib.all (upstreams: lib.length upstreams == 1) proxied
      || times "import" text != authed
      || stray text
      || lib.any (word: lib.hasInfix word text) [
        "php_fastcgi"
        "invoke"
        "copy_response"
      ]
    then
      null
    else
      lib.sort lib.lessThan (
        lib.unique (map lib.head proxied ++ lib.optional (authed > 0) upstream.authentik)
      );
  unwaivable = {
    egress-proxy = "github-egress";
    model-endpoint = "paddock-asus";
    assessor = "artex-ui";
    get-writes = "artex-fixture";
    store-cache = "store-cache-lenovo-21CB001PMX";
    not-tcp = "udp-fixture";
    zero-port = "zero-fixture";
    forwards = "artex-fixture";
    calls-out = "artex-fixture";
  };
  unchecked =
    eligible:
    let
      config = eval fixture { };
    in
    config // { homelab.artex.eligible = eligible; };
  staysRefused =
    class: name:
    let
      config = unchecked {
        ${name} = review // {
          forwards = class == "forwards";
          callsOut = class == "calls-out";
          writesOnGet = class == "get-writes";
          waives = waivable ++ [ class ];
        };
      };
      refused = scope.refusals { inherit config; };
    in
    lib.elem "${name} is never eligible: ${class}" refused
    && lib.elem "${name} waives ${class}, which no entry may waive" refused
    && !(builtins.tryEval (
      builtins.deepSeq (scope.resolve {
        inherit config;
        selection = select [ name ];
      }) true
    )).success;
  eval =
    patch: eligible:
    (lib.evalModules {
      modules = [
        { options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; }; }
        (patched patch)
        ../modules/homelab/artex-scope.nix
        { homelab.artex.eligible = eligible; }
      ];
    }).config;
  failing =
    patch: eligible:
    config.flake.nixosConfigurations.lenovo._module.args.failedAssertions (eval patch eligible);
  rejected =
    patch: eligible:
    !(builtins.tryEval (builtins.deepSeq (eval patch eligible).homelab.artex.eligible true)).success;
  resolvesIn =
    patch: eligible: selection:
    let
      tuples = scope.resolve {
        config = eval patch eligible;
        inherit selection;
      };
    in
    builtins.tryEval (builtins.deepSeq tuples tuples);
  resolves = resolvesIn fixture;
  refusedByIn =
    patch: eligible: selection:
    scope.refusals {
      config = eval patch eligible;
      inherit selection;
    };
  expect = name: ok: lib.assertMsg ok "artex-scope: ${name}";
  never =
    name: class:
    lib.any (lib.hasInfix "${name} is never eligible: ${class}") (
      failing fixture {
        ${name} = review;
      }
    )
    && !(resolves { ${name} = review; } {
      version = 1;
      listeners = [ name ];
    }).success;
  refusesIn =
    patch: eligible: selection: reason:
    lib.any (lib.hasInfix reason) (refusedByIn patch eligible selection)
    && !(resolvesIn patch eligible selection).success;
  refuses = refusesIn fixture;
  one = {
    artex-fixture = review;
  };
  two = one // {
    artex-fixture-pi = review;
  };
  select = listeners: {
    version = 1;
    inherit listeners;
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        artex-scope = pkgs.writeText "artex-scope" (
          assert expect "the eligible list as written fails ${toString (failing { } written)}" (
            failing { } written == [ ]
          );
          assert expect "the fixture listeners fail ${toString (failing fixture two)}" (
            failing fixture two == [ ]
          );
          assert expect "two fixtures on two hosts do not resolve to their derived tuples in name order" (
            resolves two (select [
              "artex-fixture-pi"
              "artex-fixture"
            ]) == {
              success = true;
              value = [
                {
                  listener = "artex-fixture";
                  scheme = "http";
                  name = "artex-fixture.fleet.sammasak.dev";
                  address = "192.168.10.113";
                  port = 18080;
                  protocol = "tcp";
                }
                {
                  listener = "artex-fixture-pi";
                  scheme = "http";
                  name = "artex-fixture-pi.fleet.sammasak.dev";
                  address = "192.168.10.137";
                  port = 18090;
                  protocol = "tcp";
                }
              ];
            }
          );
          assert expect "an egress proxy is eligible" (never "github-egress" "egress-proxy");
          assert expect "a store cache is eligible" (never "store-cache-lenovo-21CB001PMX" "store-cache");
          assert expect "a store cache of a sleeping host is eligible" (
            never "store-cache-asus-b460m" "store-cache"
          );
          assert expect "Paddock is eligible" (never "paddock-asus" "model-endpoint");
          assert expect "the edge's own listener is eligible" (never "edge-metrics" "edge");
          assert expect "the llm-gateway site's backend is eligible" (never "gateway-api" "edge");
          assert expect "a name on both sites and listeners is eligible" (never "grafana" "edge-site");
          assert expect "a listener on SSH's port is eligible" (
            never "ssh-fixture" "served-beyond-listeners"
          );
          assert expect "a listener on DNS's port is eligible" (
            never "dns-fixture" "served-beyond-listeners"
          );
          assert expect "a listener on a host with an every-port public entry is eligible" (
            never "tailnet-fixture" "served-beyond-listeners"
          );
          assert expect "lenovo's node exporter, open on its tailnet interface, is eligible" (
            never "node-exporter-lenovo-21CB001PMX" "served-beyond-listeners"
          );
          assert expect "the edge host's gateway admin port is eligible" (never "gateway-admin" "edge");
          assert expect "the edge host's Alloy is eligible" (never "alloy-http" "edge");
          assert expect "the edge host's node exporter is eligible" (never "node-exporter-acer-swift" "edge");
          assert expect "a UDP listener is eligible" (never "udp-fixture" "not-tcp");
          assert expect "a zero port is eligible" (never "zero-fixture" "zero-port");
          assert expect "a record that forwards is eligible" (
            lib.any (lib.hasInfix "artex-fixture is never eligible: forwards") (
              failing fixture {
                artex-fixture = review // {
                  forwards = true;
                };
              }
            )
          );
          assert expect "a record that calls out is eligible" (
            lib.any (lib.hasInfix "artex-fixture is never eligible: calls-out") (
              failing fixture {
                artex-fixture = review // {
                  callsOut = true;
                };
              }
            )
          );
          assert expect "an eligible name that is no listener passes" (
            lib.any (lib.hasInfix "nope is not a sam.fleet.listeners name") (
              failing fixture {
                nope = review;
              }
            )
          );
          assert expect "a review record with an unknown field passes" (
            rejected fixture {
              artex-fixture = review // {
                port = 80;
              };
            }
          );
          assert expect "a review record missing a field passes" (
            rejected fixture {
              artex-fixture = removeAttrs review [ "worstCaseGet" ];
            }
          );
          assert expect "a review record naming no PR passes" (
            rejected fixture {
              artex-fixture = review // {
                reviewedIn = "later";
              };
            }
          );
          assert expect "a selected unknown name resolves" (
            refuses one (select [ "nope" ]) "selection: nope is not a sam.fleet.listeners name"
          );
          assert expect "a selected listener off the eligible list resolves" (
            refuses one (select [ "alertmanager" ]) "selection: alertmanager is not on the eligible list"
          );
          assert expect "a selection naming a listener twice resolves" (
            refuses one (select [
              "artex-fixture"
              "artex-fixture"
            ]) "selection: artex-fixture listed more than once"
          );
          assert expect "a selection with an unknown field resolves" (
            refuses one (select [ "artex-fixture" ] // { address = "192.168.10.1"; }) "unknown address"
          );
          assert expect "a selection missing its version resolves" (
            refuses one { listeners = [ "artex-fixture" ]; } "missing version"
          );
          assert expect "a selection of another version resolves" (
            refuses one (select [ "artex-fixture" ] // { version = 2; }) "selection: version must be 1"
          );
          assert expect "a selection whose listeners are not names resolves" (
            refuses one (select [ 1 ]) "selection: listeners must be a list of names"
          );
          assert expect "a selected exclusion that is also enrolled resolves" (
            refuses { github-egress = review; } (select [
              "github-egress"
            ]) "github-egress is never eligible: egress-proxy"
          );
          assert expect "the eight sites are not sam.fleet.sites ${toString (eval { } { }).sam.fleet.sites}" (
            (eval { } { }).sam.fleet.sites == sites
          );
          assert expect "lib/artex-scope.nix lists other sites than sam.fleet.sites" (
            lib.attrNames scope.siteUpstreams == sites
          );
          assert expect "a planted upstream reads as the listed ones" (
            dials "route {\n  import authentik\n  reverse_proxy ${upstream.grafana}\n}" == listed "grafana"
            && dials "reverse_proxy ${upstream.authentik} {\n  header_up Host {host}\n}" == listed "auth"
            && dials "file_server" == listed "herman"
            &&
              dials "route {\n  import authentik\n  reverse_proxy ${at listeners.paddock-asus}\n}"
              != listed "grafana"
            && dials "reverse_proxy ${upstream.grafana}" != listed "grafana"
            &&
              dials "route {\n  import authentik\n  forward_auth ${at listeners.paddock-asus} {\n    uri /\n  }\n  reverse_proxy ${upstream.grafana}\n}"
              != listed "grafana"
            && lib.all (text: dials text == null) [
              "file_server\nphp_fastcgi ${at listeners.paddock-asus}"
              "import other\nfile_server"
              "handle { reverse_proxy ${upstream.grafana} }"
              "invoke other"
              "route {\n  import authentik\n  reverse_proxy ${at listeners.paddock-asus} ${upstream.grafana}\n}"
              "reverse_proxy ${upstream.authentik} {\n  to ${at listeners.paddock-asus}\n}"
              "reverse_proxy ${upstream.authentik} {\n  dynamic a ${at listeners.paddock-asus}\n}"
              "file_server\nlog {\n  output net ${at listeners.paddock-asus}\n}"
              "file_server\ntracing"
            ]
          );
          assert expect "a site of the edge's Caddy dials other upstreams than lib/artex-scope.nix lists" (
            served acer-swift
          );
          assert expect "a site served under another name, a second name or a Caddyfile of its own passes" (
            lib.all (module: !served (planted module)) [
              {
                services.caddy.virtualHosts."herman.${edge.sam.fleet.domain}".hostName =
                  "llm-gateway.${edge.sam.fleet.domain}";
              }
              {
                services.caddy.virtualHosts."herman.${edge.sam.fleet.domain}".hostName =
                  "herman.${edge.sam.fleet.domain} paddock.${edge.sam.fleet.domain}";
              }
              (
                { pkgs, ... }:
                {
                  services.caddy.configFile = pkgs.writeText "Caddyfile" "herman.${edge.sam.fleet.domain} {\n  reverse_proxy ${at listeners.paddock-asus}\n}\n";
                }
              )
            ]
          );
          assert expect "the edge's Caddy serves a name beside its sites, the unserved names and its metrics"
            (
              lib.attrNames caddy.virtualHosts == lib.sort lib.lessThan (
                map (name: "${name}.${edge.sam.fleet.domain}") sites
                ++ [
                  edge.sam.fleet.domain
                  "*.${edge.sam.fleet.domain}"
                  "http://:${toString listeners.edge-metrics.port}"
                ]
              )
            );
          assert expect "the edge's shared Caddy text dials more than Authentik or holds a site" (
            dialing [ "reverse_proxy" "forward_auth" ] caddy.extraConfig == [
              [ upstream.authentik ]
              [ upstream.authentik ]
            ]
            && times "reverse_proxy" caddy.extraConfig + times "forward_auth" caddy.extraConfig == 2
            && times "import" caddy.extraConfig == 0
            && !stray caddy.extraConfig
            && !lib.hasInfix edge.sam.fleet.domain caddy.extraConfig
          );
          assert expect "the shared text's parser misses a second upstream" (
            dialing [ "reverse_proxy" ] "reverse_proxy /outpost.goauthentik.io/* a ${upstream.authentik} {" == [
              [
                "a"
                upstream.authentik
              ]
            ]
          );
          assert expect "the enrollable sites, each waiving its classes, fail ${
            toString (failing { } (lib.genAttrs enrollable site))
          }" (failing { } (lib.genAttrs enrollable site) == [ ]);
          assert expect "the enrollable sites do not resolve to the edge's 443 under their own names" (
            resolvesIn { } (lib.genAttrs enrollable site) (select (lib.reverseList enrollable)) == {
              success = true;
              value = map (name: {
                listener = name;
                scheme = "https";
                name = "${name}.sammasak.dev";
                address = "192.168.10.110";
                port = 443;
                protocol = "tcp";
              }) enrollable;
            }
          );
          assert expect "the gateway, ARTEX or ntfy site is eligible with every waiver and a clean record" (
            lib.all (
              name:
              failing { } { ${name} = site name; } == [
                "homelab.artex.eligible: ${name} is never eligible: ${barred.${name}}."
              ]
              && !(resolvesIn { } { ${name} = site name; } (select [ name ])).success
            ) (lib.attrNames barred)
          );
          assert expect "ARTEX's own listeners or the gateway's are eligible" (
            lib.all
              (
                { name, class }:
                lib.any (lib.hasInfix "${name} is never eligible: ${class}") (failing { } { ${name} = review; })
              )
              [
                {
                  name = "artex-ui";
                  class = "assessor";
                }
                {
                  name = "artex-metrics";
                  class = "assessor";
                }
                {
                  name = "gateway-api";
                  class = "model-endpoint";
                }
              ]
          );
          assert expect "a site with no waiver is eligible" (
            lib.all (
              name:
              failing { } { ${name} = review; } == [
                "homelab.artex.eligible: ${
                  lib.concatMapStringsSep "; " (c: "${name} is never eligible: ${c}") (hits name)
                }."
              ]
            ) enrollable
          );
          assert expect "a waiver opens more or less than the class it names" (
            lib.all (
              kept:
              failing { } {
                grafana = review // {
                  waives = lib.remove kept waivable;
                };
              } == [ "homelab.artex.eligible: grafana is never eligible: ${kept}." ]
              && !(resolvesIn { } {
                grafana = review // {
                  waives = lib.remove kept waivable;
                };
              } (select [ "grafana" ])).success
            ) waivable
          );
          assert expect "a waiver on one entry opens another" (
            failing { } {
              grafana = site "grafana";
              auth = review;
              edge-metrics = review;
            } == [
              "homelab.artex.eligible: ${
                lib.concatMapStringsSep "; " (c: "auth is never eligible: ${c}") waivable
              }; edge-metrics is never eligible: edge."
            ]
          );
          assert expect "a static site that waives fixed-relay passes" (
            failing { } { herman = site "grafana"; } == [
              "homelab.artex.eligible: herman waives fixed-relay, which it is not refused for."
            ]
          );
          assert expect "a listener that waives the class it is refused for is eligible" (
            lib.all
              (
                {
                  patch,
                  name,
                  class,
                }:
                let
                  eligible = {
                    ${name} = review // {
                      waives = [ class ];
                    };
                  };
                in
                failing patch eligible == [
                  "homelab.artex.eligible: ${name} is never eligible: ${class}; ${name} waives ${class}, which only a sam.fleet.sites name may waive."
                ]
                && !(resolvesIn patch eligible (select [ name ])).success
              )
              [
                {
                  patch = { };
                  name = "gateway-admin";
                  class = "edge";
                }
                {
                  patch = { };
                  name = "alloy-http";
                  class = "edge";
                }
                {
                  patch = fixture;
                  name = "ssh-fixture";
                  class = "served-beyond-listeners";
                }
                {
                  patch = fixture;
                  name = "dns-fixture";
                  class = "served-beyond-listeners";
                }
                {
                  patch = { };
                  name = "node-exporter-lenovo-21CB001PMX";
                  class = "served-beyond-listeners";
                }
              ]
          );
          assert expect "a listener that waives a class it is not refused for passes" (
            lib.all (
              class:
              failing fixture {
                artex-fixture = review // {
                  waives = [ class ];
                };
              } == [
                "homelab.artex.eligible: artex-fixture waives ${class}, which only a sam.fleet.sites name may waive."
              ]
            ) waivable
          );
          assert expect "a site naming a waiver twice passes" (
            failing { } {
              herman = site "herman" // {
                waives = static ++ [ "edge" ];
              };
            } == [ "homelab.artex.eligible: herman names a class in waives more than once." ]
          );
          assert expect "the option takes a waiver of ${toString (lib.attrNames unwaivable)}" (
            lib.all
              (
                class:
                rejected fixture {
                  artex-fixture = review // {
                    waives = [ class ];
                  };
                }
              )
              (
                lib.attrNames unwaivable
                ++ [
                  "unserved-site"
                  "unlisted-site"
                ]
              )
          );
          assert expect "a waiver past the option opens one of ${toString (lib.attrNames unwaivable)}" (
            lib.all (class: staysRefused class unwaivable.${class}) (lib.attrNames unwaivable)
          );
          assert expect "a site whose record forwards, calls out or writes on GET is eligible" (
            failing { } {
              auth = site "auth" // {
                writesOnGet = true;
              };
              grafana = site "grafana" // {
                forwards = true;
              };
              herman = site "herman" // {
                callsOut = true;
              };
            } == [
              "homelab.artex.eligible: auth is never eligible: get-writes; grafana is never eligible: forwards; herman is never eligible: calls-out."
            ]
          );
          assert expect "a site sam.fleet.public does not open on the edge's 443 is eligible" (
            failing { public = [ ]; } { herman = site "herman"; } == [
              "homelab.artex.eligible: herman is never eligible: unserved-site; herman waives served-beyond-listeners, which it is not refused for."
            ]
          );
          assert expect "a selected site off the eligible list resolves" (
            refusesIn { } { herman = site "herman"; } (select [
              "grafana"
            ]) "selection: grafana is not on the eligible list"
          );
          assert expect
            "the committed eligible list is other than grafana, herman and node-exporter-asus-b460m"
            (
              builtins.attrNames written == [
                "grafana"
                "herman"
                "node-exporter-asus-b460m"
              ]
            );
          assert expect "the committed eligible list resolves to other than its three tuples" (
            resolvesIn { } written (select [
              "node-exporter-asus-b460m"
              "herman"
              "grafana"
            ]) == {
              success = true;
              value = [
                {
                  listener = "grafana";
                  scheme = "https";
                  name = "grafana.sammasak.dev";
                  address = "192.168.10.110";
                  port = 443;
                  protocol = "tcp";
                }
                {
                  listener = "herman";
                  scheme = "https";
                  name = "herman.sammasak.dev";
                  address = "192.168.10.110";
                  port = 443;
                  protocol = "tcp";
                }
                {
                  listener = "node-exporter-asus-b460m";
                  scheme = "http";
                  name = "node-exporter-asus-b460m.fleet.sammasak.dev";
                  address = "192.168.10.113";
                  port = 9100;
                  protocol = "tcp";
                }
              ];
            }
          );
          assert expect "a committed site entry waives other than the classes its kind is refused for" (
            written.herman.waives == static && written.grafana.waives == waivable
          );
          assert expect "the committed grafana entry stands without the 404 on the outpost's check paths" (
            lib.hasInfix "respond /outpost.goauthentik.io/auth/* 404" caddy.extraConfig
          );
          assert expect
            "the committed grafana entry stands without the 400 on a request target forward auth cannot parse"
            (
              lib.hasInfix "@fragment vars_regexp {http.request.uri} ^[^/]|[#]\n" caddy.extraConfig
              && lib.hasInfix "respond @fragment 400\n" caddy.extraConfig
            );
          assert expect "a real listener off the committed eligible list is selected" (
            refusesIn { } written (select [
              "alertmanager"
            ]) "selection: alertmanager is not on the eligible list"
          );
          assert expect "a never-eligible egress proxy is selected off the committed list" (
            refusesIn fixture written (select [
              "github-egress"
            ]) "selection: github-egress is not on the eligible list"
          );
          assert expect "a never-eligible model endpoint is selected off the committed list" (
            refusesIn { } written (select [
              "paddock-asus"
            ]) "selection: paddock-asus is not on the eligible list"
          );
          "ok"
        );
      };
    };
}
