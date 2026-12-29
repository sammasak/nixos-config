{ lib }:
{
  uid ? "project",
  title ? "Project",
  repo ? null,
  panels ? [ ],
}:
let
  page = import ./page.nix { inherit lib; };
  inherit (page) look;
  inherit (page)
    ink
    status
    prom
    job
    grid
    step
    instant
    table
    ranged
    byName
    prop
    link
    fixed
    tile
    ;
  names = look.workItemNames;
  factoryMap = "/d/factory-map?var-repo=\${repo}";
  workItems = "/d/factory-work-item?var-repo=\${repo}";
  own = lib.foldl' lib.max 0 (map (p: p.gridPos.y + p.gridPos.h) panels);
  down =
    by: p:
    p
    // {
      gridPos = p.gridPos // {
        y = p.gridPos.y + by;
      };
    };
  template = map (p: if p.gridPos.y >= 4 then down own p else p);
  week = 7 * 86400;
  day = 86400;
  sel = '',repo="$repo"'';
  series = name: "${name}{${job}${sel}}";
  window = from: to: "> time() - ${toString from} <= time() - ${toString to}";
  merged = from: to: "${series "factory_pr_merged_timestamp_seconds"} ${window from to}";
  passed =
    from: to:
    "avg((${series "factory_review_first_grade"} >= bool 9) and on (repo, pr) (${merged from to}))";
  leadHours =
    from: to:
    "quantile(0.5, (${series "factory_pr_merged_timestamp_seconds"} - ${series "factory_pr_opened_timestamp_seconds"}) and (${merged from to})) / 3600";
  chosen = merged week 0;
  ofChosen = expr: "${expr} and on (repo, pr) (${chosen})";
  costAt = q: "quantile(${q}, ${ofChosen (series "factory_pr_cost_usd")})";
  costSum = from: to: "sum(${series "factory_pr_cost_usd"} and on (repo, pr) (${merged from to}))";
  mergedAt =
    from: to:
    "count(last_over_time(${series "factory_pr_merged_timestamp_seconds"}[1h] @ end()) ${window from to}) or vector(0)";
  measure = name: expr: ''label_replace(${expr}, "measure", "${name}", "", "")'';
  measures =
    from: to:
    lib.concatStringsSep " or " [
      (measure "Merged changes" "count(${merged from to}) or vector(0)")
      (measure "First review passed, %" "100 * ${passed from to}")
      (measure "Median hours from opened to merged" (leadHours from to))
      (measure "Cost of merged changes, USD" (costSum from to))
    ];
  noneKnown = text: p: lib.recursiveUpdate p { fieldConfig.defaults.noValue = text; };
  byRole = title: description: gridPos: unit: noValue: expr: {
    type = "bargauge";
    inherit title description gridPos;
    datasource = prom;
    targets = [ (instant "A" expr "{{role}}") ];
    fieldConfig = {
      defaults = {
        inherit unit noValue;
        decimals = if unit == "currencyUSD" then 2 else 0;
        min = 0;
        color = fixed ink.accent;
      };
      overrides = [ ];
    };
    options = {
      displayMode = "basic";
      orientation = "horizontal";
      showUnfilled = true;
      valueMode = "text";
      namePlacement = "left";
      minVizHeight = 16;
      maxVizHeight = 28;
      reduceOptions = {
        calcs = [ "lastNotNull" ];
        fields = "";
        values = false;
      };
    };
  };
  pull = link "Open the pull request on GitHub" "${page.github}/\${repo}/pull/\${__data.fields.pr}";
  bars = title: description: gridPos: unit: metric: {
    type = "bargauge";
    inherit title description gridPos;
    datasource = prom;
    targets = lib.imap0 (
      i: state:
      instant (lib.elemAt (lib.stringToCharacters "ABCDEFG") i)
        ''max(${metric}{${job}${sel},state="${state}"})''
        names.${state}
    ) page.steps;
    fieldConfig = {
      defaults = {
        inherit unit;
        decimals = 0;
        min = 0;
        noValue = "no data";
        color = fixed ink.accent;
        links = [ (link "This project on the work item page" workItems) ];
      };
      overrides = [ ];
    };
    options = {
      displayMode = "basic";
      orientation = "horizontal";
      showUnfilled = true;
      valueMode = "text";
      namePlacement = "left";
      minVizHeight = 16;
      maxVizHeight = 28;
      reduceOptions = {
        calcs = [ "lastNotNull" ];
        fields = "";
        values = false;
      };
    };
  };
  list = title: description: gridPos: empty: expr: unit: rename: {
    type = "table";
    inherit title description gridPos;
    datasource = prom;
    targets = [ (table "A" expr) ];
    transformations = [
      {
        id = "organize";
        options = {
          excludeByName = {
            Time = true;
            repo = true;
            job = true;
            instance = true;
            node = true;
            __name__ = true;
          };
          renameByName = rename;
          indexByName = {
            pr = 0;
            task = 1;
            host = 2;
            review = 3;
            grade = 4;
            mergeable = 5;
            evidence = 6;
            Value = 7;
          };
        };
      }
    ];
    fieldConfig = {
      defaults = {
        noValue = empty;
      };
      overrides = [
        (byName rename.Value [
          (prop "unit" unit)
          (prop "decimals" (if unit == "currencyUSD" then 2 else 0))
          (prop "custom.align" "right")
        ])
        (byName "Pull request" [ (prop "links" [ pull ]) ])
      ];
    };
    options = {
      showHeader = true;
      cellHeight = "sm";
      sortBy = [
        {
          displayName = rename.Value;
          desc = true;
        }
      ];
    };
  };
