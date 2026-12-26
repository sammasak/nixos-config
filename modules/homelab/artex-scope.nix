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
    description = "The listeners and edge sites ARTEX may assess (ADR 0100, Scope; nixos-config#2041), opt-in, keyed by a sam.fleet.listeners name or a sam.fleet.sites name, each with its review record, added by one reviewed PR per entry. A sam.fleet.sites name is the site itself, <site>.<domain> on the edge's 443, never a listener of the same name. Address, port and protocol come from sam.fleet, never from here. An entry fails evaluation if it names neither or is refused for a class: an egress proxy, a store cache, Paddock, a port other than TCP or zero, or a record that forwards or calls out, none of which an entry can waive; and the edge host, a site name, or a port sam.fleet.public also opens on its host or on every port of one of its interfaces (SSH, DNS, the tailnet), which a sam.fleet.sites name alone passes, only by naming that class in waives, and a listener never (lib/artex-scope.nix).";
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
          forwards = stated "It relays a request to another destination; true makes it never eligible.";
          callsOut = stated "Answering a request makes it call another service; true makes it never eligible.";
          worstCaseGet = text "The most a single GET can cost or change.";
          waives = mkOption {
            type = types.listOf (
              types.enum [
                "edge"
                "edge-site"
                "served-beyond-listeners"
              ]
            );
            default = [ ];
            description = "The refusal classes this entry is admitted past, for a sam.fleet.sites name only: each one it would otherwise be refused for, once, and no other; the reason is in the reviewedIn PR. No other class can be waived, and no listener can waive any.";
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
