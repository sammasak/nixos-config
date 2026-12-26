{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  refused = (import ../../lib/artex-scope.nix lib).refusals { inherit config; };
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
    description = "The listeners and edge sites ARTEX may assess (ADR 0100, Scope; nixos-config#2041), opt-in, keyed by a sam.fleet.listeners name or a sam.fleet.sites name, each with its review record, added by one reviewed PR per entry. A sam.fleet.sites name is the site itself, <site>.<domain> on the edge's 443, never a listener of the same name. Address, port and protocol come from sam.fleet, never from here. An entry fails evaluation if it names neither or is refused for a class. No entry can waive these: an egress proxy, a store cache, the model endpoint (Paddock, the gateway and its site), ARTEX itself (its site and listeners), a name whose GET writes (the ntfy site), a port other than TCP or zero, or a record that forwards, calls out or writes on GET. A sam.fleet.sites name alone passes these, only by naming the class in waives, and a listener never: the edge host, a site name, a port sam.fleet.public also opens on its host or on every port of one of its interfaces (SSH, DNS, the tailnet), and a site Caddy proxies to its fixed upstreams (lib/artex-scope.nix).";
    type = types.attrsOf (
      types.submodule {
        options = {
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
            description = "The HTTP methods the listener answers.";
          };
          routes = text "Its routes, or where they are listed.";
          authentication = text "How it authenticates a caller, or none.";
          forwards = stated "A GET with no credential can make it relay to a destination, or with a credential, that the request selects, or to anything but the fixed upstreams lib/artex-scope.nix lists for a site of this name; a listener has none, so any relay counts. true makes it never eligible.";
          callsOut = stated "Answering a GET with no credential makes it, or the upstream that GET reaches, call anything but those fixed upstreams; true makes it never eligible.";
          writesOnGet = stated "A GET with no credential can create, change or delete something another caller can observe, start a job or send a message; true makes it never eligible.";
          worstCaseGet = text "The most a single GET can cost or change.";
          waives = mkOption {
            type = types.listOf (
              types.enum [
                "edge"
                "edge-site"
                "fixed-relay"
                "served-beyond-listeners"
              ]
            );
            default = [ ];
            description = "The refusal classes this entry is admitted past, for a sam.fleet.sites name only: each one it would otherwise be refused for, once, and no other; the reason is in the reviewedIn PR. A site that waives fixed-relay writes routes, authentication and worstCaseGet about the upstream a GET with no credential reaches, naming the gate that stops it. No other class can be waived, and no listener can waive any.";
          };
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
