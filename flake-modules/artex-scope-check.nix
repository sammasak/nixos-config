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
  dials =
    vhost:
    lib.length (lib.splitString "reverse_proxy" vhost) - 1
    + lib.count (line: lib.trim line == "import authentik") (lib.splitString "\n" vhost);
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
    patch: eligible: map (a: a.message) (lib.filter (a: !a.assertion) (eval patch eligible).assertions);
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
          assert expect "the seven sites are not sam.fleet.sites ${toString (eval { } { }).sam.fleet.sites}" (
            (eval { } { }).sam.fleet.sites == sites
          );
          assert expect "lib/artex-scope.nix lists other sites than sam.fleet.sites" (
            lib.attrNames scope.siteUpstreams == sites
          );
          assert expect "a planted proxy or forward auth is not counted" (
            dials "reverse_proxy a\nhandle {\n  reverse_proxy b\n}" == 2
            && dials "route {\n  import authentik\n  reverse_proxy a\n}" == 2
            && dials "file_server" == 0
          );
          assert expect
            "the edge's Caddy dials more or fewer upstreams for a site than lib/artex-scope.nix lists"
            (
              lib.all (
                name:
                dials acer-swift.config.services.caddy.virtualHosts."${name}.sammasak.dev".extraConfig
                == lib.length scope.siteUpstreams.${name}
              ) sites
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
                  name = "gateway-api";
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
          assert expect "the committed eligible list is node-exporter-asus-b460m alone" (
            builtins.attrNames written == [ "node-exporter-asus-b460m" ]
          );
          assert expect "the committed eligible list resolves node-exporter-asus-b460m alone" (
            resolvesIn { } written (select [ "node-exporter-asus-b460m" ]) == {
              success = true;
              value = [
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
