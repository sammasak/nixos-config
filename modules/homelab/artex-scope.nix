{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  scope = import ../../lib/artex-scope.nix lib;
  refused = scope.refusals { inherit config; };
  text =
    description:
    mkOption {
      type = types.nonEmptyStr;
      inherit description;
    };
  stated =
    description:
    mkOption {
      type = types.bool;
      inherit description;
    };
in
{
  options.homelab.artex.eligible = mkOption {
    default = { };
    description = "The targets ARTEX may assess (ADR 0100, Scope; nixos-config#2041), opt-in, each with its review record, added by one reviewed PR per target. A listener-kind entry is keyed by its sam.fleet.listeners name; a site-kind entry is keyed by its sam.fleet.sites name and stands for the edge Caddy vhost on the edge host port 443. Address, port, scheme and name come from sam.fleet, never from here: a listener resolves to its host, port and protocol, a site to the edge host address, 443, https and <site>.<domain> for SNI and Host. An entry fails evaluation if it names no listener or site, or a never-eligible class its waives does not open: an egress proxy, a store cache, Paddock, the edge, a site, a listener a sam.fleet.public entry serves beyond its own listener, a port other than TCP or zero, or a record that forwards or calls out. Only edge, edge-site and served-beyond-listeners may be waived, and only for the one entry that names them; the rest are hard (lib/artex-scope.nix).";
    type = types.attrsOf (
      types.submodule {
        options = {
          kind = mkOption {
            type = types.enum [
              "listener"
              "site"
            ];
            default = "listener";
            description = "listener: the entry key is a sam.fleet.listeners name and resolves to that host, port and protocol. site: the entry key is a sam.fleet.sites name served by the edge Caddy, and resolves to the sam.fleet edge host address, port 443, https and <site>.<domain> for SNI and Host; a site is on the edge host and a site and served beyond a listener, so it must waive edge, edge-site and served-beyond-listeners.";
          };
          waives = mkOption {
            type = types.listOf (types.enum scope.waivable);
            default = [ ];
            description = "The scope refusal classes this one entry opens for itself; only ${lib.concatStringsSep ", " scope.waivable} may be named and the enum rejects every hard class (egress-proxy, model-endpoint, store-cache, not-tcp, zero-port, forwards, calls-out). A waiver opens its classes for this entry alone: another entry, and a class this entry hits but does not name, stay refused. Its justification is the entry's own routes, authentication and worstCaseGet (lib/artex-scope.nix).";
          };
          methods = mkOption {
            type = types.nonEmptyListOf (
              types.enum [
                "GET"
                "HEAD"
                "OPTIONS"
                "POST"
                "PUT"
                "PATCH"
                "DELETE"
              ]
            );
            description = "The HTTP methods the target answers.";
          };
          routes = text "Its routes, or where they are listed.";
          authentication = text "How it authenticates a caller, or none.";
          forwards = stated "It relays a request to another destination; true makes it never eligible.";
          callsOut = stated "Answering a request makes it call another service; true makes it never eligible.";
          worstCaseGet = text "The most a single GET can cost or change.";
          reviewedIn = mkOption {
            type = types.strMatching "sammasak/nixos-config#[1-9][0-9]*";
            description = "The PR that added this entry, as sammasak/nixos-config#N.";
          };
        };
      }
    );
  };

  config.assertions = [
    {
      assertion = refused == [ ];
      message = "homelab.artex.eligible: ${lib.concatStringsSep "; " refused}.";
    }
  ];
}
