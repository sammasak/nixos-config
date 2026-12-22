# The shipping rules (docs/shipping.md), every number from ../shipping-policy.json: HostBehindMain, and per policy value
# its setting and the reading of the metric it is tuned by, for the Shipping dashboard's policy row.
{
  lib,
  policy,
}:
let
  a = policy.alerts;
  alert =
    name: expr: summary: extra:
    {
      inherit expr;
      alert = name;
      # HostBehindMain alone has none: its upHours is its for
      "for" = "${toString a.${name}.forMinutes.value}m";
      labels = {
        severity = "warning";
        team = "shipping";
      };
      annotations = {
        inherit summary;
        description = "${summary} The threshold is in modules/homelab/monitoring/shipping-policy.json (alerts.${name}); change it by a PR that quotes the Shipping dashboard (docs/shipping.md).";
        # the alert's own expression: run, it returns each series past its threshold, with its value
        query = expr;
        runbook_url = "https://github.com/sammasak/nixos-config/blob/main/docs/shipping.md#alerts";
      };
    }
    // extra;
  # every leaf of the policy: { value, tunedBy } at a dotted path
  leaves = lib.collect (v: v ? tunedBy) (
    lib.mapAttrsRecursiveCond (v: !(v ? tunedBy)) (
      path: v: v // { path = lib.concatStringsSep "." path; }
    ) policy
  );
  setting = v: if builtins.isList v then toString (builtins.length v) else toString v;
in
{
  groups = [
    {
      name = "shipping.policy";
      rules = lib.concatMap (l: [
        {
          record = "shipping:policy_setting";
          expr = "vector(${setting l.value})";
          labels = {
            policy = l.path;
            tuned_by = l.tunedBy;
          };
        }
        {
          record = "shipping:policy_reading";
          expr = "max(${l.tunedBy})";
          labels.policy = l.path;
        }
      ]) leaves;
    }
    {
      name = "shipping.notify";
      rules = [
        {
          record = "shipping:notify_open_from_minute";
          expr = "vector(${toString (builtins.floor (policy.notify.quietUntilUtcHour.value * 60))})";
        }
        {
          record = "shipping:notify_open_until_minute";
          expr =
            assert lib.assertMsg (policy.notify.quietFromUtcHour.value > policy.notify.quietUntilUtcHour.value)
              "shipping-policy.json: notify's quiet hours must span midnight; shipping:notify_open_*_minute bound the day between them";
            "vector(${toString (builtins.floor (policy.notify.quietFromUtcHour.value * 60) - 5)})";
        }
      ];
    }
    {
      name = "shipping.alerts";
      rules = [
        # for: hours up and behind in a row, so a host that slept through a merge is not paged the minute it wakes.
        # node is the collector's host (the scrape target's label wins; the series' own is exported_node): name host,
        # and join the host's own up on exported_node, or every host counts as up while the collector is
        (alert "HostBehindMain"
          ''shipping_deploy_lag_hours > ${toString a.HostBehindMain.maxHours.value} and on (exported_node) label_replace(up{job="node-exporter"}, "exported_node", "$1", "node", "(.+)") == 1''
          "{{ $labels.host }} runs a deploy {{ $value | humanize }} h behind main. From lenovo: just dry-activate {{ $labels.host }}, then just deploy {{ $labels.host }} (the host label is the flake attribute, lenovo for lenovo-21CB001PMX; msi and asus only in their power window)."
          { "for" = "${toString a.HostBehindMain.upHours.value}h"; }
        )
      ];
    }
  ];
}
