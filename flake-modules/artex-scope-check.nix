{ lib, ... }:
let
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
    worstCaseGet = "one static page";
    reviewedIn = "sammasak/nixos-config#2041";
  };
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
  nonWaivable = [
    "egress-proxy"
    "model-endpoint"
    "store-cache"
    "not-tcp"
    "zero-port"
    "forwards"
    "calls-out"
  ];
  site =
    waives:
    review
    // {
      kind = "site";
      inherit waives;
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
            refuses written (select [
              "github-egress"
            ]) "selection: github-egress is not on the eligible list"
          );
          assert expect "a never-eligible model endpoint is selected off the committed list" (
            refusesIn { } written (select [
              "paddock-asus"
            ]) "selection: paddock-asus is not on the eligible list"
          );
          assert expect "a site entry resolves to the edge host, 443, https and its public name" (
            resolves {
              grafana = site [
                "edge"
                "edge-site"
                "served-beyond-listeners"
              ];
            } (select [ "grafana" ]) == {
              success = true;
              value = [
                {
                  site = "grafana";
                  scheme = "https";
                  name = "grafana.sammasak.dev";
                  address = "192.168.10.110";
                  port = 443;
                  protocol = "tcp";
                }
              ];
            }
          );
          assert expect "a site that does not waive served-beyond-listeners stays refused" (
            lib.any (lib.hasInfix "grafana is never eligible: served-beyond-listeners") (
              failing fixture {
                grafana = site [
                  "edge"
                  "edge-site"
                ];
              }
            )
            && !(resolves {
              grafana = site [
                "edge"
                "edge-site"
              ];
            } (select [ "grafana" ])).success
          );
          assert expect "a site-kind entry keyed by a non-site name is refused" (
            lib.any (lib.hasInfix "artex-fixture is not a sam.fleet.sites name") (
              failing fixture { artex-fixture = site [ ]; }
            )
            && !(resolves { artex-fixture = site [ ]; } (select [ "artex-fixture" ])).success
          );
          assert expect "a waiver opens its class for its entry alone and another entry still refuses" (
            let
              s = {
                edge-metrics = review // {
                  waives = [ "edge" ];
                };
                gateway-api = review;
              };
              msgs = failing fixture s;
            in
            lib.any (lib.hasInfix "gateway-api is never eligible: edge") msgs
            && !lib.any (lib.hasInfix "edge-metrics is never eligible") msgs
            && (resolves {
              edge-metrics = review // {
                waives = [ "edge" ];
              };
            } (select [ "edge-metrics" ])).success
            && !(resolves s (select [
              "edge-metrics"
              "gateway-api"
            ])).success
          );
          assert expect "waiving a class the entry does not hit leaves its real class refused" (
            lib.any (lib.hasInfix "edge-metrics is never eligible: edge") (
              failing fixture {
                edge-metrics = review // {
                  waives = [ "edge-site" ];
                };
              }
            )
            && !(resolves {
              edge-metrics = review // {
                waives = [ "edge-site" ];
              };
            } (select [ "edge-metrics" ])).success
          );
          assert expect "a waiver naming any hard class is rejected" (
            lib.all (
              c:
              rejected fixture {
                artex-fixture = review // {
                  waives = [ c ];
                };
              }
            ) nonWaivable
          );
          "ok"
        );
      };
    };
}
