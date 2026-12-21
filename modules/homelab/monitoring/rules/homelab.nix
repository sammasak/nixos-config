# homelab.yaml with its planned_off placeholder (a plain block scalar, so it parses) rendered from sam.fleet.hosts:
# a sleeping host with a power window and no manualOff is off outside it, any other sleeper always. A plain toFile, so
# evaluating black-pi on x86 builds no aarch64 derivation. A window of any other shape fails rather than misrenders.
{ lib, hosts }:
let
  windowed = lib.filterAttrs (_: h: h.sleeps && h.power != null && !h.power.manualOff) hosts;
  names = lib.attrNames windowed;
  sleeping = lib.attrNames (lib.filterAttrs (_: h: h.sleeps) hosts);
  onDuty = lib.attrNames (
    lib.filterAttrs (_: h: h.sleeps && (h.alwaysOnUntilOwnerSays or null) != null) hosts
  );
  planned = lib.subtractLists onDuty names;

  # "Mon-Fri HH:MM" -> { h, m }; leading zeros dropped for fromJSON
  at =
    what: s:
    let
      m = lib.match "Mon-Fri ([0-9]{2}):([0-9]{2})" s;
      num = x: builtins.fromJSON (if x == "00" then "0" else lib.removePrefix "0" x);
    in
    assert lib.assertMsg (m != null && num (lib.elemAt m 0) < 24 && num (lib.elemAt m 1) < 60)
      "rules/homelab.nix: ${what} '${s}' is not 'Mon-Fri HH:MM'; only that window shape renders to PromQL";
    {
      h = num (lib.elemAt m 0);
      m = num (lib.elemAt m 1);
    };

  windows = lib.unique (
    map (n: {
      wake = at "${n} wake" windowed.${n}.power.wake;
      off = at "${n} off" windowed.${n}.power.off;
    }) names
  );
  window = lib.head windows;
  # PromQL hours are UTC and the fleet's zone (Europe/Stockholm, modules/core/system.nix) is UTC+1 or +2, so this
  # spans both seasons: the summer off to the wake read as UTC, an hour or two late, time for the exporter to come up.
  from = window.off.h - 2;
  until = window.wake;

  matcher =
    neg: ns:
    if lib.length ns == 1 then
      "node${lib.optionalString neg "!"}=\"${lib.head ns}\""
    else
      "node${if neg then "!~" else "=~"}\"${lib.concatStringsSep "|" ns}\"";
  series =
    extra:
    "max by (node) (up{job=\"node-exporter\",sleeps=\"true\"${
      lib.optionalString (onDuty != [ ]) ",${matcher true onDuty}"
    }${extra}})";

  untilClause =
    if until.m == 0 then
      "hour() < ${toString until.h}"
    else
      "hour() < ${toString until.h} or (hour() == ${toString until.h} and minute() < ${toString until.m})";

  lines =
    if planned == [ ] then
      [ (series "") ]
    else
      [
        (series ",${matcher true planned}")
        "or ("
        "  ${series ",${matcher false planned}"}"
        "  and on () ("
        "    hour() >= ${toString from} or ${untilClause}"
        "    or day_of_week() == 0 or day_of_week() == 6"
        "  )"
        ")"
      ];
  expr = lib.concatMapStringsSep "\n" (l: "          " + l) lines;
  placeholder = "          @PLANNED_OFF_EXPR@";
  src = builtins.readFile ./homelab.yaml;
in
assert lib.assertMsg (lib.length windows <= 1)
  "rules/homelab.nix: the windowed hosts ${toString names} do not share one window; planned_off renders one";
assert lib.assertMsg (names == [ ] || (window.off.m == 0 && window.off.h >= 2 && from > until.h))
  "rules/homelab.nix: a power window must power off on the hour, after its wake: ${builtins.toJSON windows}";
assert lib.assertMsg (lib.all (
  n: lib.elem n sleeping
) names) "rules/homelab.nix: a windowed host must sleep";
assert lib.assertMsg (lib.hasInfix placeholder src)
  "rules/homelab.nix: homelab.yaml no longer holds ${placeholder}";
{
  inherit windowed window;
  outside = "hour() >= ${toString from} or ${untilClause} or day_of_week() == 0 or day_of_week() == 6";
  file = builtins.toFile "homelab.yaml" (lib.replaceStrings [ placeholder ] [ expr ] src);
}
