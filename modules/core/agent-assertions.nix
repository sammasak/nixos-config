# Pins the type and default of every sam.herdr, sam.claude and sam.cliTools option, wherever agent-options.nix's imports
# declare it: a leaf that is dropped, added, retyped or given another default fails every host and fleet guest, so a new
# leaf under these namespaces is pinned here too.
{
  config,
  lib,
  options,
  ...
}:
let
  profile = config.sam.profile;
  # nixpkgs' type wording: a lock bump that rewords a type description fails here; update the string, nothing else moved.
  pinned = {
    "herdr.machines" = {
      type = "list of (submodule)";
      default = [ ];
    };
    "herdr.worker.enable" = {
      type = "boolean";
      default = false;
    };
    "herdr.trustedDirs" = {
      type = "list of string matching the pattern /[A-Za-z0-9_./-]*";
      default = [ ];
    };
    "herdr.coordinatorWakeup.enable" = {
      type = "boolean";
      default = false;
    };
    "herdr.coordinatorWakeup.interval" = {
      type = "string";
      default = "2min";
    };
    "herdr.coordinatorWakeup.maxBudgetUsd" = {
      type = "string matching the pattern [0-9]+([.][0-9]+)?";
      default = "1.00";
    };
    "herdr.coordinatorWakeup.mayApprove" = {
      type = "boolean";
      default = false;
    };
    "herdr.coordinatorWakeup.approvalDecision" = {
      type = "null or string matching the pattern https://github\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[1-9][0-9]*#issuecomment-[1-9][0-9]*";
      default = null;
    };
    "herdr.coordinatorWakeup.panes" = {
      type = "list of string";
      default = [ ];
    };
    "herdr.coordinatorWakeup.interactiveQuietSeconds" = {
      type = "null or (unsigned integer, meaning >=0)";
      default = null;
    };
    "herdr.coordinatorWakeup.poolHost" = {
      type = "null or string";
      default = null;
    };
    "claude.bulkReader.enable" = {
      type = "boolean";
      default = false;
    };
    "claude.bulkReader.spillOutput" = {
      type = "boolean";
      default = true;
    };
    "claude.bulkReader.minTokens" = {
      type = "null or (positive integer, meaning >0)";
      default = null;
    };
    "claude.bulkReader.model" = {
      type = "null or string matching the pattern [A-Za-z0-9._-]+";
      default = null;
    };
    "claude.autoCompactWindow" = {
      type = "null or integer between 100000 and 1000000 (both inclusive)";
      default = null;
    };
    "claude.telemetry.enable" = {
      type = "boolean";
      default = profile.nativeOtel;
    };
    "claude.telemetry.resourceAttributes" = {
      type = "attribute set of string matching the pattern [A-Za-z0-9._-]+";
      default = {
        "host.name" = lib.toLower profile.hostname;
      };
    };
    "cliTools.factum.enable" = {
      type = "boolean";
      default = false;
    };
    "cliTools.nixAudit.enable" = {
      type = "boolean";
      default = false;
    };
  };
  # names from the attribute path, not o.loc: a container guest's loc carries its own prefix (pool1.sam...)
  leaves =
    prefix: set:
    lib.concatLists (
      lib.mapAttrsToList (
        n: v: if lib.isOption v then [ (lib.nameValuePair (prefix + n) v) ] else leaves "${prefix}${n}." v
      ) set
    );
  declared = lib.listToAttrs (
    leaves "" {
      inherit (options.sam) herdr claude cliTools;
    }
  );
  differs =
    name:
    !(declared ? ${name})
    || !(pinned ? ${name})
    || declared.${name}.type.description != pinned.${name}.type
    || (declared.${name}.default or "<none>") != pinned.${name}.default;
  wrong = lib.filter differs (lib.unique (lib.attrNames declared ++ lib.attrNames pinned));
in
{
  assertions = [
    {
      assertion = wrong == [ ];
      message = "sam.* agent options whose declaration differs from modules/core/agent-assertions.nix's pin (missing, unpinned, retyped or another default): ${lib.concatStringsSep ", " wrong}.";
    }
  ];
}
