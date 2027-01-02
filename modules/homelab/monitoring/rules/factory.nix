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
  repos = "herman|nixos-config|skills";
  throughputLow = 0.5;
  series =
    state: ''factory_state_oldest_seconds{job="node-exporter",repo=~"${repos}",state="${state}"}'';
  over = lib.concatMapStringsSep " or " (
    s: "${series (lib.elemAt s 1)} > 2 * ${toString (limit s)} * 60"
  ) limited;
  rendered =
    lib.replaceStrings
      [ "@OVER_LIMIT@" "@LIMITED_STATES@" "@STATE_LIMITS@" "@THROUGHPUT_LOW@" "@THROUGHPUT_LOW_PERCENT@" ]
      [
        over
        (lib.concatMapStringsSep "|" (s: lib.elemAt s 1) limited)
        (lib.concatMapStringsSep ", " (s: "${lib.elemAt s 1} ${toString (limit s)} min") limited)
        (toString throughputLow)
        (toString (builtins.floor (throughputLow * 100)))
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
  inherit repos throughputLow;
  stateAlertSeconds = lib.listToAttrs (
    map (s: lib.nameValuePair (lib.elemAt s 1) (2 * limit s * 60)) limited
  );
  alertNames = map lib.head (
    lib.filter lib.isList (builtins.split "
 +- alert: ([A-Za-z]+)" rendered)
  );
}
