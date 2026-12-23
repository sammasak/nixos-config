# Pins every sam.herdr, sam.claude and sam.cliTools leaf: one added, dropped, retyped or re-defaulted fails every
# host and guest until its row here changes with it.
{
  config,
  lib,
  options,
  ...
}:
let
  inherit (lib) types;
  profile = config.sam.profile;
  pin = type: default: { inherit type default; };
  pinned = {
    "herdr.machines" = pin (types.listOf (types.submodule { })) [ ];
    "herdr.worker.enable" = pin types.bool false;
    "herdr.trustedDirs" = pin (types.listOf (types.strMatching "/[A-Za-z0-9_./-]*")) [ ];
    "claude.bulkReader.enable" = pin types.bool false;
    "claude.bulkReader.spillOutput" = pin types.bool true;
    "claude.bulkReader.minTokens" = pin (types.nullOr types.ints.positive) null;
    "claude.bulkReader.model" = pin (types.nullOr (types.strMatching "[A-Za-z0-9._-]+")) null;
    "claude.memorySync.enable" = pin types.bool false;
    "claude.nightlyRetro.enable" = pin types.bool false;
    "claude.autoCompactWindow" = pin (types.nullOr (types.ints.between 100000 1000000)) null;
    "claude.telemetry.enable" = pin types.bool profile.nativeOtel;
    "claude.telemetry.endpoint" =
      pin (types.strMatching "http://[0-9.]+:[0-9]+") "http://127.0.0.1:4319";
    "claude.telemetry.resourceAttributes" = pin (types.attrsOf (types.strMatching "[A-Za-z0-9._-]+")) {
      "host.name" = lib.toLower profile.hostname;
    };
    "cliTools.factum.enable" = pin types.bool false;
    "cliTools.nixAudit.enable" = pin types.bool false;
  };
  # names from the attribute path, not o.loc: a container guest's loc carries its own prefix (agent1.sam...)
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
  wrong = lib.filter (
    name:
    !(declared ? ${name})
    || !(pinned ? ${name})
    || declared.${name}.type.description != pinned.${name}.type.description
    || (declared.${name}.default or "<none>") != pinned.${name}.default
  ) (lib.unique (lib.attrNames declared ++ lib.attrNames pinned));
in
{
  assertions = [
    {
      assertion = wrong == [ ];
      message = "sam.* agent options whose declaration differs from modules/core/agent-assertions.nix's pin (missing, unpinned, retyped or another default): ${lib.concatStringsSep ", " wrong}.";
    }
  ];
}
