{
  config,
  inputs,
  lib,
  ...
}:
let
  scaffold =
    { config, ... }:
    {
      options.x86Checks = lib.mkOption {
        type = lib.types.lazyAttrsOf (lib.types.functionTo lib.types.package);
        default = { };
        description = ''
          Flake checks for x86_64-linux alone, each a function of the perSystem pkgs, self' and pythonCheck.
          `pythonCheck name { scripts.<n> = [ shell words ]; after = shell text; <runCommand env> }` runs ruff,
          mypy --strict and `python3 -I scripts/test-<n>.py scripts/<n>.py <words>` per script; the words are pasted
          unquoted, and `after` (default `touch "$out"`) must create $out.
        '';
      };
      config.perSystem =
        {
          system,
          pkgs,
          self',
          ...
        }:
        let
          lines =
            n: args:
            let
              script = ../scripts + "/${n}.py";
            in
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${script} ${../scripts + "/test-${n}.py"}
              mypy --strict --cache-dir "$TMPDIR/mypy" ${script}
              python3 -I ${../scripts + "/test-${n}.py"} ${script}${lib.concatMapStrings (a: " ${a}") args}
            '';
          pythonCheck =
            name: env:
            assert lib.assertMsg (
              env.scripts != { }
            ) "pythonCheck ${name}: no scripts, so it would test nothing";
            pkgs.runCommand name (
              removeAttrs env [
                "scripts"
                "after"
              ]
              // {
                nativeBuildInputs = [
                  pkgs.python3
                  pkgs.ruff
                  pkgs.mypy
                ]
                ++ env.nativeBuildInputs or [ ];
              }
            ) (lib.concatStrings (lib.mapAttrsToList lines env.scripts) + env.after or "touch \"$out\"\n");
        in
        {
          checks = lib.optionalAttrs (system == "x86_64-linux") (
            lib.mapAttrs (_: check: check { inherit pkgs self' pythonCheck; }) config.x86Checks
          );
        };
    };
  seeded = inputs.flake-parts.lib.mkFlake { inherit inputs; } {
    inherit (config) systems;
    imports = [ scaffold ];
    x86Checks.seed = { pkgs, ... }: pkgs.emptyFile;
  };
in
{
  imports = [ scaffold ];
  x86Checks.x86-checks =
    { pkgs, ... }:
    assert lib.assertMsg (
      lib.mapAttrs (_: lib.attrNames) seeded.checks
      == lib.genAttrs config.systems (s: lib.optional (s == "x86_64-linux") "seed")
    ) "x86-check: a seeded x86Checks entry is not a check on x86_64-linux alone";
    pkgs.writeText "x86-checks" "";
}