in
{
  inherit uid title;
  description = "One project (a GitHub repository) from one template: its work now, what it delivered, how its reviews go, what waits to go live, what it cost, and this week against the week before.";
  tags = [ "start" ];
  editable = false;
  graphTooltip = 1;
  schemaVersion = 39;
  refresh = "1m";
  time = {
    from = "now-7d";
    to = "now";
  };
  annotations.list = [ ];
  links = [
    {
      type = "link";
      title = "Start here";
      url = "/d/home";
    }
    {
      type = "link";
      title = "Factory map";
      url = factoryMap;
    }
    {
      type = "link";
      title = "This repository on GitHub";
      url = "${page.github}/\${repo}";
      targetBlank = true;
    }
  ];
  templating.list = [
    (
      if repo == null then
        look.repoVariable
        // {
          description = "The repository this page shows.";
          multi = false;
          includeAll = false;
          allValue = null;
          current = { };
        }
      else
        {
          name = "repo";
          label = "Project";
          type = "constant";
          query = repo;
          hide = 2;
        }
    )
  ];
  panels = page.numbered (
    template [
      (tile {
        title = "Changes in progress";
        description = "This project's work items between Ready for a worker and Approved to merge. What is merged and waits to be live is in the bars and the list below.";
        gridPos = grid 0 0 4 4;
        expr = ''sum(factory_state_items{${job}${sel},state=~"${page.active}"}) or vector(0)'';
        links = [ (link "This project on the work item page" workItems) ];
      })
      (tile {
        title = "Longest wait now";
        description = "How long the item that has waited longest in its current step has been there. The bars below say which step.";
        gridPos = grid 4 0 4 4;
        expr = ''max(factory_state_oldest_seconds{${job}${sel},state=~"${page.active}"})'';
        unit = "s";
      })
      (tile {
        title = "Merged, last 24 h";
        description = "Pull requests of this project merged in the last 24 hours.";
        gridPos = grid 8 0 4 4;
        expr = "count(${merged day 0}) or vector(0)";
        links = [
          (link "Merged pull requests on GitHub" "${page.github}/\${repo}/pulls?q=is%3Apr+is%3Amerged")
        ];
      })
      (tile {
        title = "Past a time limit, 24 h";
        description = "Times an item of this project stayed in a step longer than that step's limit, in the last 24 hours. 0 is healthy.";
        gridPos = grid 12 0 4 4;
        expr = "round(sum(increase(${series "factory_state_breaches_total"}[24h]))) or vector(0)";
        steps = [
          (step status.ok null)
          (step status.near 1)
        ];
      })
      (tile {
        title = "First review passed, 7 d";
        description = "Share of the pull requests merged in the last 7 days whose first review gave at least 9 of 10. Higher means less rework.";
        gridPos = grid 16 0 4 4;
        expr = passed week 0;
        unit = "percentunit";
      })
      (tile {
        title = "Cost of merges, last 7 d";
        description = "Estimated model cost, in US dollars, of the sessions that built the pull requests merged in the last 7 days. A change whose sessions are not all known is left out.";
        gridPos = grid 20 0 4 4;
        expr = costSum week 0;
        unit = "currencyUSD";
        decimals = 2;
      })
      (bars "Where its work is now: items at each step"
        "The steps in the order a change moves through them, and how many of this project's items are at each now. On hold is work parked on purpose."
        (grid 0 4 12 8)
        "none"
        "factory_state_items"
      )
      (bars "How long the oldest item has waited at each step"
        "For each step, the time the longest-waiting item of this project has been there. A long bar is where this project is stuck."
        (grid 12 4 12 8)
        "s"
        "factory_state_oldest_seconds"
      )
      {
        type = "timeseries";
        title = "Merged in the trailing 24 hours: this week against the week before";
        description = "Each point is the number of pull requests merged in the 24 hours before it. The blue line is this week; the grey line is the same moment one week earlier. Blue above grey means more was merged than a week ago. Merges older than 14 days are not kept, so the grey line is short of merges at its left edge.";
        datasource = prom;
        gridPos = grid 0 12 14 8;
        targets = [
          (ranged "A" (mergedAt day 0) "this week")
          (ranged "B" (mergedAt (week + day) week) "the week before")
        ];
        fieldConfig = {
          defaults = {
            unit = "none";
            decimals = 0;
            min = 0;
            noValue = "no data";
            color = fixed ink.accent;
            custom = {
              drawStyle = "line";
              lineInterpolation = "stepAfter";
              lineWidth = 2;
              fillOpacity = 0;
              showPoints = "never";
              spanNulls = false;
            };
          };
          overrides = [
            (byName "the week before" [
              (prop "color" (fixed ink.dim))
              (prop "custom.lineWidth" 1)
            ])
          ];
        };
        options = {
          legend = {
            displayMode = "list";
            placement = "bottom";
            showLegend = true;
          };
          tooltip = {
            mode = "multi";
            sort = "none";
          };
        };
      }
      {
        type = "table";
        title = "This week against the week before";
        description = "The same four measures over the last 7 days and over the 7 days before them. More merged, a higher first-review share, fewer hours and a lower cost per merged change are better.";
        datasource = prom;
        gridPos = grid 14 12 10 8;
        targets = [
          (table "A" (measures week 0))
          (table "B" (measures (2 * week) week))
        ];
        transformations = [
          {
            id = "joinByField";
            options = {
              byField = "measure";
              mode = "outer";
            };
          }
          {
            id = "organize";
            options = {
              excludeByName = {
                Time = true;
                "Time 1" = true;
                "Time 2" = true;
              };
              renameByName = {
                measure = "Measure";
                "Value #A" = "Last 7 d";
                "Value #B" = "7 d before";
              };
            };
          }
        ];
        fieldConfig = {
          defaults = {
            noValue = "no data";
            decimals = 1;
          };
          overrides = [
            (byName "Last 7 d" [
              (prop "custom.align" "right")
              (prop "custom.width" 100)
            ])
            (byName "7 d before" [
              (prop "custom.align" "right")
              (prop "custom.width" 100)
            ])
          ];
        };
        options = {
          showHeader = true;
          cellHeight = "md";
        };
      }
      (list "Merged, waiting to be live"
        "Pull requests that are merged but whose live check has not passed yet on the host named, and how long since the merge. Empty means everything merged is live. The number opens the pull request."
        (grid 0 20 12 8)
        "nothing is waiting"
        "time() - ${series "factory_pr_awaiting_live_timestamp_seconds"}"
        "s"
        {
          pr = "Pull request";
          task = "Issue";
          host = "Host";
          Value = "Since merge";
        }
      )
      (list "Most expensive merged changes, last 7 d"
        "The ten pull requests merged in the last 7 days whose sessions cost the most, in US dollars. The number opens the pull request."
        (grid 12 20 12 8)
        "no cost is known"
        "topk(10, ${series "factory_pr_cost_usd"} and on (repo, pr) (${merged week 0}))"
        "currencyUSD"
        {
          pr = "Pull request";
          Value = "Cost";
        }
      )
      {
        type = "row";
        title = "Tokens and cost per task";
        collapsed = false;
        gridPos = grid 0 28 24 1;
        panels = [ ];
      }
      (
        let
          p = tile {
            title = "Cost per merged change";
            description = "The median and the 90th percentile of the estimated model cost, in US dollars, of the pull requests merged in the last 7 days. A change whose sessions are not all known is left out; its share is the Cost not known tile.";
            gridPos = grid 0 29 6 8;
            expr = costAt "0.5";
            unit = "currencyUSD";
            decimals = 2;
          };
        in
        noneKnown "no cost is known" p
        // {
          targets = [
            (instant "A" (costAt "0.5") "median")
            (instant "B" (costAt "0.9") "p90")
          ];
          options = p.options // {
            textMode = "value_and_name";
          };
        }
      )
      (byRole "Output tokens by role"
        "Output tokens of the implement, review, fix and triage sessions of the pull requests merged in the last 7 days, summed by role. Output tokens only: cache reads dwarf every other type and would hide the split."
        (grid 6 29 6 8)
        "short"
        "no tokens are known"
        "sum by (role) (${ofChosen ''factory_task_tokens{${job}${sel},type="output"}''})"
      )
      (noneKnown "no cost is known" (tile {
        title = "Cost of changes never merged";
        description = "Estimated model cost, in US dollars, of the sessions of pull requests closed without merging in the last 14 days the exporter keeps: work paid for that did not ship.";
        gridPos = grid 12 29 4 8;
        expr = ''sum(factory_task_cost_usd{${job}${sel},outcome="closed"})'';
        unit = "currencyUSD";
        decimals = 2;
      }))
      (noneKnown "no merged change is known" (tile {
        title = "Cost not known, %";
        description = "Share of the pull requests merged in the last 7 days whose sessions' tokens or cost are not all known, so the cost tiles leave them out. 0 is healthy.";
        gridPos = grid 16 29 3 8;
        expr = "100 * avg(${ofChosen (series "factory_pr_tokens_unknown")})";
        unit = "percent";
        steps = [
          (step status.ok null)
          (step status.near 1)
        ];
      }))
      (byRole "Cost by role, last 24 h"
        "Estimated model cost, in US dollars, of every harness session of the last 24 hours, by who ran it: the coordinator, a hand-driven pane or a factory slot. Hand work has its price next to factory work. Fleet-wide, not this project alone."
        (grid 19 29 5 8)
        "currencyUSD"
        "no cost is known"
        "sum by (role) (factory_role_cost_usd_24h{${job}})"
      )
      (list "Open pull requests and where their review stands"
        "Every open pull request of this project: its review at the current head (passed, findings, stale, unreviewed), the latest grade, whether GitHub can merge it, and hours since it was opened."
        (grid 0 37 14 8)
        "no pull request is open"
        "shipping_pr_open_age_hours{${job}${sel}}"
        "h"
        {
          pr = "Pull request";
          review = "Review";
          grade = "Grade";
          mergeable = "Mergeable";
          evidence = "Evidence";
          Value = "Open for";
        }
      )
      {
        type = "table";
        title = "What is wrong now: alerts firing for this project";
        description = "Alert rules firing for this project, and for which step of the work. Empty means none. The factory map names who acts next for each step.";
        datasource = prom;
        gridPos = grid 14 37 10 8;
        targets = [
          (table "A" ''count by (alertname, state, severity) (ALERTS{alertstate="firing"${sel}})'')
        ];
        transformations = [
          {
            id = "organize";
            options = {
              excludeByName.Time = true;
              renameByName = {
                alertname = "Alert";
                state = "Step";
                severity = "Severity";
                Value = "How many";
              };
            };
          }
        ];
        fieldConfig = {
          defaults = {
            noValue = "nothing is firing";
            links = [ (link "This project on the factory map" factoryMap) ];
          };
          overrides = [ ];
        };
        options = {
          showHeader = true;
          cellHeight = "sm";
        };
      }
    ]
    ++ map (down 4) panels
  );
}
