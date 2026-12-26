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
    description = "The listeners ARTEX may assess (ADR 0100, Scope; nixos-config#2041), opt-in, keyed by their sam.fleet.listeners name, each with its review record, added by one reviewed PR per listener. Address, port and protocol come from sam.fleet, never from here. An entry fails evaluation if it names no listener or a never-eligible one: an egress proxy, a store cache, Paddock, any listener on the edge host or named like a site, a port sam.fleet.public also opens on its host or on every port of one of its interfaces (SSH, DNS, the tailnet), a port other than TCP or zero, or a record that forwards or calls out (lib/artex-scope.nix).";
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
