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
    instant
    table
    ranged
    byName
    prop
    ;

  wipLimit = 2;
  slot = sel: "factory_slot_since_timestamp_seconds{${job}${sel}}";
  fresh = "(time() - max(factory_outcomes_last_run_timestamp_seconds{${job}}) < 1200)";
  whenFresh = e: "(${e}) and on () ${fresh}";
  items = state: ''sum(factory_state_items{${job},state="${state}"})'';
  freeImplement = ''sum(factory_free_slots{${job},kind="implement"})'';
  readyWaiting = ''sum(factory_state_unassigned_items{${job},state="ready"})'';
  wip = "max(factory_wip_batches_total{${job}})";

  coded =
    by: n: sel:
    "(max by (${by}) (${slot sel}) * 0 + ${toString n})";
  stateOf =
    by:
    whenFresh (
      lib.concatStringsSep " or " [
        (coded by 1 '',state="busy"'')
        (coded by 3 '',state="stuck"'')
        (coded by 5 '',window="closed"'')
        (coded by 2 '',state="free"'')
        (coded by 4 '',state="off"'')
      ]
    );
  linked =
    e: ''label_replace(${e}, "url", "https://github.com/$1/issues/$2", "item", "([^#]+)#([0-9]+)")'';
  perJob = "host, slot, kind, item";

  value = n: text: color: {
    type = "value";
    options.${toString n} = {
      inherit text color;
      index = n;
    };
  };
  stateMappings = [
    (value 1 "working" status.ok)
    (value 2 "free" ink.accent)
    (value 3 "stuck" status.over)
    (value 4 "off" status.empty)
    (value 5 "outside its window" ink.dim)
  ];
  blockMappings = [
    (value 0 "Dispatching" status.ok)
    (value 1 "Blocked: work in progress at its limit" status.over)
    (value 2 "Idle: no ready issue" status.near)
    (value 3 "Blocked: no free slot, some outside their window" status.near)
    (value 4 "Blocked: every implement slot is busy" status.near)
  ];
  blocked = whenFresh (
    lib.concatStringsSep " or " [
      "(vector(1) and on () (${wip} >= ${toString wipLimit}))"
      "(vector(2) and on () (${readyWaiting} == 0))"
      "(vector(3) and on () (${freeImplement} == 0) and on () (count(${slot '',state!~"busy|stuck",window="closed"''}) > 0))"
      "(vector(4) and on () (${freeImplement} == 0))"
      "(vector(0) and on () (${freeImplement} > 0))"
    ]
  );

  plain = steps: {
    mode = "absolute";
    inherit steps;
  };
  tile = x: title: description: expr: extra: {
    type = "stat";
    inherit title description;
    gridPos = grid x 9 (if title == "Dispatch" then 6 else 3) 4;
    datasource = prom;
    targets = [ (instant "A" expr "") ];
    fieldConfig = {
      defaults = lib.recursiveUpdate {
        unit = "none";
        decimals = 0;
        noValue = "no data";
        color.mode = "thresholds";
        thresholds = plain [ (step ink.primary null) ];
      } extra;
      overrides = [ ];
    };
    options = {
      colorMode = "value";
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
  sheet = title: description: gridPos: targets: order: overrides: {
    type = "table";
    inherit
      title
      description
      gridPos
      targets
      ;
    datasource = prom;
    transformations = [
      { id = "merge"; }
      {
        id = "organize";
        options = {
          excludeByName.Time = true;
          indexByName = lib.listToAttrs (lib.imap0 (i: f: lib.nameValuePair f i) order);
        };
      }
    ];
    fieldConfig = {
      defaults = {
        noValue = "unknown";
        custom = {
          align = "auto";
          filterable = false;
          inspect = false;
        };
      };
      inherit overrides;
    };
    options = {
      showHeader = true;
      cellHeight = "sm";
      footer.show = false;
      sortBy = [ ];
    };
  };
  named =
    field: name: extra:
    byName field ([ (prop "displayName" name) ] ++ extra);
  hidden = field: byName field [ (prop "custom.hidden" true) ];
  ready = "max by (repo, pr) (factory_pr_ready_timestamp_seconds{${job}})";
in
{
  uid = "factory-workers";
  title = "Dark factory: workers";
  description = "Every worker slot on every host and what it is doing now: its state, its job and the GitHub issue or pull request it works on, the queues that feed it, whether dispatch is blocked and why, each slot over the last 24 hours, and the pull requests waiting to merge.";
  tags = [
    "platform"
    "agents"
    "factory"
  ];
  schemaVersion = 39;
  editable = false;
  graphTooltip = 1;
  refresh = "1m";
  time = {
    from = "now-24h";
    to = "now";
  };
  timezone = "browser";
  links =
    map
      (
        l:
        l
        // {
          type = "link";
          icon = "dashboard";
          keepTime = true;
        }
      )
      [
        (page.link "State machine map" "/d/factory-map")
        (page.link "Limits" "/d/factory-limits")
        (page.link "Throughput" "/d/factory-throughput")
        (page.link "Start here" "/d/home")
      ];
  templating.list = [ ];
  annotations.list = [ ];
  panels = page.numbered [
    (sheet "Worker slots now"
      "One row per worker slot on every host: working, free, stuck (claimed but idle), off (its worker reports nothing) or outside its power window, the kind of job and the issue or pull request it works on (click to open it on GitHub), and how long since it took that job or was last freed."
      (grid 0 0 24 9)
      [
        (table "A" (linked (stateOf perJob)))
        (table "B" (linked "time() - max by (${perJob}) (${slot ""} > 0)"))
      ]
      [
        "host"
        "slot"
        "Value #A"
        "kind"
        "item"
        "Value #B"
        "url"
      ]
      [
        (named "host" "Host" [ ])
        (named "slot" "Slot" [ ])
        (named "Value #A" "State" [
          (prop "mappings" stateMappings)
          (prop "custom.cellOptions" { type = "color-text"; })
        ])
        (named "kind" "Job" [ ])
        (named "item" "Works on" [
          (prop "links" [
            {
              title = "Open on GitHub";
              url = "\${__data.fields.url}";
              targetBlank = true;
            }
          ])
        ])
        (named "Value #B" "For" [ (prop "unit" "s") ])
        (hidden "url")
      ]
    )
    (tile 0 "Slots working"
      "Worker slots running a job now, over every host; it should be above 0 while ready issues or reviews wait."
      ''sum(factory_slots{${job},state="busy"})''
      { }
    )
    (tile 3 "Free slots, work waiting"
      "Free slots that take implement jobs while an unclaimed ready issue waits; above 0 for more than a few minutes means the picker is not dispatching."
      "${freeImplement} * (${readyWaiting} > bool 0)"
      {
        thresholds = plain [
          (step status.ok null)
          (step status.near 1)
        ];
      }
    )
    (tile 6 "Ready issues" "Issues labelled ready for a worker over every repository, claimed or not."
      (items "ready")
      { }
    )
    (tile 9 "PRs in review" "Pull requests waiting for or getting a review of their newest head."
      (items "review")
      { }
    )
    (tile 12 "Graded, waiting to merge"
      "Pull requests whose newest head has a grade of 9 or more and wait for the merge."
      (items "mergeable")
      { }
    )
    (tile 15 "Work in progress (limit ${toString wipLimit})"
      "Merged host changes deployed or owed without a live reading, counted as deploy batches (rule 7); at ${toString wipLimit} no new implement job starts."
      (whenFresh wip)
      {
        thresholds = plain [
          (step status.ok null)
          (step status.over wipLimit)
        ];
      }
    )
    (tile 18 "Dispatch"
      "Whether the picker can start a new implement job now and, if not, the first reason: the work in progress limit, no ready issue, or no free slot (busy or outside its power window)."
      blocked
      {
        mappings = blockMappings;
        thresholds = plain [ (step ink.primary null) ];
      }
    )
    {
      type = "state-timeline";
      title = "Slot states, last 24 hours";
      description = "Each worker slot's state over time: green working, blue free, red stuck, grey off or outside its window; a long red stretch is a slot that needs a look.";
      datasource = prom;
      gridPos = grid 0 13 24 9;
      targets = [ (ranged "A" (stateOf "host, slot") "{{host}} {{slot}}") ];
      fieldConfig = {
        defaults = {
          unit = "none";
          noValue = "no data";
          color.mode = "thresholds";
          mappings = stateMappings;
          thresholds = plain [ (step status.empty null) ];
          custom = {
            fillOpacity = 85;
            lineWidth = 0;
          };
        };
        overrides = [ ];
      };
      options = {
        mergeValues = true;
        showValue = "never";
        rowHeight = 0.8;
        alignValue = "left";
        legend = {
          showLegend = false;
          displayMode = "list";
          placement = "bottom";
        };
        tooltip.mode = "single";
      };
    }
    (sheet "Pull requests waiting to merge"
      "Open pull requests graded 9 or more on their newest head with no review open, with their first grade, how long since the grade and how long since they were opened; pull requests still in review or fix are counted in the tiles above, not listed."
      (grid 0 22 24 8)
      [
        (table "A" "time() - ${ready}")
        (table "B" "max by (repo, pr) (factory_review_first_grade{${job}}) and on (repo, pr) ${ready}")
        (table "C" "time() - max by (repo, pr) (factory_pr_opened_timestamp_seconds{${job}}) and on (repo, pr) ${ready}")
      ]
      [
        "repo"
        "pr"
        "Value #B"
        "Value #A"
        "Value #C"
      ]
      [
        (named "repo" "Repository" [ ])
        (named "pr" "Pull request" [
          (prop "links" [
            {
              title = "Open on GitHub";
              url = "${page.github}/\${__data.fields.repo}/pull/\${__data.fields.pr}";
              targetBlank = true;
            }
          ])
        ])
        (named "Value #B" "First grade" [ ])
        (named "Value #A" "Graded for" [ (prop "unit" "s") ])
        (named "Value #C" "Open for" [ (prop "unit" "s") ])
      ]
    )
  ];
}
