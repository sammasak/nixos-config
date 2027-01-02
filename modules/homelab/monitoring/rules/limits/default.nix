{ lib }:
let
  limits = {
    NodeMemoryHighUtilization = {
      metric = "node_memory_MemTotal_bytes";
      above.warning = 90;
    };
    NodeFilesystemSpaceFillingUp = {
      metric = "node_filesystem_size_bytes";
      below = {
        warning = 15;
        critical = 10;
      };
    };
    NodeFilesystemAlmostOutOfSpace = {
      metric = "node_filesystem_size_bytes";
      below = {
        warning = 5;
        critical = 3;
      };
    };
    NodeTemperatureHigh = {
      metric = "node_thermal_zone_temp";
      above.warning = 85;
    };
    NodeHwmonTemperatureHigh = {
      metric = "node_hwmon_temp_celsius";
      above.warning = 92;
    };
    NodeCoreTemperatureNearTrip = {
      metric = "node_hwmon_temp_celsius";
      above.warning = 95;
    };
    FactoryReviewUnclaimed = {
      metric = "factory_state_unassigned_oldest_seconds";
      above.warning = 20 * 60;
    };
    FactoryHeavyLockWait = {
      metric = "worker_heavy_lock_wait_seconds";
      above.warning = 20 * 60;
    };
    HerdrPaneBlocked = {
      metric = "herdr_pane_blocked_seconds";
      above = {
        worker = 600;
        viewer = 7200;
      };
    };
  };
  levelsOf = l: l.above or l.below;
  placeholders = lib.concatLists (
    lib.mapAttrsToList (
      name: l:
      lib.mapAttrsToList (level: v: {
        from = "@limit.${name}.${level}@";
        to = toString v;
      }) (levelsOf l)
    ) limits
  );
  render =
    text:
    let
      out = lib.replaceStrings (map (p: p.from) placeholders) (map (p: p.to) placeholders) text;
    in
    assert lib.assertMsg (!lib.hasInfix "@limit." out)
      "rules/limits: a rule names a limit that rules/limits/default.nix does not declare: ${toString (lib.filter builtins.isList (builtins.split "(@limit\\.[A-Za-z0-9.]+@)" out))}";
    out;
  colour = level: if level == "critical" then "red" else "orange";
  pick =
    ref:
    let
      r = if builtins.isString ref then { limit = ref; } else ref;
      parts = lib.splitString "." r.limit;
      l =
        limits.${lib.head parts}
        or (throw "rules/limits: a panel names ${r.limit}, not in rules/limits/default.nix");
      levels = levelsOf l;
      chosen =
        if lib.length parts == 2 then { ${lib.last parts} = levels.${lib.last parts}; } else levels;
      flip = r ? from;
      above = (l ? above) != flip;
    in
    map (level: {
      inherit above;
      color = colour level;
      value = if flip then r.from - chosen.${level} else chosen.${level};
    }) (lib.attrNames chosen);
  steps =
    refs:
    let
      marks = lib.concatMap pick refs;
      above = lib.all (m: m.above) marks;
      sorted = lib.sort (a: b: a.value < b.value) marks;
      severest = (if above then lib.last sorted else lib.head sorted).color;
    in
    assert lib.assertMsg (
      above || lib.all (m: !m.above) marks
    ) "rules/limits: one panel shows limits from above and from below: ${builtins.toJSON refs}";
    if above then
      [
        {
          color = "green";
          value = null;
        }
      ]
      ++ map (m: { inherit (m) color value; }) sorted
    else
      [
        {
          color = severest;
          value = null;
        }
      ]
      ++ lib.imap1 (i: m: {
        color = if i == lib.length sorted then "green" else (lib.elemAt sorted i).color;
        inherit (m) value;
      }) sorted;
  panel =
    p:
    if p ? alertLimits then
      removeAttrs p [ "alertLimits" ]
      // {
        fieldConfig = lib.recursiveUpdate (p.fieldConfig or { }) {
          defaults = {
            thresholds = {
              mode = "absolute";
              steps = steps p.alertLimits;
            };
          }
          // lib.optionalAttrs (p.type or null == "timeseries") {
            custom.thresholdsStyle.mode = p.fieldConfig.defaults.custom.thresholdsStyle.mode or "line";
          };
        };
      }
    else
      p;
in
{
  inherit
    limits
    levelsOf
    render
    panel
    ;
  file = path: builtins.toFile (baseNameOf path) (render (builtins.readFile path));
}
