{ lib }:
let
  look = import ./factory-look.nix;
  inherit (look) ink status prom;
in
rec {
  inherit ink status prom;
  loki = {
    type = "loki";
    uid = "loki";
  };
  job = ''job="node-exporter"'';
  github = "https://github.com/sammasak";
  active = "ready|running|review|fix|mergeable|merged_not_live";
  steps = [
    "ready"
    "running"
    "review"
    "fix"
    "mergeable"
    "merged_not_live"
    "hold"
  ];
  grid = x: y: w: h: {
    inherit
      x
      y
      w
      h
      ;
  };
  step = color: value: { inherit color value; };
  alarm = warn: bad: [
    (step status.ok null)
    (step status.near warn)
    (step status.over bad)
  ];
  instant = refId: expr: legend: {
    datasource = prom;
    inherit refId expr;
    legendFormat = legend;
    instant = true;
    range = false;
  };
  table = refId: expr: instant refId expr "__auto" // { format = "table"; };
  ranged = refId: expr: legend: {
    datasource = prom;
    inherit refId expr;
    legendFormat = legend;
    instant = false;
    range = true;
  };
  byName = name: properties: {
    matcher = {
      id = "byName";
      options = name;
    };
    inherit properties;
  };
  prop = id: value: { inherit id value; };
  link = title: url: { inherit title url; };
  fixed = colour: {
    mode = "fixed";
    fixedColor = colour;
  };
  none = [
    {
      type = "special";
      options = {
        match = "null+nan";
        result = {
          text = "none";
          index = 0;
        };
      };
    }
  ];
  tile =
    {
      title,
      description,
      gridPos,
      expr,
      unit ? "none",
      steps ? null,
      links ? [ ],
      decimals ? 0,
      datasource ? prom,
    }:
    {
      type = "stat";
      inherit
        title
        description
        gridPos
        datasource
        ;
      targets = [ (instant "A" expr "" // { inherit datasource; }) ];
      fieldConfig = {
        defaults = {
          inherit unit decimals links;
          noValue = "no data";
          color.mode = "thresholds";
          thresholds = {
            mode = "absolute";
            steps = if steps == null then [ (step "text" null) ] else steps;
          };
        };
        overrides = [ ];
      };
      options = {
        colorMode = if steps == null then "none" else "value";
        graphMode = "none";
        justifyMode = "center";
        textMode = "value";
        reduceOptions = {
          calcs = [ "lastNotNull" ];
          fields = "";
          values = false;
        };
      };
    };
  text = title: gridPos: content: {
    type = "text";
    inherit title gridPos;
    description = "";
    options = {
      mode = "markdown";
      inherit content;
    };
  };
  numbered = lib.imap1 (id: p: p // { inherit id; });
  mergedSince =
    selector: seconds:
    "count by (repo) (factory_pr_merged_timestamp_seconds{${job}${selector}} > time() - ${toString seconds})";
  mergedBefore =
    selector: seconds:
    "count by (repo) (factory_pr_merged_timestamp_seconds{${job}${selector}} offset ${toString seconds}s > time() - ${toString (2 * seconds)})";
  costOf =
    selector: merged:
    "sum by (repo) (factory_pr_cost_usd{${job}${selector}} and on (repo, pr) (${merged}))";
}
