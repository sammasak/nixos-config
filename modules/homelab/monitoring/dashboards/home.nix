{ lib }:
let
  page = import ./page.nix { inherit lib; };
  inherit (page)
    status
    prom
    loki
    job
    grid
    step
    instant
    table
    ranged
    byName
    prop
    link
    tile
    ;
  names = page.look.workItemNames;
  week = 7 * 86400;
  day = 86400;
  items = state: ''sum(factory_state_items{${job},state="${state}"})'';
  inWork = ''sum by (repo) (factory_state_items{${job},state=~"${page.active}"})'';
  cost =
    range:
    ''sum(sum_over_time({observer="harness",event_name="api_request"} | json | unwrap attributes_cost_usd | __error__="" [${range}]))'';
  pages = [
    (link "Factory map" "/d/factory-map")
    (link "Factory throughput" "/d/factory-throughput")
    (link "Factory workers" "/d/factory-workers")
    (link "Project" "/d/project")
    (link "Fleet" "/d/fleet")
    (link "Hosts" "/d/hosts")
    (link "Edge and public names" "/d/edge")
    (link "LLM gateway" "/d/llm-gateway")
    (link "Agent harnesses" "/d/agent-harness")
    (link "Monitoring stack" "/d/monitoring-stack")
  ];
  flowStep =
    i: state: instant (lib.elemAt (lib.stringToCharacters "BCDEFGH") i) (items state) names.${state};
