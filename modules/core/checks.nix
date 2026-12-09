{ lib, ... }:
{
  config._module.args.factsCheck =
    pkgs: name: script: facts:
    pkgs.runCommand "${name}-check" { nativeBuildInputs = [ pkgs.python3 ]; } ''
      python3 -I ${script} ${pkgs.writeText "${name}-facts.json" (builtins.toJSON facts)}
      touch $out
    '';

  config._module.args.failedAssertions =
    c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);

  options.sam.checks = lib.mkOption {
    type = lib.types.attrsOf lib.types.package;
    default = { };
    description = "Checks the module that owns an assertion declares, as derivations that fail on a broken fact: the module computes the facts from its own config (seeds through extendModules) and passes them to its test as a file. The gate builds them as `sam.<host>.<name>`; an unchanged derivation is already in the store, so a head that leaves the module alone records it present.";
  };
}
