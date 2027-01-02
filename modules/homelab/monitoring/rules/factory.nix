{ lib }:
let
  table = lib.importJSON ../../../../pkgs/factory-machine/table.json;
  workItem = lib.filter (r: lib.head r == "work-item");
  entered = map (r: lib.elemAt r 4) (lib.filter (r: lib.elemAt r 1 == "[*]") (workItem table.rows));
  limited = lib.filter (s: lib.elemAt s 3 != null && !lib.elem (lib.elemAt s 1) entered) (
    workItem table.states
  );
  limit =
    s:
    lib.foldl' lib.max (lib.elemAt s 3) (
      map (z: lib.elemAt z 3) (lib.filter (z: lib.elemAt z 1 == lib.elemAt s 1) (workItem table.sizes))
    );
  series =
    state:
    ''factory_state_oldest_seconds{job="node-exporter",repo=~"herman|nixos-config|skills",state="${state}"}'';
  over = lib.concatMapStringsSep " or " (
    s: "${series (lib.elemAt s 1)} > 2 * ${toString (limit s)} * 60"
  ) limited;
  rendered =
    lib.replaceStrings
      [ "@OVER_LIMIT@" "@LIMITED_STATES@" "@STATE_LIMITS@" ]
      [
        over
        (lib.concatMapStringsSep "|" (s: lib.elemAt s 1) limited)
        (lib.concatMapStringsSep ", " (s: "${lib.elemAt s 1} ${toString (limit s)} min") limited)
      ]
      ((import ./limits { inherit lib; }).render (builtins.readFile ./factory.yaml));
in
assert lib.assertMsg (limited != [ ])
  "rules/factory.nix: pkgs/factory-machine/table.json has no work-item state with a limit that the exporter ages";
assert lib.assertMsg (
  lib.length (builtins.split "@[A-Z_]+@" rendered) == 1
) "rules/factory.nix: the rendered rules still hold a placeholder (@...@)";
{
  file = builtins.toFile "factory.yaml" rendered;
}
