{ lib }:
let
  look = import ./factory-look.nix { inherit lib; };
  inherit (look) ink status prom;
  factoryMap = import ./factory-map.nix { inherit lib; };

  job = ''job="node-exporter"'';
  mine = ''${job},repo=~"$repo"'';
  doc = "https://github.com/sammasak/nixos-config/blob/main/docs/factory-states.md";
  week = toString (7 * 86400);

  limitSeconds = lib.listToAttrs (
    lib.concatMap
      (
        t:
        map (m: lib.nameValuePair (lib.last m) (lib.toInt (lib.head m))) (
          lib.filter lib.isList (
            builtins.split ''label_replace\(vector\(([0-9]+)\), "state", "([a-z_]+)"'' t.expr
          )
        )
      )
      (
        lib.filter (t: t.legendFormat or "" == "{{state}} load") (
          lib.concatMap (p: p.targets or [ ]) factoryMap.panels
        )
      )
  );
  states = lib.filter (s: limitSeconds ? ${s}) look.workItemOrder;
  limitVector = lib.concatMapStringsSep " or " (
    s: ''label_replace(vector(${toString limitSeconds.${s}}), "state", "${s}", "", "")''
  ) states;

  grid = x: y: w: h: {
    inherit
      x
      y
      w
      h
      ;
  };
  step = color: value: { inherit color value; };
  prop = id: value: { inherit id value; };
  byName = name: properties: {
    matcher = {
      id = "byName";
      options = name;
    };
    inherit properties;
  };
  instant = refId: expr: legend: {
    datasource = prom;
    inherit refId expr;
    legendFormat = legend;
    instant = true;
    range = false;
  };
  table = refId: expr: instant refId expr "__auto" // { format = "table"; };

  empty = {
    type = "special";
    options = {
      match = "null+nan";
      result = {
        text = "no data";
        color = ink.dim;
        index = 90;
      };
    };
  };
  plain = {
    mode = "absolute";
    steps = [ (step ink.primary null) ];
  };
  share = {
    mode = "absolute";
    steps = [
      (step status.ok null)
      (step status.near 0.8)
      (step status.over 1)
    ];
  };
  coloured = prop "custom.cellOptions" { type = "color-text"; };

  named =
    family: text: from: expr:
    ''max by (family, limit) (label_replace(label_replace(${expr}, "limit", "${text}", "${from}", "(.*)"), "family", "${family}", "", ""))'';
  slotMemory = ''max by (node) (container_memory_working_set_bytes{job="cadvisor",cgroup="slots"})'';
  slotMemoryShare = "${slotMemory} / on (node) node:memory_slots_limit_bytes";
  hostMemoryShare = "1 - max by (node) (node_memory_MemAvailable_bytes{${job}}) / on (node) node:memory_total_bytes";
  wipLimit = 2;
  planUsed = "max by (window) (claude_plan_used_ratio{${job}}) and on (window) (max by (window) (claude_plan_resets_at_timestamp_seconds{${job}}) > time())";
  fresh = "(time() - max(factory_outcomes_last_run_timestamp_seconds{${job}}) < 1200)";
  githubRate = "1 - max by (resource) (factory_github_rate_remaining{${job}}) / on (resource) max by (resource) (factory_github_rate_limit{${job}}) and on (resource) (max by (resource) (factory_github_rate_reset_timestamp_seconds{${job}}) > time()) and on () ${fresh}";
  gpuShare = ''max by (node) (nvidia_smi_memory_used_bytes{job="nvidia-gpu"} / nvidia_smi_memory_total_bytes{job="nvidia-gpu"})'';
  candidates = [
    (named "slots" "Worker slots in use" ""
      ''1 - sum(factory_slots{${job},state="free"}) / sum(factory_slots{${job}})''
    )
    (named "job kinds" "No free slot for $1 jobs" "kind"
      "max by (kind) (factory_free_slots{${job}}) == bool 0"
    )
    (named "heavy lock" "Heavy lock wait, $1" "node"
      "avg_over_time(((node:heavy_lock_waiters or node:heavy_lock_held * 0) > bool 0)[1h:1m])"
    )
    (named "slot memory" "Slot memory, $1" "node" slotMemoryShare)
    (named "host memory" "Host memory, $1" "node" hostMemoryShare)
    (named "gpu memory" "GPU memory, $1" "node" gpuShare)
    (named "model quota" "Free model quota, $1" "quota_group"
      "1 - min by (quota_group) (llm_gateway_quota_remaining_ratio)"
    )
    (named "claude plan" "Claude plan, $1 window" "window" planUsed)
    (named "github rate" "GitHub API rate, $1" "resource" githubRate)
    (named "wip" "Unread deploy batches (rule 7, limit ${toString wipLimit})" ""
      "max(factory_wip_batches_total{${job}}) / ${toString wipLimit} and on () ${fresh} unless on () (max(factory_outcomes_source_failed{${job}}) == 1)"
    )
  ];
  families = toString (lib.length candidates);
  allLimits = lib.concatStringsSep " or " candidates;

  freeSlots = kind: ''sum(factory_free_slots{${job},kind="${kind}"})'';
  unassigned = state: ''sum(factory_state_unassigned_items{${mine},state="${state}"})'';
  claimed =
    state: base: kind:
    code state "${toString base} + 2 * (${unassigned state} == bool 0) + (${freeSlots kind} > bool 0) * (${unassigned state} > bool 0)";
  lockWaiters = "(sum(max by (node) (sum by (node, lane) (worker_heavy_lock_waiters{${job}}))) or sum(worker_heavy_lock_held{${job}}) * 0)";
  awaiting = "factory_pr_awaiting_live_timestamp_seconds{${mine}}";
  deployed = "factory_pr_deployed_timestamp_seconds{${mine}}";
  notLive = ''sum(factory_state_items{${mine},state="merged_not_live"})'';
  unread = "(count(${awaiting} and on (repo, pr, host) ${deployed}) or ${notLive} * 0)";
  code = state: expr: ''label_replace(${expr}, "state", "${state}", "", "")'';
  waiting = "(sum by (state) (factory_state_items{${mine}}) > 0)";
  reasons = "(${reasonOf}) and on (state) ${waiting}";
  reasonOf = lib.concatStringsSep " or " [
    (claimed "ready" 11 "implement")
    (code "ready" "11 + (${freeSlots "implement"} > bool 0)")
    (code "running" "21 + (${lockWaiters} > bool 0)")
    (claimed "review" 31 "review")
    (code "review" "31 + (${freeSlots "review"} > bool 0)")
    (claimed "fix" 41 "fix")
    (code "fix" "41 + (${freeSlots "fix"} > bool 0)")
    (code "mergeable" "vector(51)")
    (code "merged_not_live" "61 + (${unread} > bool 0)")
    (code "hold" "vector(71)")
  ];
  reasonText = {
    "11" = "Every slot that takes implement jobs is busy";
    "12" = "A slot is free: the picker has not claimed the item";
    "13" = "Claimed: a worker has it and has not started building";
    "21" = "A worker is building it";
    "22" = "A build is waiting for the heavy lock";
    "31" = "No slot that takes review jobs is free";
    "32" = "A review slot is free: the picker has not started the review";
    "33" = "Claimed: a reviewer is grading it";
    "41" = "No slot that takes fix jobs is free";
    "42" = "A fix slot is free: the picker has not started the fix";
    "43" = "Claimed: a worker is fixing it";
    "51" = "Waiting for the coordinator to merge it into main";
    "61" = "Merged: waiting for a deploy to its host";
    "62" = "Deployed: waiting for a live reading on the host";
    "71" = "Held on purpose: the reasons are in Why items are on hold";
  };
  holdText = {
    epic = "An epic: its parts are the work";
    question = "A question for the owner";
    needs-owner = "Needs the owner";
    blocked = "Blocked, by its class label";
    tracking = "Tracks other work";
    held = "Held by the picker, see its Held line";
    unparsed = "A worker's closing line the picker could not parse";
    blocked-by = "Waits for another issue (Blocked-by)";
    none = "No reason recorded: a defect";
  };
  oldest = "max by (state) (factory_state_oldest_seconds{${mine}})";
  load = "${oldest} / on (state) (${limitVector})";

  merged = "max by (repo, pr) (factory_pr_merged_timestamp_seconds{${mine}})";
  opened = "max by (repo, pr) (factory_pr_opened_timestamp_seconds{${mine}})";
  recent = expr: "(${expr} > time() - ${week})";
  toMerge = q: "quantile(${q}, ${recent merged} - on (repo, pr) ${opened})";
  firstLive = "min by (repo, pr) (factory_pr_verified_live_timestamp_seconds{${mine}})";
  toLive = q: "quantile(${q}, ${firstLive} - on (repo, pr) ${recent merged})";

  harness = name: expr: ''label_replace(${expr}, "harness", "${name}", "", "")'';
  tokens =
    window:
    lib.concatStringsSep " or " [
      (harness "Claude Code" "sum by (model) (increase(claude_code_token_usage_tokens_total[${window}]))")
      (harness "Codex" ''sum by (model) (increase(codex_turn_token_usage_sum{harness="codex",token_type!="total"}[${window}]))'')
      (harness "Gateway" ''sum by (model) (increase(llm_gateway_observed_tokens_total{direction="total"}[${window}]))'')
    ];
  cost =
    window:
    harness "Claude Code" "sum by (model) (increase(claude_code_cost_usage_USD_total[${window}]))";

  tile =
    title: description: gridPos: unit: expr: extra:
    lib.recursiveUpdate {
      type = "stat";
      inherit title description gridPos;
      datasource = prom;
      targets = [ (instant "A" expr "") ];
      fieldConfig = {
        defaults = {
          inherit unit;
          noValue = "no data";
          color.mode = "thresholds";
          thresholds = plain;
          mappings = [ empty ];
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
  section = title: y: {
    type = "row";
    inherit title;
    collapsed = false;
    gridPos = grid 0 y 24 1;
    panels = [ ];
  };
  sheet = title: description: gridPos: targets: order: overrides: {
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
          indexByName = lib.listToAttrs (lib.imap0 (i: f: lib.nameValuePair f i) order);
        };
      }
    ];
    fieldConfig = {
      defaults = {
        noValue = "no data";
        color.mode = "thresholds";
        thresholds = plain;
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
  measure =
    field: name: description: unit: extra:
    byName field (
      [
        (prop "displayName" name)
        (prop "description" description)
        (prop "unit" unit)
      ]
      ++ extra
    );
  ratio = [
    coloured
    (prop "thresholds" share)
    (prop "decimals" 0)
  ];
  pressure = [
    coloured
    (prop "decimals" 1)
    (prop "thresholds" {
      mode = "absolute";
      steps = [
        (step ink.primary null)
        (step status.near 0.1)
        (step status.over 0.25)
      ];
    })
  ];
  counted = [
    coloured
    (prop "decimals" 0)
    (prop "thresholds" {
      mode = "absolute";
      steps = [
        (step ink.primary null)
        (step status.over 1)
      ];
    })
  ];
in
{
  uid = "factory-limits";
  title = "Dark factory: limits";
  description = "What limits the factory right now and why: the tightest limit, tokens and cost, each host's memory, pressure, heavy lock and slots, where work waits past its limit with the reason, and how old the queues are.";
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
      title = "Throughput over time";
      url = "/d/factory-throughput";
      icon = "dashboard";
      keepTime = false;
    }
    {
      type = "link";
      title = "What the states mean";
      url = doc;
      icon = "doc";
      targetBlank = true;
    }
  ];
  templating.list = [ look.repoVariable ];
  panels = lib.imap1 (i: p: p // { id = i; }) (
    [
      (tile "Tightest limit now"
        "The measured limit closest to full, with how full it is. 100 % means nothing is left of it. It is picked from the bars below; a limit this page cannot measure is listed under What this page cannot show and can never win here."
        (grid 0 0 10 4)
        "percentunit"
        "topk(1, ${allLimits})"
        {
          targets = [ (instant "A" "topk(1, ${allLimits})" "{{limit}}") ];
          fieldConfig.defaults = {
            decimals = 0;
            thresholds = share;
          };
          options = {
            textMode = "value_and_name";
            justifyMode = "auto";
          };
        }
      )
      (tile "Limits measured"
        "How many of the ${families} kinds of limit have data now: slots, job kinds, heavy lock, slot memory, host memory, GPU memory, model quota, Claude plan, GitHub API rate and unread deploy batches. Fewer than ${families} means the tightest limit was picked without the missing ones."
        (grid 10 0 4 4)
        "none"
        "count(count by (family) (${allLimits}))"
        {
          fieldConfig.defaults = {
            unit = "suffix: of ${families}";
            thresholds = {
              mode = "absolute";
              steps = [
                (step status.near null)
                (step ink.primary (lib.length candidates))
              ];
            };
          };
        }
      )
      (tile "States past their limit"
        "Work item states whose oldest item has waited longer than the state's limit in docs/factory-states.md. The table Where work is stuck and why names them."
        (grid 14 0 4 4)
        "none"
        "count(${load} > 1) or (count(${oldest}) * 0)"
        {
          fieldConfig.defaults.thresholds = {
            mode = "absolute";
            steps = [
              (step ink.primary null)
              (step status.over 1)
            ];
          };
        }
      )
      (tile "Free slots" "Worker slots with no task now, of all slots on the slot hosts." (grid 18 0 3
        4
      ) "none" ''sum(factory_slots{${job},state="free"})'' { })
      (tile "Data age"
        "Time since the exporter last read GitHub and the hosts. Work item numbers older than 20 min are not trusted."
        (grid 21 0 3 4)
        "s"
        "time() - max(factory_outcomes_last_run_timestamp_seconds{${job}})"
        {
          fieldConfig.defaults = {
            decimals = 0;
            thresholds = {
              mode = "absolute";
              steps = [
                (step ink.primary null)
                (step status.near 600)
                (step status.over 1200)
              ];
            };
          };
        }
      )
      {
        type = "bargauge";
        title = "Every measured limit, fullest first";
        description = "Each limit as a share of what there is: slots in use, job kinds with no free slot (100 % when none is free), the share of the last hour in which a build waited for the heavy lock, slot memory against the slice budget, host memory in use, GPU memory in use, the free model quota used today, the Claude plan's five-hour and weekly window use at lenovo's last status-line reading until the window resets (a lower bound when the reading is old: Claude plan use shows its age), the owner's GitHub API rate used in its current hour (core is REST, graphql is GraphQL; every slot's proxy and lenovo's gh spend it) until that hour resets, left out when the exporter is over 20 min old or its read failed, and the unread deploy batches (merges deployed to a host with no live reading yet) against the rule 7 limit of ${toString wipLimit}, left out when the exporter is over 20 min old or a source failed, as the picker then counts WIP as unknown. Amber from 80 %, red at 100 %.";
        datasource = prom;
        gridPos = grid 0 4 14 11;
        targets = [ (instant "A" "sort_desc(${allLimits})" "{{limit}}") ];
        fieldConfig = {
          defaults = {
            unit = "percentunit";
            decimals = 0;
            min = 0;
            max = 1;
            noValue = "no data";
            color.mode = "thresholds";
            thresholds = share;
            mappings = [ empty ];
          };
          overrides = [ ];
        };
        options = {
          orientation = "horizontal";
          displayMode = "basic";
          valueMode = "text";
          showUnfilled = true;
          namePlacement = "left";
          minVizHeight = 14;
          maxVizHeight = 22;
          sizing = "manual";
          reduceOptions = {
            calcs = [ "lastNotNull" ];
            fields = "";
            values = false;
          };
        };
      }
      {
        type = "text";
        title = "What this page cannot show";
        description = "Limits and reasons no exporter writes yet. They are named here so that an empty place on this page is never read as zero.";
        gridPos = grid 14 4 10 11;
        options = {
          mode = "markdown";
          content = ''
            These have **no series yet**. Nothing on this page stands in for them.

            | Missing | Who should write it |
            | --- | --- |
            | The plan's token limit for Codex, and how much of it is used | no exporter reads it: **limit not known** |
            | A stop label on a PR, not on its issue | factory-outcomes |
            | Cost of Codex and gateway tokens | the harness telemetry |

            The states and their limits come from [docs/factory-states.md](${doc}) by way of the [state machine map](/d/factory-map).
          '';
        };
      }
      (section "Tokens and cost" 15)
      (
        sheet "Tokens and cost by harness and model"
          "Tokens and estimated US dollars in the last hour and the last 24 hours, per harness and model, as far as harness telemetry reaches Prometheus. Gateway rows are the local and free models behind the LLM gateway. The Claude plan's windows are in Claude plan use beside it; Codex's plan limit is not known; an empty cost cell means no cost series, not zero."
          (grid 0 16 12 6)
          [
            (table "A" (tokens "1h"))
            (table "B" (tokens "24h"))
            (table "C" (cost "1h"))
            (table "D" (cost "24h"))
          ]
          [
            "harness"
            "model"
            "Value #A"
            "Value #B"
            "Value #C"
            "Value #D"
          ]
          [
            (byName "harness" [ (prop "displayName" "Harness") ])
            (byName "model" [ (prop "displayName" "Model") ])
            (measure "Value #A" "Tokens, 1 h" "Tokens of every type in the last hour." "short" [ ])
            (measure "Value #B" "Tokens, 24 h" "Tokens of every type in the last 24 hours." "short" [ ])
            (measure "Value #C" "Cost, 1 h" "Estimated cost in the last hour; Claude Code only." "currencyUSD" [
              (prop "noValue" "no cost series")
            ])
            (measure "Value #D" "Cost, 24 h" "Estimated cost in the last 24 hours; Claude Code only."
              "currencyUSD"
              [ (prop "noValue" "no cost series") ]
            )
          ]
        // {
          options = {
            showHeader = true;
            cellHeight = "sm";
            footer.show = false;
            sortBy = [
              {
                displayName = "Tokens, 24 h";
                desc = true;
              }
            ];
          };
        }
      )
      {
        type = "bargauge";
        title = "Free model quota used today";
        description = "The daily free quota of each quota group behind the LLM gateway. 100 % means the provider now refuses requests; 0 % also covers a group with no daily limit configured.";
        datasource = prom;
        gridPos = grid 12 16 6 6;
        targets = [
          (instant "A" "sort_desc(1 - min by (quota_group) (llm_gateway_quota_remaining_ratio))"
            "{{quota_group}}"
          )
        ];
        fieldConfig = {
          defaults = {
            unit = "percentunit";
            decimals = 0;
            min = 0;
            max = 1;
            noValue = "no data";
            color.mode = "thresholds";
            thresholds = share;
            mappings = [ empty ];
          };
          overrides = [ ];
        };
        options = {
          orientation = "horizontal";
          displayMode = "basic";
          valueMode = "text";
          showUnfilled = true;
          namePlacement = "left";
          minVizHeight = 14;
          maxVizHeight = 22;
          sizing = "manual";
          reduceOptions = {
            calcs = [ "lastNotNull" ];
            fields = "";
            values = false;
          };
        };
      }
      (sheet "Claude plan use"
        "The Claude plan's five-hour and weekly windows as lenovo's Claude Code status line last saw them (usage-reset-pages writes them every 5 min from ~/.cache/claude-code/rate-limits.json). The status line reads them only while a session on lenovo runs, so a used share older than the reading age may be low. A window whose reset has passed shows no used share: it is not known until a session reads it again. No rows: the file is missing or unreadable."
        (grid 18 16 6 6)
        [
          (table "A" planUsed)
          (table "B" "max by (window) (claude_plan_resets_at_timestamp_seconds{${job}}) * 1000")
          (table "C" "time() - (max(claude_plan_reading_timestamp_seconds{${job}}) + on () group_right 0 * max by (window) (claude_plan_resets_at_timestamp_seconds{${job}}))")
        ]
        [
          "window"
          "Value #A"
          "Value #B"
          "Value #C"
        ]
        [
          (byName "window" [ (prop "displayName" "Window") ])
          (measure "Value #A" "Used" "Share of the window used at the last reading." "percentunit" (
            ratio ++ [ (prop "noValue" "reset since") ]
          ))
          (measure "Value #B" "Resets" "When the window resets." "dateTimeFromNow" [ ])
          (measure "Value #C" "Reading age" "Time since the status line last wrote the file." "s" [
            (prop "decimals" 0)
          ])
        ]
      )
      (section "Hardware per host" 22)
      (sheet "Memory, kills and pressure per host"
        "One row per host. Slot memory is what the worker slots use together against their slice budget; a host with no slots has no budget. Pressure is the share of the last 5 min in which some task waited for that resource."
        (grid 0 23 24 7)
        [
          (table "A" "max by (node) (node_memory_MemAvailable_bytes{${job}})")
          (table "B" "max by (node) (node:memory_total_bytes)")
          (table "C" slotMemory)
          (table "D" "max by (node) (node:memory_slots_limit_bytes)")
          (table "E" slotMemoryShare)
          (table "F" "max by (node) (node:oom_kills:increase1h)")
          (table "G" "max by (node) (node:slots_oom_kills:increase1h)")
          (table "H" "max by (node) (node:pressure_memory_some:ratio5m)")
          (table "I" "max by (node) (node:pressure_cpu_some:ratio5m)")
          (table "J" "max by (node) (node:pressure_io_some:ratio5m)")
        ]
        (
          [ "node" ]
          ++ map (r: "Value #${r}") [
            "A"
            "B"
            "C"
            "D"
            "E"
            "F"
            "G"
            "H"
            "I"
            "J"
          ]
        )
        [
          (byName "node" [ (prop "displayName" "Host") ])
          (measure "Value #A" "Memory free" "Memory the host can still hand out." "bytes" [ ])
          (measure "Value #B" "Memory total" "Memory installed." "bytes" [ ])
          (measure "Value #C" "Slots use" "Memory the worker slots use together now." "bytes" [ ])
          (measure "Value #D" "Slot budget" "The memory limit of the slice that holds the worker slots."
            "bytes"
            [
              (prop "noValue" "no slots")
            ]
          )
          (measure "Value #E" "Of budget" "Slot memory as a share of the slot budget. Amber from 80 %."
            "percentunit"
            (ratio ++ [ (prop "noValue" "no slots") ])
          )
          (measure "Value #F" "Kills, 1 h"
            "Processes the kernel killed for memory on the host in the last hour."
            "none"
            counted
          )
          (measure "Value #G" "In slots, 1 h" "Of those, kills inside the worker slots." "none" (
            counted ++ [ (prop "noValue" "no slots") ]
          ))
          (measure "Value #H" "Memory wait" "Share of the last 5 min some task waited for memory."
            "percentunit"
            pressure
          )
          (measure "Value #I" "CPU wait" "Share of the last 5 min some task waited for a CPU." "percentunit"
            pressure
          )
          (measure "Value #J" "Disk wait" "Share of the last 5 min some task waited for the disk."
            "percentunit"
            pressure
          )
        ]
      )
      (sheet "Heavy lock and slots per host"
        "The heavy lock lets one heavy build run per lane, and a host has one lane or more (sam.workLocks.heavyLanes, 1 on every host today). Held now (on any lane) and by which worker slots, the share of the last hour it was held, how many requests wait for it and how long the oldest has waited; then the host's worker slots by what they do."
        (grid 0 30 16 6)
        [
          (table "A" "max by (node) (node:heavy_lock_held)")
          (table "B" "max by (node) (node:heavy_lock_held:ratio1h)")
          (table "C" "max by (node) (node:heavy_lock_waiters)")
          (table "D" "max by (node) (node:heavy_lock_wait_seconds)")
          (table "H" "max by (node, slot) (node:heavy_lock_holder)")
          (table "E" ''label_replace(sum by (host) (factory_slots{${job},state="busy"}), "node", "$1", "host", "(.*)")'')
          (table "F" ''label_replace(sum by (host) (factory_slots{${job},state="stuck"}), "node", "$1", "host", "(.*)")'')
          (table "G" ''label_replace(sum by (host) (factory_slots{${job}}), "node", "$1", "host", "(.*)")'')
        ]
        (
          [ "node" ]
          ++ map (r: "Value #${r}") [
            "A"
          ]
          ++ [ "slot" ]
          ++ map (r: "Value #${r}") [
            "B"
            "C"
            "D"
            "E"
            "F"
            "G"
          ]
        )
        [
          (byName "node" [ (prop "displayName" "Host") ])
          (byName "host" [ (prop "custom.hidden" true) ])
          (byName "Value #H" [ (prop "custom.hidden" true) ])
          (byName "slot" [
            (prop "displayName" "Held by")
            (prop "description" "The worker slot that holds a lane: each slot with a lane's lock file open and no request waiting for one, a row per slot when two lanes are held. \"not known\" (one row) when more lanes are held than slots can be named: a build started on the host outside every slot, a holding slot that also has a request waiting, one slot holding two lanes, or a slot whose lock data is missing. \"free\" when the lock is free; \"no data\" when the host's lock is not exported.")
          ])
          (measure "Value #A" "Lock" "Whether a heavy build holds one of the host's lanes now." "none" [
            coloured
            (prop "mappings" [
              {
                type = "value";
                options = {
                  "0" = {
                    text = "free";
                    color = ink.primary;
                    index = 0;
                  };
                  "1" = {
                    text = "held";
                    color = status.near;
                    index = 1;
                  };
                };
              }
            ])
          ])
          (measure "Value #B" "Held, last hour" "Share of the last hour the lock was held." "percentunit"
            ratio
          )
          (measure "Value #C" "Waiting" "Requests blocked on the lock now." "none" [
            (prop "noValue" "none")
            (prop "decimals" 0)
          ])
          (measure "Value #D" "Oldest wait" "How long the oldest blocked request has waited." "s" [
            (prop "noValue" "none")
            (prop "decimals" 0)
          ])
          (measure "Value #E" "Slots busy" "Worker slots with a task." "none" [
            (prop "noValue" "no slots")
          ])
          (measure "Value #F" "Slots stuck" "Worker slots that hold work but run nothing." "none" (
            counted ++ [ (prop "noValue" "no slots") ]
          ))
          (measure "Value #G" "Slots" "All worker slots on the host." "none" [ (prop "noValue" "no slots") ])
        ]
      )
      (tile "GPU memory in use"
        "Memory in use on the graphics card that runs the local models, as a share of what it has. The local models stop loading when it is full."
        (grid 16 30 4 6)
        "percentunit"
        gpuShare
        {
          fieldConfig.defaults = {
            decimals = 0;
            thresholds = share;
          };
        }
      )
      (tile "GPU memory free" "Memory still free on the graphics card." (grid 20 30 4 6) "bytes"
        ''max(nvidia_smi_memory_total_bytes{job="nvidia-gpu"} - nvidia_smi_memory_used_bytes{job="nvidia-gpu"})''
        { }
      )
      (section "Where work is stuck and why" 36)
      (
        sheet "Work item states against their limits, with the reason"
          "One row per work item state, the most overdue first: how many items are in it, how many of them no worker holds, how many are a pull request with no closing issue, how long the oldest has waited, the state's limit, and why the items wait. The reason is worked out from free slots, worker claims, the heavy lock and deploy records; it is the likeliest cause for the state, not a reading of each item."
          (grid 0 37 24 9)
          [
            (table "A" "sum by (state) (factory_state_items{${mine}})")
            (table "B" "sum by (state) (factory_state_unassigned_items{${mine}})")
            (table "C" oldest)
            (table "D" limitVector)
            (table "E" load)
            (table "F" reasons)
            (table "G" "sum by (state) (factory_state_unlinked_items{${mine}})")
          ]
          (
            [ "state" ]
            ++ map (r: "Value #${r}") [
              "A"
              "B"
              "G"
              "C"
              "D"
              "E"
              "F"
            ]
          )
          [
            (byName "state" [
              (prop "displayName" "State")
              (prop "mappings" [
                {
                  type = "value";
                  options = lib.listToAttrs (
                    lib.imap0 (
                      i: s:
                      lib.nameValuePair s {
                        text = look.workItemNames.${s};
                        index = i;
                      }
                    ) states
                  );
                }
              ])
              (prop "links" [
                {
                  title = "Open this state";
                  url = "/d/factory-work-item?var-state=\${__value.raw}&\${repo:queryparam}";
                }
              ])
            ])
            (measure "Value #A" "Items" "Items in the state now." "none" [ ])
            (measure "Value #B" "No worker" "Of those, items no worker slot holds." "none" [
              (prop "custom.width" 110)
              (prop "noValue" "not counted")
            ])
            (measure "Value #G" "No issue"
              "Of those, pull requests with no closing issue (unlinked): nothing on an issue tracks them."
              "none"
              [
                (prop "custom.width" 110)
                (prop "noValue" "not counted")
              ]
            )
            (measure "Value #C" "Oldest" "How long the oldest item has been in the state." "s" [
              (prop "custom.width" 110)
              (prop "decimals" 0)
            ])
            (measure "Value #D" "Limit" "The longest an item should stay in the state." "s" [
              (prop "custom.width" 110)
              (prop "decimals" 0)
            ])
            (measure "Value #E" "Against limit" "The oldest wait as a share of the limit. Red past 100 %."
              "percentunit"
              ratio
            )
            (measure "Value #F" "Why it waits" "The likeliest reason items in this state are waiting now."
              "none"
              [
                (prop "custom.align" "left")
                (prop "mappings" [
                  {
                    type = "special";
                    options = {
                      match = "null";
                      result = {
                        text = "nothing waits";
                        color = ink.dim;
                        index = 0;
                      };
                    };
                  }
                  {
                    type = "value";
                    options = lib.mapAttrs (_: text: { inherit text; }) reasonText;
                  }
                ])
                (prop "custom.minWidth" 520)
              ]
            )
          ]
        // {
          options = {
            showHeader = true;
            cellHeight = "sm";
            footer.show = false;
            sortBy = [
              {
                displayName = "Against limit";
                desc = true;
              }
            ];
          };
        }
      )
      (lib.recursiveUpdate
        (sheet "Why items are on hold"
          "The items of the On hold row above, per reason: the issue's class label (epic, question, needs-owner, blocked, tracking), else the newest Held, Unparsed or Blocked-by line among the owner's last comments, which may be an earlier hold's. No reason recorded is a defect (docs/factory-states.md). A held issue with an open pull request counts in that pull request's state, not here; a stop label on a pull request is not read. Empty when nothing is on hold, or when the repository's issues or pull requests were not read whole; Items on hold beside it tells the two apart."
          (grid 0 46 16 7)
          [ (table "A" "sum by (reason) (factory_hold_items{${mine}}) > 0") ]
          [
            "reason"
            "Value"
          ]
          [
            (byName "reason" [
              (prop "displayName" "Why it is on hold")
              (prop "custom.align" "left")
              (prop "mappings" [
                {
                  type = "value";
                  options = lib.mapAttrs (_: text: { inherit text; }) holdText;
                }
              ])
            ])
            (measure "Value" "Items" "Issues on hold for this reason." "none" [
              (prop "custom.width" 110)
            ])
          ]
        )
        {
          fieldConfig.defaults.noValue = "nothing on hold, or the issue read failed";
        }
      )
      (tile "Items on hold"
        "Items on hold, summed over every reason and the selected repositories; it equals the On hold row above. 0 means nothing is on hold; no value means no selected repository was read whole, so the reasons beside it are unknown. A repository whose read failed is left out of the sum."
        (grid 16 46 8 7)
        "none"
        "sum(factory_hold_items{${mine}})"
        { fieldConfig.defaults.noValue = "issue read failed or cut"; }
      )
      (section "Queue ages" 53)
      {
        type = "bargauge";
        title = "Oldest item in each state";
        description = "How long the oldest item has been in each work item state. The limits differ per state, so the bars are not coloured; the table above holds each against its own limit.";
        datasource = prom;
        gridPos = grid 0 54 12 8;
        targets = [ (instant "A" oldest "{{state}}") ];
        fieldConfig = {
          defaults = {
            unit = "s";
            decimals = 0;
            min = 0;
            noValue = "no data";
            color = {
              mode = "fixed";
              fixedColor = ink.accent;
            };
            mappings = [ empty ];
          };
          overrides = map (s: byName s [ (prop "displayName" look.workItemNames.${s}) ]) states;
        };
        options = {
          orientation = "horizontal";
          displayMode = "basic";
          valueMode = "text";
          showUnfilled = false;
          namePlacement = "left";
          minVizHeight = 14;
          maxVizHeight = 22;
          sizing = "manual";
          reduceOptions = {
            calcs = [ "lastNotNull" ];
            fields = "";
            values = false;
          };
        };
      }
    ]
    ++
      lib.imap0
        (
          i: t:
          tile t.title t.description (grid (12 + lib.mod i 2 * 6) (54 + i / 2 * 4) 6 4) "s" t.expr {
            fieldConfig.defaults.decimals = 0;
          }
        )
        [
          {
            title = "Opened to merged, median";
            description = "Half of the changes merged in the last 7 days took at most this long from their pull request being opened to the merge.";
            expr = toMerge "0.5";
          }
          {
            title = "Opened to merged, 9 in 10";
            description = "Nine in ten of the changes merged in the last 7 days took at most this long from their pull request being opened to the merge.";
            expr = toMerge "0.9";
          }
          {
            title = "Merged to live, median";
            description = "Half of the changes merged in the last 7 days and read live took at most this long from the merge to their first live reading.";
            expr = toLive "0.5";
          }
          {
            title = "Merged to live, 9 in 10";
            description = "Nine in ten of the changes merged in the last 7 days and read live took at most this long from the merge to their first live reading.";
            expr = toLive "0.9";
          }
        ]
  );
}
