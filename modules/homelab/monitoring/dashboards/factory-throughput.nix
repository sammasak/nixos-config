{ lib }:
let
  page = import ./page.nix { inherit lib; };
  inherit (page)
    ink
    status
    prom
    job
    grid
    step
    ranged
    prop
    ;
  rules = import ../rules/factory.nix { inherit lib; };
  lint = import ./factory-throughput-lint.nix {
    inherit lib;
    inherit (rules) alertNames;
  };

  planPage =
    lib.toInt (
      lib.head (
        builtins.match ".*\nTHRESHOLD = ([0-9]+)\\.0\n.*" (
          builtins.readFile ../../../../scripts/usage-reset-pages.py
        )
      )
    )
    / 100.0;
  githubFloor = 1000;
  healthy = 0.7;
  percent = r: toString (builtins.floor (r * 100 + 0.5));
  week = toString (7 * 86400);

  items = ''job="node-exporter",repo=~"${rules.repos}"'';
  delivered = "sum(factory_prs_delivered_24h{${job}})";
  average = "sum(avg_over_time(factory_prs_delivered_24h{${job}}[7d]))";
  shown = [
    "ready"
    "running"
    "review"
    "fix"
    "mergeable"
    "merged_not_live"
    "hold"
  ];
  alertVector = lib.concatMapStringsSep " or " (
    s: ''label_replace(vector(${toString rules.stateAlertSeconds.${s}}), "state", "${s}", "", "")''
  ) (lib.filter (s: rules.stateAlertSeconds ? ${s}) shown);

  merged = "max by (repo, pr) (factory_pr_merged_timestamp_seconds{${job}})";
  opened = "max by (repo, pr) (factory_pr_opened_timestamp_seconds{${job}})";
  recent = expr: "(${expr} > time() - ${week})";
  toMerge = q: "quantile(${q}, ${recent merged} - on (repo, pr) ${opened})";
  firstLive = "min by (repo, pr) (factory_pr_verified_live_timestamp_seconds{${job}})";
  toLive = q: "quantile(${q}, ${firstLive} - on (repo, pr) ${recent merged})";

  dashed = colour: [
    (prop "color" (page.fixed colour))
    (prop "custom.lineStyle" {
      fill = "dash";
      dash = [
        10
        10
      ];
    })
    (prop "custom.stacking" {
      mode = "none";
      group = "A";
    })
    (prop "custom.fillOpacity" 0)
    (prop "custom.lineWidth" 2)
  ];
  byRegexp = pattern: properties: {
    matcher = {
      id = "byRegexp";
      options = pattern;
    };
    inherit properties;
  };
  lineStyles = [
    (byRegexp "^Alert: .*" (dashed status.over))
    (byRegexp "^Limit: .*" (dashed ink.secondary))
  ];

  chart =
    {
      title,
      description,
      gridPos,
      unit,
      targets,
      steps ? [ ],
      stacked ? false,
      log ? false,
      interval ? null,
      overrides ? [ ],
    }:
    {
      type = "timeseries";
      inherit title description gridPos;
      datasource = prom;
      ${if interval == null then null else "interval"} = interval;
      targets = lib.imap0 (
        i: t: ranged (lib.elemAt (lib.stringToCharacters "ABCDEFGHIJ") i) (lib.head t) (lib.last t)
      ) targets;
      fieldConfig = {
        defaults = {
          inherit unit;
          noValue = "no data";
          color.mode = "palette-classic";
          thresholds = {
            mode = "absolute";
            steps = [ (step "transparent" null) ] ++ steps;
          };
          custom = {
            drawStyle = "line";
            lineInterpolation = "stepAfter";
            lineWidth = 1;
            fillOpacity = if stacked then 40 else 0;
            showPoints = "never";
            spanNulls = false;
            stacking = {
              mode = if stacked then "normal" else "none";
              group = "A";
            };
            thresholdsStyle.mode = if steps == [ ] then "off" else "line";
          }
          // lib.optionalAttrs (!log) { axisSoftMin = 0; }
          // lib.optionalAttrs log {
            scaleDistribution = {
              type = "log";
              log = 10;
            };
          };
        };
        overrides = lineStyles ++ overrides;
      };
      options = {
        legend = {
          showLegend = true;
          displayMode = "list";
          placement = "bottom";
        };
        tooltip = {
          mode = "multi";
          sort = "desc";
        };
      };
    };
  section = title: y: {
    type = "row";
    inherit title;
    collapsed = false;
    gridPos = grid 0 y 24 1;
    panels = [ ];
  };

  dashboard = {
    uid = "factory-throughput";
    title = "Dark factory: throughput";
    description = "Whether the factory's throughput is dropping: delivered changes, worker slots, work items by state, waiting, lead time, tokens and quotas over time, each drawn against the limits its alerts use.";
    tags = [
      "platform"
      "agents"
      "factory"
    ];
    schemaVersion = 39;
    editable = false;
    graphTooltip = 1;
    refresh = "5m";
    time = {
      from = "now-7d";
      to = "now";
    };
    timezone = "browser";
    links = [
      {
        type = "link";
        title = "Limits now";
        url = "/d/factory-limits";
        icon = "dashboard";
        keepTime = false;
      }
      {
        type = "link";
        title = "State machine map";
        url = "/d/factory-map";
        icon = "dashboard";
        keepTime = true;
      }
    ];
    templating.list = [ ];
    annotations.list = [
      {
        name = "Factory alerts firing";
        datasource = prom;
        enable = true;
        iconColor = status.over;
        expr = ''max by (alertname) (ALERTS{alertname=~"Factory.*",alertstate="firing"})'';
        step = "5m";
        titleFormat = "{{alertname}}";
        textFormat = "firing";
      }
    ];
    panels = page.numbered [
      (page.tile {
        title = "Throughput now against its own 7-day average";
        description = "PRs delivered (read live) in the last 24 h as a share of the same count's average over 7 days. No data while there is no 7-day average. Green from ${percent healthy} % (no alert at that line); FactoryThroughputLow fires under ${percent rules.throughputLow} % for 6 h.";
        gridPos = grid 0 0 24 4;
        expr = "${delivered} / (${average} > 0)";
        unit = "percentunit";
        steps = [
          (step status.over null)
          (step status.ok healthy)
        ];
      })
      (section "Delivered" 4)
      (chart {
        title = "Changes merged and delivered in 24 h";
        description = "PRs merged in the 24 h before each point, per repository, and deploy-repository PRs whose delivery finished (read live) in that time. The grey line is ${percent healthy} % of delivered's 7-day average (no alert); the red line is where FactoryThroughputLow fires after 6 h below it.";
        gridPos = grid 0 5 24 8;
        interval = "1h";
        unit = "suffix: PRs";
        targets = [
          [
            "sum by (repo) (factory_prs_merged_24h{${job}})"
            "Merged, {{repo}}"
          ]
          [
            delivered
            "Delivered"
          ]
          [
            "${toString healthy} * ${average}"
            "Limit: ${percent healthy} % of the 7-day average"
          ]
          [
            "${toString rules.throughputLow} * ${average}"
            "Alert: FactoryThroughputLow under ${percent rules.throughputLow} %"
          ]
        ];
      })
      (section "Workers" 13)
      (chart {
        title = "Worker slots busy and free";
        description = "Worker slots per slot host by what they do. The grey lines are each host's slots in all, the most that can be busy (no alert). The red line is the busy count, against Busy, all hosts, below which a slot that takes implement jobs is free; it is drawn only while an issue is ready, and FactoryReadyUnclaimed fires after 15 min below it.";
        gridPos = grid 0 14 24 8;
        unit = "suffix: slots";
        targets = [
          [
            ''sum by (host) (factory_slots{${job},state="busy"})''
            "Busy, {{host}}"
          ]
          [
            ''sum(factory_slots{${job},state="busy"})''
            "Busy, all hosts"
          ]
          [
            ''sum by (host) (factory_slots{${job},state="free"})''
            "Free, {{host}}"
          ]
          [
            "sum by (host) (factory_slots{${job}})"
            "Limit: slots on {{host}}"
          ]
          [
            ''(sum(factory_slots{${job},state="busy"}) + sum(factory_free_slots{${job},kind="implement"})) and on () (sum(factory_state_items{${items},state="ready"}) > 0)''
            "Alert: FactoryReadyUnclaimed, busy below this"
          ]
        ];
      })
      (section "GitHub issues and pull requests" 22)
      (chart {
        title = "Work items by state";
        description = "Issues and their pull requests in herman, nixos-config and skills by work item state, stacked. No state has a limit on how many items it holds; FactoryStateOverLimit limits how long they wait, drawn on the waiting panel below. The grey line at 1 is the fewest ready items that keep the factory fed (no alert on ready alone; FactoryQueueEmpty fires when no item is ready, running, in review, in fix or mergeable).";
        gridPos = grid 0 23 12 9;
        unit = "suffix: items";
        stacked = true;
        steps = [ (step ink.secondary 1) ];
        targets = [
          [
            ''sum by (state) (factory_state_items{${items},state=~"${lib.concatStringsSep "|" shown}"})''
            "{{state}}"
          ]
        ];
      })
      (chart {
        title = "Oldest item in each state";
        description = "How long the oldest item in each work item state has waited, on a log scale. Each red line is where FactoryStateOverLimit fires for that state: twice its limit in pkgs/factory-machine/table.json, for 15 min.";
        gridPos = grid 12 23 12 9;
        unit = "s";
        log = true;
        targets = [
          [
            ''max by (state) (factory_state_oldest_seconds{${items},state=~"${lib.concatStringsSep "|" shown}"})''
            "{{state}}"
          ]
          [
            alertVector
            "Alert: FactoryStateOverLimit, {{state}}"
          ]
        ];
      })
      (section "Lead time" 32)
      (chart {
        title = "Lead time of changes merged in the last 7 days";
        description = "At each point, of the changes merged in the 7 days before it: the time from the pull request being opened to the merge (no alert), and from the merge to the first live reading, as the median and the 9 in 10. The red line is where FactoryStateOverLimit fires on the oldest merged change not yet live (merged_not_live), which bounds merged to live.";
        gridPos = grid 0 33 24 8;
        unit = "s";
        targets = [
          [
            (toMerge "0.5")
            "Opened to merged, median"
          ]
          [
            (toMerge "0.9")
            "Opened to merged, 9 in 10"
          ]
          [
            (toLive "0.5")
            "Merged to live, median"
          ]
          [
            (toLive "0.9")
            "Merged to live, 9 in 10"
          ]
          [
            "vector(${toString rules.stateAlertSeconds.merged_not_live})"
            "Alert: FactoryStateOverLimit, merged to live"
          ]
        ];
      })
      (section "Tokens and cost" 41)
      (chart {
        title = "Tokens and cost in 24 h by role";
        description = "Tokens and estimated US dollars of every harness session in the 24 h before each point, by role (coordinator, pane or slot), and the tokens spent per delivered change; no alert, as no token or cost limit exists.";
        gridPos = grid 0 42 24 8;
        unit = "short";
        targets = [
          [
            "sum by (role) (factory_role_tokens_24h{${job}})"
            "Tokens, {{role}}"
          ]
          [
            "sum(factory_role_tokens_24h{${job}}) / (${delivered} > 0)"
            "Tokens per delivered PR"
          ]
          [
            "sum by (role) (factory_role_cost_usd_24h{${job}})"
            "Cost, {{role}}"
          ]
        ];
        overrides = [
          (byRegexp "^Cost, .*" [
            (prop "unit" "currencyUSD")
            (prop "custom.axisPlacement" "right")
          ])
        ];
      })
      (section "Quotas" 50)
      (chart {
        title = "Claude plan used, per window";
        description = "Share of the Claude plan's five-hour and weekly windows used, as lenovo's status line last read it. The red line at ${percent planPage} % is where usage-reset-pages pages the owner for the weekly window; no alert rule is behind it.";
        gridPos = grid 0 51 12 8;
        unit = "percentunit";
        steps = [ (step status.over planPage) ];
        targets = [
          [
            "max by (window) (claude_plan_used_ratio{${job}})"
            "{{window}}"
          ]
        ];
      })
      (chart {
        title = "GitHub API requests left";
        description = "Requests left in the current hour of the owner's GitHub API rate limits (core is REST, graphql is GraphQL). The grey line at ${toString githubFloor} is a floor to watch; no alert.";
        gridPos = grid 12 51 12 8;
        unit = "suffix: requests";
        steps = [ (step ink.secondary githubFloor) ];
        targets = [
          [
            "max by (resource) (factory_github_rate_remaining{${job}})"
            "{{resource}}"
          ]
        ];
      })
    ];
  };
  problems = lint dashboard;
in
assert lib.assertMsg (problems == [ ]) (lib.concatStringsSep "\n" problems);
dashboard
