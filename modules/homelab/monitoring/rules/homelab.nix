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

  dayNumbers = {
    Sun = 0;
    Mon = 1;
    Tue = 2;
    Wed = 3;
    Thu = 4;
    Fri = 5;
    Sat = 6;
  };
  daysOf =
    spec:
    if spec == "*-*-*" then
      lib.range 0 6
    else
      lib.concatMap (
        part:
        let
          ends = map (d: dayNumbers.${d}) (lib.splitString "-" part);
        in
        lib.range (lib.head ends) (lib.last ends)
      ) (lib.splitString "," spec);
  at =
    what: s:
    let
      m = lib.match "(\\*-\\*-\\*|[A-Z][a-z]{2}([-,][A-Z][a-z]{2})*) ([0-9]{2}):([0-9]{2})" s;
      num = x: builtins.fromJSON (if x == "00" then "0" else lib.removePrefix "0" x);
    in
    assert lib.assertMsg (m != null && num (lib.elemAt m 2) < 24 && num (lib.elemAt m 3) < 60)
      "rules/homelab.nix: ${what} '${s}' is not '<days> HH:MM'; only that window shape renders to PromQL";
    {
      days = daysOf (lib.head m);
      h = num (lib.elemAt m 2);
      m = num (lib.elemAt m 3);
    };
  windowOf = n: power: {
    wakes = map (at "${n} wake") (lib.toList power.wake);
    off = at "${n} off" power.off;
  };
  windows = lib.unique (map (n: windowOf n windowed.${n}.power) names);
  window = lib.head windows;
  dayIs = ds: "(${lib.concatMapStringsSep " or " (d: "day_of_week() == ${toString d}") ds})";
  before =
    t:
    if t.m == 0 then
      "hour() < ${toString t.h}"
    else
      "hour() < ${toString t.h} or (hour() == ${toString t.h} and minute() < ${toString t.m})";
  # PromQL hours are UTC and the fleet's zone (Europe/Stockholm, modules/core/system.nix) is UTC+1 or +2, so this
  # spans both seasons: the summer off to the wake read as UTC, an hour or two late, time for the exporter to come up.
  outsideOf =
    w:
    let
      woken = lib.concatMap (t: t.days) w.wakes;
      asleep = lib.filter (d: !lib.elem d woken) (lib.range 0 6);
    in
    lib.concatStringsSep " or " (
      [ "hour() >= ${toString (w.off.h - 2)}" ]
      ++ map (t: "(${dayIs t.days} and (${before t}))") w.wakes
      ++ lib.optional (asleep != [ ]) (dayIs asleep)
    );
  fits =
    w:
    w.off.m == 0
    && w.off.h >= 2
    && lib.all (t: w.off.h - 2 > t.h && lib.all (d: lib.elem d w.off.days) t.days) w.wakes;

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

  lines =
    if planned == [ ] then
      [ (series "") ]
    else
      [
        (series ",${matcher true planned}")
        "or ("
        "  ${series ",${matcher false planned}"}"
        "  and on () ("
        "    ${outsideOf window}"
        "  )"
        ")"
      ];
  expr = lib.concatMapStringsSep "\n" (l: "          " + l) lines;
  placeholder = "          @PLANNED_OFF_EXPR@";
  src = (import ./limits { inherit lib; }).render (builtins.readFile ./homelab.yaml);
in
assert lib.assertMsg (lib.length windows <= 1)
  "rules/homelab.nix: the windowed hosts ${toString names} do not share one window; planned_off renders one";
assert lib.assertMsg (names == [ ] || fits window)
  "rules/homelab.nix: a power window must power off on the hour, after its wake, on each day it wakes: ${builtins.toJSON windows}";
assert lib.assertMsg (lib.all (
  n: lib.elem n sleeping
) names) "rules/homelab.nix: a windowed host must sleep";
assert lib.assertMsg (lib.hasInfix placeholder src)
  "rules/homelab.nix: homelab.yaml no longer holds ${placeholder}";
{
  inherit windowed;
  outsideOf = n: power: outsideOf (windowOf n power);
  file = builtins.toFile "homelab.yaml" (lib.replaceStrings [ placeholder ] [ expr ] src);
}
