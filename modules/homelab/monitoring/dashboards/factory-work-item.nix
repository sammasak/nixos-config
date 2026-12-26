{ lib }:
let
  look = import ./factory-look.nix { inherit lib; };
  inherit (look) ink status prom;
  names = look.allWorkItemNames;

  job = ''job="node-exporter",repo=~"$repo"'';
  doc = "https://github.com/sammasak/nixos-config/blob/main/docs/factory-states.md";
  repoColours = {
    nixos-config = "#338ced";
    skills = "#e76624";
    herman = "#00a888";
  };

  order = [
    "untriaged"
    "ready"
    "running"
    "review"
    "fix"
    "mergeable"
    "merged_not_live"
    "completed"
    "hold"
    "unlinked"
    "dropped"
  ];
  measured = [
    "ready"
    "running"
    "review"
    "fix"
    "mergeable"
    "merged_not_live"
    "hold"
  ];
  unmeasured = lib.filter (s: !(lib.elem s measured)) order;

  limits = {
    untriaged = 60;
    ready = 15;
    running = 75;
    review = 45;
    fix = 60;
    mergeable = 30;
    merged_not_live = 90;
    hold = 10080;
    unlinked = 15;
  };
  limitText =
    state:
    let
      m = limits.${state} or null;
    in
    if m == null then
      "none"
    else if lib.mod m 1440 == 0 then
      "${toString (m / 1440)}&nbsp;days"
    else
      "${toString m}&nbsp;min";

  tagged = value: state: ''label_replace(vector(${toString value}), "state", "${state}", "", "")'';
  limitVector =
    states:
    lib.concatMapStringsSep " or " (s: tagged (limits.${s} * 60) s) (
      lib.filter (s: limits ? ${s}) states
    );
  selected = tagged 1 "$state";
  pick = expr: "(${expr}) and on (state) ${selected}";
  selectedLimit = pick (limitVector order);
  notMeasured = "(${selected} and on (state) (${
    lib.concatMapStringsSep " or " (tagged 1) unmeasured
  }))";
  orNotMeasured = expr: "(${expr}) or on () (vector(-1) and on () ${notMeasured})";

  sel = name: ''${name}{${job},state="$state"}'';
  items = sel "factory_state_items";
  oldest = sel "factory_state_oldest_seconds";
  unlabelled = ''factory_issues{${job},state="unlabelled"}'';
  untriagedSelected = "(${selected} and on (state) ${tagged 1 "untriaged"})";
  day = name: "increase(${sel name}[24h])";

  buckets = [
    {
      le = "300";
      label = "5 min";
    }
    {
      le = "900";
      label = "15 min";
    }
    {
      le = "1800";
      label = "30 min";
    }
    {
      le = "3600";
      label = "1 h";
    }
    {
      le = "7200";
      label = "2 h";
    }
    {
      le = "14400";
      label = "4 h";
    }
    {
      le = "28800";
      label = "8 h";
    }
    {
      le = "86400";
      label = "1 day";
    }
    {
      le = "+Inf";
      label = "longer";
    }
  ];
  bucketSum =
    le: ''sum(increase(factory_state_dwell_seconds_bucket{${job},state="$state",le="${le}"}[24h]))'';
  bucketCount =
    i: b:
    if i == 0 then
      "round(${bucketSum b.le})"
    else
      "round(clamp_min(${bucketSum b.le} - ${bucketSum (lib.elemAt buckets (i - 1)).le}, 0))";

  grid = x: y: w: h: {
    inherit
      x
      y
      w
      h
      ;
  };
  step = color: value: { inherit color value; };
  plainSteps = {
    mode = "absolute";
    steps = [ (step ink.primary null) ];
  };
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

  inherit (look) guard fresh;
  whenFresh = expr: "(${expr}) and on () ${fresh}";
  listed =
    expr:
    ''${guard ''label_replace(${look.staleMark}, "repo", "stale data", "", "")'' expr} or label_replace(-1 * sum(absent(${look.stamp})), "repo", "no data", "", "")'';
  noDataMapping = {
    type = "value";
    options."-1" = {
      text = "no data";
      color = ink.dim;
      index = 21;
    };
  };
  notMeasuredMapping = {
    type = "value";
    options."-1" = {
      text = "not measured";
      color = ink.dim;
      index = 10;
    };
  };
  noneMappings = [
    {
      type = "value";
      options."0" = {
        text = "none";
        index = 0;
      };
    }
    {
      type = "special";
      options = {
        match = "nan";
        result = {
          text = "none";
          index = 1;
        };
      };
    }
  ];
  nanNone = [
    {
      type = "special";
      options = {
        match = "nan";
        result = {
          text = "none left";
          index = 1;
        };
      };
    }
  ];

  tile = tileWith (guard look.staleMark);
  tileWith =
    wrap: title: description: n: unit: expr: extra:
    lib.recursiveUpdate {
      type = "stat";
      inherit title description;
      datasource = prom;
      gridPos = grid (lib.mod n 4 * 6) (n / 4 * 3) 6 3;
      targets = [ (instant "A" (wrap expr) "") ];
      fieldConfig = {
        defaults = {
          inherit unit;
          noValue = "no data";
          color.mode = "thresholds";
          thresholds = plainSteps;
          mappings = [
            notMeasuredMapping
            look.staleMapping
          ];
        };
        overrides = [ ];
      };
      options = {
        colorMode = "value";
        graphMode = "none";
        justifyMode = "center";
        textMode = "value";
        wideLayout = true;
        reduceOptions = {
          calcs = [ "lastNotNull" ];
          fields = "";
          values = false;
        };
      };
    } extra;

  repoOverrides = lib.mapAttrsToList (
    repo: colour:
    byName repo [
      (prop "color" {
        mode = "fixed";
        fixedColor = colour;
      })
    ]
  ) repoColours;

  history = title: description: gridPos: unit: targets: overrides: {
    type = "timeseries";
    inherit title description gridPos;
    datasource = prom;
    inherit targets;
    fieldConfig = {
      defaults = {
        inherit unit;
        noValue = "not measured";
        color = {
          mode = "fixed";
          fixedColor = ink.accent;
        };
        custom = {
          drawStyle = "line";
          lineInterpolation = "stepAfter";
          lineWidth = 2;
          fillOpacity = 0;
          showPoints = "never";
          spanNulls = false;
          axisSoftMin = 0;
        };
        min = 0;
      };
      inherit overrides;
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

  meaning = [
    {
      state = "untriaged";
      fact = "An open issue with no pool label, no stop label and no open change linked to it.";
      mover = "The picker's triage job is meant to; today no slot takes that job, so the coordinator labels it by hand.";
      exit = "Sorted as ready, it goes to Ready for a worker. Any other class puts it on hold. A change opened by hand that closes it sends it to review.";
    }
    {
      state = "ready";
      fact = "The issue carries the label `agent:pool-ready`.";
      mover = "The picker.";
      exit = "The picker gives it to a free slot as an implement job and swaps the label: Being built.";
    }
    {
      state = "running";
      fact = "The issue carries `agent:pool-running` and no open change is linked to it yet.";
      mover = "The slot that claimed it, then the picker.";
      exit = "The slot opens a change: review. After 90 min, or if the slot empties with no closing line: back to ready. A closing line the picker cannot read, or 3 claims with no result: on hold.";
    }
    {
      state = "review";
      fact = "An open linked change with no counted grade on its newest commit.";
      mover = "The picker, then a reviewing slot that did not write the change.";
      exit = "A grade of 9 or 10: Approved to merge. Under 9: Needs a fix. A third grade, newest under 9: on hold. A text-only or pin change can merge with no grade.";
    }
    {
      state = "fix";
      fact = "The newest counted grade on the newest commit is under 9; or 9 and up while the change conflicts, a check failed, or its proof failed while main is green.";
      mover = "The slot that fixes it. For a conflict or a red check the picker gives no job, so the coordinator.";
      exit = "A new commit sends it back to review. A third grade, newest under 9: on hold.";
    }
    {
      state = "mergeable";
      fact = "Graded 9 or 10 on its newest commit, GitHub can merge it, and no check or proof failed on that commit.";
      mover = "The coordinator.";
      exit = "The coordinator merges it: Merged, not yet live for this repository, Done for the others. A conflict or red check: Needs a fix. A new commit: back to review.";
    }
    {
      state = "merged_not_live";
      fact = "Merged in this repository, and a host deployed on a schedule has no reading yet.";
      mover = "The deploy timer, then the coordinator.";
      exit = "A reading on every scheduled host, or `Live: PASS (<sha>) none` for a text-only change: Done.";
    }
    {
      state = "completed";
      fact = "Closed by its merge, and not waiting to go live.";
      mover = "Nobody.";
      exit = "None: it is never reopened.";
    }
    {
      state = "hold";
      fact = "Open, with a stop label on the issue or its change, and a reason: the class label, an `Unparsed:` or `Held:` line, or a `Blocked-by:` line.";
      mover = "The coordinator.";
      exit = "When the reason is gone, the stop label is removed and `agent:pool-ready` added: ready. A duplicate or wontfix is closed with a `Drop:` line.";
    }
    {
      state = "unlinked";
      fact = "An open change by the owner account that links no open issue.";
      mover = "The coordinator; the picker gives it no job.";
      exit = "A linking word such as `Closes #N` in its description, or a review by hand: review.";
    }
    {
      state = "dropped";
      fact = "Closed as not planned, or closed unmerged, with one `Drop: <reason>` line.";
      mover = "Nobody.";
      exit = "None: it is never reopened.";
    }
  ];

  meaningTable = lib.concatStringsSep "\n" (
    [
      "| State | What makes it this state | Who moves it | How it leaves | Limit |"
      "| --- | --- | --- | --- | --- |"
    ]
    ++ map (
      m:
      "| [${names.${m.state}}](/d/factory-work-item?var-state=${m.state}&\${repo:queryparam}) | ${m.fact} | ${m.mover} | ${m.exit} | ${limitText m.state} |"
    ) meaning
  );

  glance =
    let
      all = name: "factory_state_${name}{${job}}";
      daily = name: "increase(${all name}[24h])";
      live = refId: expr: table refId (guard (look.marksBy "state" measured) expr);
    in
    [
      (live "A" "sum by (state) (${all "items"})")
      (live "B" "max by (state) (${all "oldest_seconds"})")
      (table "C" (limitVector measured))
      (live "D" "max by (state) (${all "oldest_seconds"}) / on (state) (${limitVector measured})")
      (live "E" "round(sum by (state) (${daily "breaches_total"}))")
      (live "F" "round(sum by (state) (${daily "dwell_seconds_count"}))")
      (live "G" "histogram_quantile(0.5, sum by (state, le) (${daily "dwell_seconds_bucket"}))")
      (table "H" (lib.concatStringsSep " or " (lib.imap1 (i: s: tagged i s) measured)))
    ];
  glanceColumns = {
    "Value #A" = {
      name = "In it now";
      unit = "none";
    };
    "Value #B" = {
      name = "Oldest";
      unit = "s";
      mappings = noneMappings;
    };
    "Value #C" = {
      name = "Limit";
      unit = "s";
    };
    "Value #D" = {
      name = "Status";
      unit = "none";
      mappings = look.loadMappings;
      cell = "color-text";
    };
    "Value #E" = {
      name = "Went over, 24 h";
      unit = "none";
    };
    "Value #F" = {
      name = "Left, 24 h";
      unit = "none";
    };
    "Value #G" = {
      name = "Median stay, 24 h";
      unit = "s";
      mappings = noneMappings;
    };
  };

  prLink = {
    title = "Open the change on GitHub";
    url = "https://github.com/sammasak/\${__data.fields.repo}/pull/\${__data.fields.pr}";
    targetBlank = true;
  };
  itemTable = title: description: gridPos: noValue: targets: columns: sortBy: {
    type = "table";
    inherit title description gridPos;
    datasource = prom;
    inherit targets;
    transformations = [
      { id = "merge"; }
      {
        id = "organize";
        options = {
          excludeByName.Time = true;
          indexByName = lib.listToAttrs (
            lib.imap0 (i: f: lib.nameValuePair f i) (
              [
                "repo"
                "pr"
                "host"
              ]
              ++ lib.attrNames columns
            )
          );
        };
      }
    ];
    fieldConfig = {
      defaults = {
        unit = "none";
        inherit noValue;
        color.mode = "thresholds";
        thresholds = plainSteps;
        custom = {
          align = "auto";
          cellOptions.type = "auto";
        };
      };
      overrides = [
        (byName "repo" [ (prop "displayName" "Repository") ])
        (byName "pr" [
          (prop "displayName" "Change")
          (prop "links" [ prLink ])
        ])
        (byName "host" [ (prop "displayName" "Host") ])
      ]
      ++ lib.mapAttrsToList (
        field: c:
        byName field [
          (prop "displayName" c.name)
          (prop "unit" "s")
          (prop "noValue" (c.noValue or "none"))
          (prop "mappings" [
            look.staleMapping
            noDataMapping
          ])
        ]
      ) columns;
    };
    options = {
      showHeader = true;
      cellHeight = "sm";
      footer.show = false;
      inherit sortBy;
    };
  };
in
{
  uid = "factory-work-item";
  title = "Dark factory: work item";
  description = "One work item state of docs/factory-states.md in depth: its numbers now, its history, how long items stay, and the items the exporter lists.";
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
  links = [
    {
      type = "link";
      title = "State machine map";
      url = "/d/factory-map?\${repo:queryparam}";
      icon = "dashboard";
      keepTime = true;
    }
    {
      type = "link";
      title = "What the states mean";
      url = doc;
      icon = "doc";
      targetBlank = true;
    }
  ];
  templating.list = [
    look.repoVariable
    {
      name = "state";
      label = "State";
      type = "custom";
      description = "The work item state this page shows.";
      multi = false;
      includeAll = false;
      query = lib.concatMapStringsSep "," (
        s: "${lib.replaceStrings [ "," ] [ "\\," ] names.${s}} : ${s}"
      ) order;
      current = {
        text = names.review;
        value = "review";
      };
      options = map (s: {
        text = names.${s};
        value = s;
        selected = s == "review";
      }) order;
    }
  ];
  panels = lib.imap1 (i: p: p // { id = i; }) [
    (tile "In this state now"
      "Items in the selected state now. For New, not sorted it counts open issues with no label, which also counts issues that already have a change."
      0
      "none"
      (orNotMeasured "sum(${items}) or (sum(${unlabelled}) and on () ${untriagedSelected})")
      { }
    )
    (tile "Oldest" "How long the oldest item now in this state has been in it." 1 "s"
      (orNotMeasured "max(${oldest})")
      {
        fieldConfig.defaults.mappings = [
          notMeasuredMapping
          look.staleMapping
        ]
        ++ noneMappings;
      }
    )
    (tileWith (expr: expr) "Limit"
      "How long an item may stay in this state, from docs/factory-states.md."
      2
      "s"
      "sum(${selectedLimit})"
      { fieldConfig.defaults.noValue = "none"; }
    )
    (tile "Status"
      "The oldest item's wait as a share of the limit: within it, near it (80 %) or over it. Empty when no item is in the state."
      3
      "none"
      (orNotMeasured "max(${oldest}) / on () sum(${selectedLimit})")
      {
        options.colorMode = "background_solid";
        fieldConfig.defaults.mappings = look.loadMappings ++ [ notMeasuredMapping ];
      }
    )
    (tile "Went over the limit, 24 h"
      "Items that entered this state and passed its limit in the last 24 hours."
      4
      "none"
      (orNotMeasured "round(sum(${day "factory_state_breaches_total"}))")
      { }
    )
    (tile "Left in 24 h" "Items that left this state in the last 24 hours." 5 "none"
      (orNotMeasured "round(sum(${day "factory_state_dwell_seconds_count"}))")
      { }
    )
    (tile "Median stay, 24 h"
      "Half of the items that left this state in the last 24 hours had stayed less than this, read from the stay buckets."
      6
      "s"
      (orNotMeasured "histogram_quantile(0.5, sum by (le) (${day "factory_state_dwell_seconds_bucket"}))")
      {
        fieldConfig.defaults.mappings = [
          notMeasuredMapping
          look.staleMapping
        ]
        ++ nanNone;
      }
    )
    (tileWith (expr: expr) "Data age"
      "Time since the exporter last read GitHub and the hosts. Past 20 min every number on this page reads stale instead of its old value."
      7
      "s"
      look.age
      { fieldConfig.defaults.thresholds.steps = look.ageSteps; }
    )
    {
      type = "text";
      title = "What this state means";
      description = "The fact that puts an item in each state, who moves it on and how it leaves, rewritten from docs/factory-states.md.";
      gridPos = grid 0 6 24 20;
      options = {
        mode = "markdown";
        content = ''
          You are looking at **''${state:text}** for **''${repo:text}**. Its row is below with the other ten states; select a name to switch to it.

          Words: the *picker* is a timer that hands out jobs every five minutes. A *slot* is one isolated worker. The *coordinator* is the interactive session that merges and deploys. A *grade* is a reviewer's score out of 10 on the newest commit of a change.

          ${meaningTable}

          The full rules, the exact lines each move writes and what is not enforced yet: [docs/factory-states.md](${doc}).
        '';
      };
    }
    {
      type = "row";
      title = "History";
      collapsed = false;
      gridPos = grid 0 26 24 1;
      panels = [ ];
    }
    (history "Items in this state"
      "How many items were in the selected state, by repository. A gap: the exporter's data was over 20 min old or missing then."
      (grid 0 27 12 8)
      "none"
      [
        (ranged "A"
          (whenFresh "sum by (repo) (${items}) or (sum by (repo) (${unlabelled}) and on () ${untriagedSelected})")
          "{{repo}}"
        )
      ]
      repoOverrides
    )
    (history "Oldest item against the limit"
      "How long the oldest item in the selected state had waited, with the state's limit as a dashed red line."
      (grid 12 27 12 8)
      "s"
      [
        (ranged "A" (whenFresh "max(${oldest})") "Oldest")
        (ranged "B" "sum(${selectedLimit}) and on () max(${oldest})" "Limit")
      ]
      [
        (byName "Limit" [
          (prop "color" {
            mode = "fixed";
            fixedColor = status.over;
          })
          (prop "custom.lineStyle" {
            fill = "dash";
            dash = [
              8
              6
            ];
          })
          (prop "custom.lineWidth" 1)
        ])
      ]
    )
    {
      type = "state-timeline";
      title = "Within its limit?";
      description = "For each repository, whether the oldest item in the selected state was within the limit (green), near it (amber), over it (red) or the state was empty (grey).";
      datasource = prom;
      gridPos = grid 0 35 12 8;
      targets = [
        (ranged "A"
          (whenFresh "(max by (repo) (${oldest}) / on () group_left () sum(${selectedLimit})) or on () (label_replace(vector(-1), \"repo\", \"not measured\", \"\", \"\") and on () ${notMeasured})")
          "{{repo}}"
        )
      ];
      fieldConfig = {
        defaults = {
          unit = "none";
          noValue = "no data";
          color.mode = "thresholds";
          mappings = look.loadMappings ++ [ notMeasuredMapping ];
          thresholds = {
            mode = "absolute";
            steps = [ (step status.empty null) ];
          };
          custom = {
            fillOpacity = 85;
            lineWidth = 0;
          };
        };
        overrides = [ ];
      };
      options = {
        mergeValues = false;
        showValue = "never";
        rowHeight = 0.8;
        alignValue = "left";
        legend = {
          showLegend = true;
          displayMode = "list";
          placement = "bottom";
        };
        tooltip.mode = "single";
      };
    }
    {
      type = "bargauge";
      title = "How long items stay";
      description = "Items that left the selected state in the last 24 hours, by how long they stayed: each bar counts stays up to its time and longer than the bar above.";
      datasource = prom;
      gridPos = grid 12 35 12 8;
      targets = lib.imap0 (
        i: b:
        instant (lib.elemAt (lib.stringToCharacters "ABCDEFGHI") i) (guard look.staleMark (
          bucketCount i b
        )) b.label
      ) buckets;
      fieldConfig = {
        defaults = {
          unit = "none";
          decimals = 0;
          min = 0;
          noValue = "not measured";
          mappings = [ look.staleMapping ];
          color = {
            mode = "fixed";
            fixedColor = ink.accent;
          };
          thresholds = plainSteps;
        };
        overrides = [ ];
      };
      options = {
        orientation = "horizontal";
        displayMode = "basic";
        valueMode = "text";
        namePlacement = "left";
        showUnfilled = true;
        sizing = "auto";
        minVizHeight = 16;
        maxVizHeight = 300;
        reduceOptions = {
          calcs = [ "lastNotNull" ];
          fields = "";
          values = false;
        };
        legend.showLegend = false;
      };
    }
    {
      type = "row";
      title = "The items";
      collapsed = false;
      gridPos = grid 0 43 24 1;
      panels = [ ];
    }
    (itemTable "Approved, waiting to merge"
      "Open changes whose newest grade on their newest commit is 9 or more, and how long since that grade."
      (grid 0 44 8 8)
      "nothing waiting"
      [
        (table "A" (listed "time() - max by (repo, pr) (factory_pr_ready_timestamp_seconds{${job}})"))
      ]
      {
        "Value" = {
          name = "Waiting";
        };
      }
      [
        {
          displayName = "Waiting";
          desc = true;
        }
      ]
    )
    (itemTable "Merged, not yet live"
      "Merged changes with no passing reading on a scheduled host, by host: time since the merge and since the host was deployed with it."
      (grid 8 44 8 8)
      "nothing waiting"
      [
        (table "A" (
          listed "time() - max by (repo, pr, host) (factory_pr_awaiting_live_timestamp_seconds{${job}})"
        ))
        (table "B" (
          whenFresh "time() - max by (repo, pr, host) (factory_pr_deployed_timestamp_seconds{${job}} and on (repo, pr, host) factory_pr_awaiting_live_timestamp_seconds{${job}})"
        ))
      ]
      {
        "Value #A" = {
          name = "Since merge";
        };
        "Value #B" = {
          name = "Since deploy";
          noValue = "not deployed";
        };
      }
      [
        {
          displayName = "Since merge";
          desc = true;
        }
      ]
    )
    {
      type = "text";
      title = "Items in the other states";
      description = "Why the other states have no list of items here.";
      gridPos = grid 16 44 8 8;
      options = {
        mode = "markdown";
        content = ''
          The exporter lists single items only for the two tables beside this one: changes approved to merge and changes merged but not yet live.

          For every other state the list of items is **not measured yet**. It arrives with the series `factory_item_state`, one series per item with its state and time in it: row 5 of part E in [docs/factory-states.md](${doc}), in iteration 2 of the epic.
        '';
      };
    }
    {
      type = "row";
      title = "All states at a glance";
      collapsed = false;
      gridPos = grid 0 52 24 1;
      panels = [ ];
    }
    {
      type = "table";
      title = "Every measured state";
      description = "One row per measured work item state, the same numbers as the map. Select a state to open it on this page. A number reads stale when the exporter last wrote over 20 min ago.";
      datasource = prom;
      gridPos = grid 0 53 24 9;
      targets = glance;
      transformations = [
        { id = "merge"; }
        {
          id = "sortBy";
          options.sort = [ { field = "Value #H"; } ];
        }
        {
          id = "organize";
          options = {
            excludeByName = {
              Time = true;
              "Value #H" = true;
            };
            indexByName = {
              state = 0;
              "Value #A" = 1;
              "Value #B" = 2;
              "Value #C" = 3;
              "Value #D" = 4;
              "Value #E" = 5;
              "Value #F" = 6;
              "Value #G" = 7;
            };
          };
        }
      ];
      fieldConfig = {
        defaults = {
          unit = "none";
          noValue = "no data";
          color.mode = "thresholds";
          thresholds = plainSteps;
          custom = {
            align = "auto";
            cellOptions.type = "auto";
          };
        };
        overrides = [
          (byName "state" [
            (prop "displayName" "State")
            (prop "unit" "none")
            (prop "mappings" [
              {
                type = "value";
                options = lib.listToAttrs (
                  lib.imap0 (
                    i: s:
                    lib.nameValuePair s {
                      text = names.${s};
                      index = i;
                    }
                  ) measured
                );
              }
            ])
            (prop "links" [
              {
                title = "Open this state";
                url = "/d/factory-work-item?var-state=\${__value.raw}&\${repo:queryparam}&\${__url_time_range}";
              }
            ])
          ])
        ]
        ++ lib.mapAttrsToList (
          field: c:
          byName field (
            [
              (prop "displayName" c.name)
              (prop "unit" c.unit)
            ]
            ++ [ (prop "mappings" (c.mappings or [ ] ++ [ look.staleMapping ])) ]
            ++ lib.optional (c ? cell) (prop "custom.cellOptions" { type = c.cell; })
          )
        ) glanceColumns;
      };
      options = {
        showHeader = true;
        cellHeight = "sm";
        footer.show = false;
      };
    }
  ];
}