in
{
  uid = "home";
  title = "Start here";
  description = "What this system is, whether it is working now, and the page behind every number.";
  tags = [ "start" ];
  editable = false;
  graphTooltip = 0;
  schemaVersion = 39;
  refresh = "1m";
  time = {
    from = "now-24h";
    to = "now";
  };
  templating.list = [ ];
  annotations.list = [ ];
  links = map (l: l // { type = "link"; }) pages;
  panels = page.numbered [
    (page.text "What you are looking at" (grid 0 0 24 5) ''
      **A home lab that builds itself.** A few small computers (the *fleet*) run a *dark factory*: AI coding agents take a GitHub issue, build the change in an isolated *worker slot*, a second agent reviews it, it is merged, deployed to the computers and then checked live. A change counts as delivered only when that live check has passed.

      **Read this page top to bottom:** is anything wrong now, where work is in the pipeline, how each project is doing, and what it cost. Every number opens the page behind it. Projects are GitHub repositories; the hosts, the network edge and the language-model gateway each have their own page in the links above.
    '')
    (tile {
      title = "Computers down";
      description = "Fleet hosts that do not answer and are not asleep on their power schedule. 0 is healthy. Opens the fleet page.";
      gridPos = grid 0 5 4 4;
      expr = "count(max by (node) (up{${job}} == 0) unless on (node) homelab:node:planned_off) or vector(0)";
      steps = [
        (step status.ok null)
        (step status.over 1)
      ];
      links = [ (link "Fleet" "/d/fleet") ];
    })
    (tile {
      title = "Alerts firing";
      description = "Alert rules that are firing now, any severity. The table at the bottom of this page lists them.";
      gridPos = grid 4 5 4 4;
      expr = ''count(ALERTS{alertstate="firing",severity!="none"}) or vector(0)'';
      steps = [
        (step status.ok null)
        (step status.near 1)
      ];
      links = [ (link "Fleet" "/d/fleet") ];
    })
    (tile {
      title = "Changes in progress";
      description = "Work items between Ready for a worker and Approved to merge, over all projects: the same count as Items in work on the factory map. What is merged and waits to be live is counted in the path below. Opens the factory map.";
      gridPos = grid 8 5 4 4;
      expr = ''sum(factory_state_items{${job},state=~"${page.active}"})'';
      links = [ (link "Factory map" "/d/factory-map") ];
    })
    (tile {
      title = "Delivered live, last 24 h";
      description = "Merged changes whose live check passed on a host in the last 24 hours. This is the factory's output.";
      gridPos = grid 12 5 4 4;
      expr = "factory:verified_deliveries:count24h";
      links = [ (link "Factory map" "/d/factory-map") ];
    })
    (tile {
      title = "Spent on models, last 24 h";
      description = "Estimated cost of every model request the coding agents made in the last 24 hours, in US dollars, from the agents' own request logs.";
      gridPos = grid 16 5 4 4;
      expr = cost "24h";
      unit = "currencyUSD";
      decimals = 2;
      datasource = loki;
      links = [ (link "Agent harnesses" "/d/agent-harness") ];
    })
    (tile {
      title = "Factory numbers written";
      description = "How long ago the factory's numbers on this page were last written. They are rewritten every few minutes; amber after 10 minutes, red after 20 means the page is stale.";
      gridPos = grid 20 5 4 4;
      expr = "time() - factory_outcomes_last_run_timestamp_seconds{${job}}";
      unit = "s";
      steps = page.alarm 600 1200;
      links = [ (link "Monitoring stack" "/d/monitoring-stack") ];
    })
    {
      type = "stat";
      title = "The path of one change, and how many are at each step now";
      description = "Left to right is the order a change moves in: an issue is new, made ready, built by a worker, reviewed, fixed if the review asks, approved, merged, and last checked live. Each number is the items at that step now, over all projects. Opens the factory map, which shows the limits and the detours.";
      datasource = prom;
      gridPos = grid 0 9 24 4;
      targets = [
        (instant "A" ''sum(factory_issues{${job},state="unlabelled"})'' "New")
      ]
      ++ lib.imap0 flowStep [
        "ready"
        "running"
        "review"
        "fix"
        "mergeable"
        "merged_not_live"
      ]
      ++ [ (instant "I" "factory:verified_deliveries:count24h" "Live in 24 h") ];
      fieldConfig = {
        defaults = {
          unit = "none";
          decimals = 0;
          noValue = "no data";
          links = [ (link "Factory map" "/d/factory-map") ];
        };
        overrides = [ ];
      };
      options = {
        colorMode = "none";
        graphMode = "none";
        justifyMode = "center";
        orientation = "vertical";
        textMode = "value_and_name";
        reduceOptions = {
          calcs = [ "lastNotNull" ];
          fields = "";
          values = false;
        };
      };
    }
    {
      type = "table";
      title = "Projects: where each one stands";
      description = "One row per GitHub repository the factory works on. In progress: items between ready and approved to merge. Merged, not live: merged changes whose live check has not passed. Oldest wait: the longest any item in progress has sat in its current step. Merged: pull requests merged in the last 7 days and in the 7 days before, so the two columns side by side say better or worse. Cost: estimated model cost of the changes merged in the last 7 days. A project name opens its page.";
      datasource = prom;
      gridPos = grid 0 13 24 8;
      targets = [
        (table "A" inWork)
        (table "B" ''sum by (repo) (factory_state_items{${job},state="review"})'')
        (table "C" ''sum by (repo) (factory_state_items{${job},state="merged_not_live"})'')
        (table "D" ''max by (repo) (factory_state_oldest_seconds{${job},state=~"${page.active}"})'')
        (table "E" (page.mergedSince "" day))
        (table "F" (page.mergedSince "" week))
        (table "G" (page.mergedBefore "" week))
        (table "H" (
          page.costOf "" "factory_pr_merged_timestamp_seconds{${job}} > time() - ${toString week}"
        ))
      ];
      transformations = [
        {
          id = "joinByField";
          options = {
            byField = "repo";
            mode = "outer";
          };
        }
        {
          id = "organize";
          options = {
            excludeByName = {
              "Time 1" = true;
              "Time 2" = true;
              "Time 3" = true;
              "Time 4" = true;
              "Time 5" = true;
              "Time 6" = true;
              "Time 7" = true;
              "Time 8" = true;
            };
            renameByName = {
              repo = "Project";
              "Value #A" = "In progress";
              "Value #B" = "Waiting for review";
              "Value #C" = "Merged, not live";
              "Value #D" = "Oldest wait";
              "Value #E" = "Merged, 24 h";
              "Value #F" = "Merged, last 7 d";
              "Value #G" = "Merged, 7 d before";
              "Value #H" = "Cost, last 7 d";
            };
          };
        }
      ];
      fieldConfig = {
        defaults = {
          noValue = "0";
          decimals = 0;
          custom.align = "right";
        };
        overrides = [
          (byName "Project" [
            (prop "custom.align" "left")
            (prop "links" [ (link "Open this project" "/d/project?var-repo=\${__value.raw}") ])
          ])
          (byName "Oldest wait" [ (prop "unit" "s") ])
          (byName "Cost, last 7 d" [
            (prop "unit" "currencyUSD")
            (prop "decimals" 2)
            (prop "noValue" "not known")
          ])
        ];
      };
      options = {
        showHeader = true;
        cellHeight = "sm";
        sortBy = [
          {
            displayName = "In progress";
            desc = true;
          }
        ];
      };
    }
    {
      type = "state-timeline";
      title = "The computers, last 24 h: up, asleep on schedule, or down";
      description = "One row per fleet host. Two of them are switched off at night on purpose and show as asleep; down means it should answer and does not. Opens the fleet page.";
      datasource = prom;
      gridPos = grid 0 21 12 8;
      targets = [
        (ranged "A"
          "((max by (node) (up{${job}} == 0) and on (node) homelab:node:planned_off) * 0 + 2) or max by (node) (up{${job}})"
          "{{node}}"
        )
      ];
      fieldConfig = {
        defaults = {
          noValue = "no data";
          custom = {
            fillOpacity = 80;
            lineWidth = 0;
          };
          links = [ (link "Fleet" "/d/fleet") ];
          mappings = [
            {
              type = "value";
              options = {
                "0" = {
                  text = "down";
                  color = status.over;
                  index = 0;
                };
                "1" = {
                  text = "up";
                  color = status.ok;
                  index = 1;
                };
                "2" = {
                  text = "asleep on schedule";
                  color = status.empty;
                  index = 2;
                };
              };
            }
          ];
        };
        overrides = [ ];
      };
      options = {
        mergeValues = true;
        showValue = "auto";
        rowHeight = 0.8;
        legend = {
          displayMode = "list";
          placement = "bottom";
          showLegend = true;
        };
        tooltip.mode = "single";
      };
    }
    {
      type = "table";
      title = "What is wrong now: alerts firing";
      description = "Each alert rule that is firing, how many things it fires for and how serious it is. Empty means nothing is firing. Critical pages the owner; warning is for the coordinator to pick up.";
      datasource = prom;
      gridPos = grid 12 21 12 8;
      targets = [
        (table "A" ''count by (alertname, severity) (ALERTS{alertstate="firing",severity!="none"})'')
      ];
      transformations = [
        {
          id = "organize";
          options = {
            excludeByName.Time = true;
            indexByName = {
              alertname = 0;
              severity = 1;
              Value = 2;
            };
            renameByName = {
              alertname = "Alert";
              severity = "Severity";
              Value = "How many";
            };
          };
        }
      ];
      fieldConfig = {
        defaults = {
          noValue = "nothing is firing";
        };
        overrides = [
          (byName "How many" [
            (prop "custom.align" "right")
            (prop "custom.width" 110)
          ])
          (byName "Severity" [ (prop "custom.width" 110) ])
        ];
      };
      options = {
        showHeader = true;
        cellHeight = "sm";
        sortBy = [
          {
            displayName = "How many";
            desc = true;
          }
        ];
      };
    }
    {
      type = "barchart";
      title = "Do these pages explain themselves: blind reviewer score, review by review";
      description = "After each change to these pages, a reviewer who is given only screenshots answers the same ten questions and is graded out of 10. One bar per review, oldest on the left. A review counts only when every data source answered; the others are grey. The work is done at three counted reviews in a row at 9 or more (the dashed line).";
      datasource = prom;
      gridPos = grid 0 29 16 7;
      targets = [
        (page.table "A" ''dashboard_review:score{counted="yes"}'')
        (page.table "B" ''dashboard_review:score{counted="no"}'')
      ];
      transformations = [
        {
          id = "joinByField";
          options = {
            byField = "review";
            mode = "outer";
          };
        }
        {
          id = "organize";
          options = {
            excludeByName = {
              "Time 1" = true;
              "Time 2" = true;
              "counted 1" = true;
              "counted 2" = true;
              Time = true;
              counted = true;
            };
            renameByName = {
              review = "Review";
              "Value #A" = "counted";
              "Value #B" = "not counted";
            };
          };
        }
        {
          id = "sortBy";
          options.sort = [ { field = "Review"; } ];
        }
      ];
      fieldConfig = {
        defaults = {
          unit = "none";
          decimals = 1;
          min = 0;
          max = 10;
          noValue = "no review yet";
          color = page.fixed page.ink.accent;
          custom = {
            fillOpacity = 90;
            lineWidth = 0;
            thresholdsStyle.mode = "dashed";
          };
          thresholds = {
            mode = "absolute";
            steps = [
              (page.step page.ink.dim null)
              (page.step page.ink.dim 9)
            ];
          };
          links = [ (link "The epic on GitHub" "${page.github}/nixos-config/issues/2057") ];
        };
        overrides = [
          (page.byName "not counted" [ (page.prop "color" (page.fixed page.ink.dim)) ])
        ];
      };
      options = {
        xField = "Review";
        orientation = "vertical";
        barWidth = 0.6;
        groupWidth = 0.7;
        stacking = "normal";
        showValue = "always";
        xTickLabelRotation = 0;
        legend = {
          displayMode = "list";
          placement = "bottom";
          showLegend = true;
        };
        tooltip.mode = "single";
      };
    }
    (tile {
      title = "Counted reviews at 9 or more";
      description = "How many reviews so far both counted and scored at least 9 of 10. Three in a row finish the work; the bars on the left show the order.";
      gridPos = grid 16 29 8 7;
      expr = ''count(dashboard_review:score{counted="yes"} >= 9) or vector(0)'';
    })
  ];
}
