{ lib }:
let
  look = import ./factory-look.nix;
  inherit (look) ink status prom;

  job = ''job="node-exporter"'';
  mine = ''${job},repo=~"$repo"'';
  awaiting = "factory_pr_awaiting_live_timestamp_seconds{${mine}}";
  deployed = "factory_pr_deployed_timestamp_seconds{${mine}}";
  verified = "(max by (repo, pr) (factory_pr_verified_live_timestamp_seconds{${mine}}) > time() - 86400)";
  merged = "factory_pr_merged_timestamp_seconds{${mine}}";
  opened = "factory_pr_opened_timestamp_seconds{${mine}}";
  liveCount = "(count(${verified}) or vector(0))";
  mergeToLive = "quantile(0.5, ${verified} - on (repo, pr) ${merged})";
  stay =
    state:
    ''histogram_quantile(0.5, sum by (le) (increase(factory_state_dwell_seconds_bucket{${mine},state="${state}"}[24h])))'';
  undeployed = "(${awaiting} unless on (repo, pr, host) ${deployed})";
  unread = "(${awaiting} and on (repo, pr, host) ${deployed})";
  fresh = "(time() - max(factory_outcomes_last_run_timestamp_seconds{${job}}) < 1200)";
  zeroWhenFresh = expr: "((${expr}) or vector(0)) and on () ${fresh}";

  card = {
    width = 200;
    gapX = 44;
    gapY = 36;
    head = 62;
    line = 18;
    foot = 10;
    top = 30;
  };
  heightOf = rows: card.head + rows * card.line + card.foot;

  minutes =
    limit:
    let
      m = builtins.match "([0-9]+) (min|h|days?)" limit;
      n = lib.toInt (lib.head m);
      unit = lib.last m;
    in
    if m == null then
      null
    else if unit == "min" then
      n
    else if unit == "h" then
      n * 60
    else
      n * 1440;

  right = {
    x = 1;
    y = 0;
  };
  left = {
    x = -1;
    y = 0;
  };
  top = {
    x = 0;
    y = 1;
  };
  bottom = {
    x = 0;
    y = -1;
  };
  corner = x: y: { inherit x y; };

  main = state: from: at: {
    inherit state from at;
    detour = false;
  };
  detour = state: from: at: {
    inherit state from at;
    detour = true;
  };

  measured = label: field: { inherit label field; };
  unmeasured = label: {
    inherit label;
    fixed = "not measured";
  };

  machines = {
    work-item = {
      title = "Work item";
      line = "A work item is an issue and the change that closes it. It moves left to right; the lower row holds the detours.";
      columns = 7;
      rows = 5;
      dive = state: "/d/factory-work-item?var-state=${state}&\${repo:queryparam}";
      targets = [
        {
          expr = "sum by (state) (factory_state_items{${mine}})";
          legend = "{{state}} items";
        }
        {
          expr = "sum by (state) (factory_state_items{${mine}}) - sum by (state) (factory_state_unassigned_items{${mine}})";
          legend = "{{state}} assigned";
        }
        {
          expr = "max by (state) (factory_state_oldest_seconds{${mine}})";
          legend = "{{state}} oldest";
        }
        {
          expr = "max by (state) (factory_state_oldest_seconds{${mine}}) / on (state) (${limitVector "work-item"})";
          legend = "{{state}} load";
        }
        {
          expr = "round(sum by (state) (increase(factory_state_dwell_seconds_count{${mine}}[24h])))";
          legend = "{{state}} left";
        }
        {
          expr = "histogram_quantile(0.5, sum by (state, le) (increase(factory_state_dwell_seconds_bucket{${mine}}[24h])))";
          legend = "{{state}} median";
        }
        {
          expr = ''sum(factory_issues{${mine},state="unlabelled"})'';
          legend = "untriaged items";
        }
        {
          expr = liveCount;
          legend = "completed items";
        }
      ];
      nodes =
        let
          flow = state: [
            (measured "Oldest" "${state} oldest")
            {
              label = "Limit";
              limit = true;
            }
            (measured "Left in 24 h" "${state} left")
            (measured "Median stay" "${state} median")
          ];
          live = state: {
            count = "${state} items";
            status = "${state} load";
            rows = flow state ++ [
              {
                label = "Assigned";
                field = "${state} assigned";
                total = "${state} items";
              }
            ];
          };
        in
        [
          {
            state = "untriaged";
            col = 0;
            row = 0;
            title = "New, not sorted";
            limit = "60 min";
            count = "untriaged items";
            rows = [
              (unmeasured "Oldest")
              {
                label = "Limit";
                limit = true;
              }
            ];
            to = [
              (main "ready" right left)
              (detour "hold" (corner 1 (-1)) (corner (-1) 1))
            ];
          }
          (
            live "ready"
            // {
              state = "ready";
              col = 1;
              row = 0;
              title = "Ready for a worker";
              limit = "15 min";
              to = [ (main "running" right left) ];
            }
          )
          (
            live "running"
            // {
              state = "running";
              col = 2;
              row = 0;
              title = "Being built";
              limit = "75 min";
              to = [
                (main "review" right left)
                (detour "hold" (corner (-1) (-1)) (corner 1 1))
              ];
            }
          )
          (
            live "review"
            // {
              state = "review";
              col = 3;
              row = 0;
              title = "Waiting for review";
              limit = "45 min";
              to = [
                (main "mergeable" right left)
                (detour "fix" (corner (-0.4) (-1)) (corner (-0.4) 1))
              ];
            }
          )
          (
            live "mergeable"
            // {
              state = "mergeable";
              col = 4;
              row = 0;
              title = "Approved to merge";
              limit = "30 min";
              to = [
                (main "merged_not_live" right left)
                (detour "fix" (corner (-1) (-1)) (corner 1 1))
              ];
            }
          )
          (
            live "merged_not_live"
            // {
              state = "merged_not_live";
              col = 5;
              row = 0;
              title = "Merged, not yet live";
              limit = "90 min";
              to = [ (main "completed" right left) ];
            }
          )
          {
            state = "completed";
            col = 6;
            row = 0;
            title = "Done";
            limit = "none";
            count = "completed items";
            caption = "live in 24 h";
            rows = [
              {
                label = "Counted";
                fixed = "deploy repo only";
              }
              {
                label = "Limit";
                limit = true;
              }
            ];
          }
          {
            state = "dropped";
            col = 0;
            row = 1;
            title = "Dropped";
            limit = "none";
          }
          (
            live "hold"
            // {
              state = "hold";
              col = 1;
              row = 1;
              title = "On hold";
              limit = "7 days";
              rows = flow "hold";
              to = [
                (detour "ready" top bottom)
                (detour "dropped" left right)
              ];
            }
          )
          {
            state = "unlinked";
            col = 2;
            row = 1;
            title = "Change with no issue";
            limit = "15 min";
            to = [ (detour "review" (corner 1 1) (corner (-1) (-1))) ];
          }
          (
            live "fix"
            // {
              state = "fix";
              col = 3;
              row = 1;
              title = "Needs a fix";
              limit = "60 min";
              to = [ (detour "review" (corner 0.4 1) (corner 0.4 (-1))) ];
            }
          )
        ];
      legend = {
        col = 4;
        row = 1;
      };
    };

    slot = {
      title = "Worker slot";
      line = "A slot is one isolated worker that builds, fixes or reviews one item at a time.";
      columns = 4;
      rows = 2;
      dive = _: "/d/dark-factory";
      targets = [
        {
          expr = "sum by (state) (factory_slots{${job}})";
          legend = "{{state}} slots";
        }
        {
          expr = ''sum(factory_slots{${job},state="stuck"})'';
          legend = "stuck alarm";
        }
      ];
      nodes = [
        {
          state = "free";
          col = 1;
          row = 0;
          title = "Free";
          limit = "15 min";
          to = [
            (main "working" right left)
            (detour "off" (corner (-1) 0.4) (corner 1 0.4))
          ];
          count = "free slots";
          rows = [
            (unmeasured "Longest")
            {
              label = "Limit";
              limit = true;
            }
          ];
        }
        {
          state = "working";
          col = 2;
          row = 0;
          title = "Working";
          limit = "90 min";
          to = [
            (main "exiting" bottom top)
            (detour "dead" right left)
          ];
          count = "busy slots";
          rows = [
            (unmeasured "Longest")
            {
              label = "Limit";
              limit = true;
            }
          ];
        }
        {
          state = "exiting";
          col = 2;
          row = 1;
          title = "Finishing";
          limit = "15 min";
          to = [
            (main "closing" left right)
          ];
        }
        {
          state = "off";
          col = 0;
          row = 0;
          title = "Host off";
          limit = "15 min";
          to = [
            (detour "free" (corner 1 (-0.4)) (corner (-1) (-0.4)))
          ];
        }
        {
          state = "dead";
          col = 3;
          row = 0;
          title = "Lost its session";
          limit = "90 min";
        }
        {
          state = "closing";
          col = 1;
          row = 1;
          title = "Cleaning up";
          limit = "33 min";
          to = [
            (main "free" top bottom)
            (detour "stuck" left right)
          ];
        }
        {
          state = "stuck";
          col = 0;
          row = 1;
          title = "Stuck";
          limit = "30 min";
          count = "stuck slots";
          status = "stuck alarm";
          rows = [
            (unmeasured "Longest")
            {
              label = "Limit";
              limit = true;
            }
          ];
        }
      ];
    };

    delivery = {
      title = "Delivery";
      line = "A delivery is one merged change on one host, followed until a check as a user would see it passes.";
      columns = 4;
      rows = 2;
      dive = _: "/d/dark-factory";
      targets = [
        {
          expr = zeroWhenFresh "count(${undeployed})";
          legend = "merged items";
        }
        {
          expr = "time() - min(${undeployed})";
          legend = "merged oldest";
        }
        {
          expr = "((time() - min(${undeployed})) / ${toString (90 * 60)}) or on () (vector(0) and on () ${fresh})";
          legend = "merged load";
        }
        {
          expr = zeroWhenFresh "count(${unread})";
          legend = "deployed items";
        }
        {
          expr = "time() - min(${unread})";
          legend = "deployed oldest";
        }
        {
          expr = "((time() - min(${unread})) / ${toString (90 * 60)}) or on () (vector(0) and on () ${fresh})";
          legend = "deployed load";
        }
        {
          expr = liveCount;
          legend = "live items";
        }
        {
          expr = mergeToLive;
          legend = "live median";
        }
      ];
      nodes = [
        {
          state = "merged";
          col = 0;
          row = 0;
          title = "Waiting for deploy";
          limit = "90 min";
          count = "merged items";
          status = "merged load";
          rows = [
            (measured "Oldest" "merged oldest")
            {
              label = "Limit";
              limit = true;
            }
          ];
          to = [
            (main "deployed" right left)
            (detour "deploy_failed" bottom top)
            (detour "staged" (corner 1 (-1)) (corner (-1) 1))
          ];
        }
        {
          state = "deployed";
          col = 1;
          row = 0;
          title = "Deployed, not checked";
          limit = "90 min";
          count = "deployed items";
          status = "deployed load";
          rows = [
            (measured "Oldest" "deployed oldest")
            {
              label = "Limit";
              limit = true;
            }
          ];
          to = [
            (main "live" right left)
            (detour "failed_live" (corner 1 (-1)) (corner (-1) 1))
          ];
        }
        {
          state = "live";
          col = 2;
          row = 0;
          title = "Live";
          limit = "none";
          count = "live items";
          caption = "in 24 h";
          rows = [
            (measured "Merge to live" "live median")
            {
              label = "Limit";
              limit = true;
            }
          ];
        }
        {
          state = "deploy_failed";
          col = 0;
          row = 1;
          title = "Deploy failed";
          limit = "none";
          to = [ (detour "staged" right left) ];
        }
        {
          state = "staged";
          col = 1;
          row = 1;
          title = "Waiting for a reboot";
          limit = "2 h";
          to = [ (detour "deployed" top bottom) ];
        }
        {
          state = "failed_live";
          col = 2;
          row = 1;
          title = "Failed its live check";
          limit = "60 min";
          to = [
            (detour "live" top bottom)
            (detour "reverted" right left)
          ];
        }
        {
          state = "reverted";
          col = 3;
          row = 1;
          title = "Reverted";
          limit = "none";
        }
      ];
    };

    improvement = {
      title = "Improvement";
      line = "An improvement is a change to the factory itself: measured before, changed, measured again, then kept or reverted.";
      columns = 4;
      rows = 2;
      dive = _: "/d/dark-factory";
      targets = [ ];
      nodes = [
        {
          state = "filed";
          col = 0;
          row = 0;
          title = "Proposed";
          limit = "24 h";
          to = [
            (main "released" right left)
            (detour "dropped" bottom top)
            (detour "held" (corner 1 (-1)) (corner (-1) 1))
          ];
        }
        {
          state = "released";
          col = 1;
          row = 0;
          title = "In work";
          limit = "none";
          to = [
            (main "delivered" right left)
            (detour "held" (corner (-0.4) (-1)) (corner (-0.4) 1))
          ];
        }
        {
          state = "delivered";
          col = 2;
          row = 0;
          title = "Awaiting its reading";
          limit = "24 h";
          to = [
            (main "kept" right left)
            (detour "reverting" bottom top)
          ];
        }
        {
          state = "kept";
          col = 3;
          row = 0;
          title = "Kept";
          limit = "none";
        }
        {
          state = "dropped";
          col = 0;
          row = 1;
          title = "Dropped";
          limit = "none";
        }
        {
          state = "held";
          col = 1;
          row = 1;
          title = "On hold";
          limit = "none";
          to = [
            (detour "released" (corner 0.4 1) (corner 0.4 (-1)))
            (detour "dropped" left right)
          ];
        }
        {
          state = "reverting";
          col = 2;
          row = 1;
          title = "Being reverted";
          limit = "24 h";
          to = [ (detour "reverted" right left) ];
        }
        {
          state = "reverted";
          col = 3;
          row = 1;
          title = "Reverted";
          limit = "none";
        }
      ];
    };
  };

  limitVector =
    machine:
    lib.concatMapStringsSep " or " (
      n: ''label_replace(vector(${toString (minutes n.limit * 60)}), "state", "${n.state}", "", "")''
    ) (lib.filter (n: n ? status && minutes n.limit != null) machines.${machine}.nodes);

  place = left: top: width: height: {
    constraint = {
      horizontal = "left";
      vertical = "top";
    };
    placement = {
      inherit
        left
        top
        width
        height
        ;
      rotation = 0;
    };
  };
  plain = {
    background.color.fixed = "transparent";
    border = {
      color.fixed = "transparent";
      width = 0;
    };
  };
  text =
    name: at: size: colour: align: content:
    plain
    // at
    // {
      inherit name;
      type = "text";
      config = {
        text = content;
        inherit size align;
        valign = "middle";
        color.fixed = colour;
      };
    };
  fixed = value: {
    mode = "fixed";
    fixed = value;
  };
  bound = field: fallback: {
    mode = "field";
    inherit field;
    fixed = fallback;
  };
  block =
    name: at: fill: line: radius:
    at
    // {
      inherit name;
      type = "rectangle";
      config = {
        text = fixed "";
        align = "center";
        valign = "middle";
        color.fixed = "transparent";
      };
      background.color = fill;
      border = {
        color.fixed = line;
        width = if line == "transparent" then 0 else 1;
        inherit radius;
      };
    };

  nodeElements =
    key: m: n:
    let
      id = "${key}/${n.state}";
      height = heightOf m.rows;
      x = n.col * (card.width + card.gapX);
      y = card.top + n.row * (height + card.gapY);
      live = n ? count;
      inner = card.width - 28;
      rowAt = i: y + card.head + i * card.line;
      rows =
        n.rows or [
          {
            label = "Limit";
            limit = true;
          }
        ];
    in
    [
      (block "${id} card" (place x y card.width height) {
        fixed = if live then ink.card else "transparent";
      } ink.hairline 6)
    ]
    ++ lib.optional live (
      block "${id} stripe" (place x y 4 height) (
        {
          fixed = status.empty;
        }
        // lib.optionalAttrs (n ? status) { field = n.status; }
      ) "transparent" 2
    )
    ++ [
      (text "${id} title" (place (x + 14) (y + 8) inner 20) 13 (
        if live then ink.primary else ink.secondary
      ) "left" (fixed n.title))
    ]
    ++ (
      if live then
        [
          (text "${id} count" (place (x + 14) (y + 28) inner 32) 24 ink.primary "left" (
            bound n.count "no data"
          ))
          (
            if n ? status then
              text "${id} status" (place (x + 84) (y + 36) (inner - 70) 18) 11 ink.secondary "right" (
                bound n.status " "
              )
            else
              text "${id} caption" (place (x + 84) (y + 36) (inner - 70) 18) 11 ink.secondary "right" (
                fixed (n.caption or "now")
              )
          )
        ]
      else
        [
          (text "${id} count" (place (x + 14) (y + 32) inner 20) 12 ink.dim "left" (fixed "not measured"))
        ]
    )
    ++ lib.concatLists (
      lib.imap0 (
        i: r:
        let
          suffix = if r.limit or false then "limit" else "row ${toString i}";
          value =
            if r.limit or false then
              fixed n.limit
            else if r ? field then
              bound r.field "none"
            else
              fixed r.fixed;
          quiet = !(r ? field) && !(r.limit or false);
        in
        [
          (text "${id} label ${toString i}" (place (x + 14) (rowAt i) 76 card.line) 11 ink.secondary "left" (
            fixed r.label
          ))
        ]
        ++ (
          if r ? total then
            [
              (text "${id} ${suffix}" (place (x + 80) (rowAt i) 52 card.line) 11 ink.primary "right" (
                bound r.field "unknown"
              ))
              (text "${id} ${suffix} of" (place (x + 132) (rowAt i) 18 card.line) 11 ink.secondary "center" (
                fixed "of"
              ))
              (text "${id} ${suffix} total" (place (x + 150) (rowAt i) (
                inner - 136
              ) card.line) 11 ink.primary "right" (bound r.total "unknown"))
            ]
          else
            [
              (text "${id} ${suffix}" (place (x + 80) (rowAt i) (inner - 66) card.line) 11 (
                if quiet then
                  ink.dim
                else if live then
                  ink.primary
                else
                  ink.secondary
              ) "right" value)
            ]
        )
      ) rows
    )
    ++ [
      (
        block id (place x y card.width height) { fixed = "transparent"; } "transparent" 6
        // {
          links = [
            {
              title = "Open the page behind ${n.title} (${n.state})";
              url = m.dive n.state;
              oneClick = true;
            }
          ];
          connections = map (e: {
            source = e.from;
            target = e.at;
            targetName = "${key}/${e.state}";
            path = "straight";
            color.fixed = if e.detour then ink.detour else ink.arrow;
            size = {
              fixed = if e.detour then 1 else 2;
              min = 1;
              max = 10;
            };
            lineStyle.style = if e.detour then "dashed" else "solid";
          }) (n.to or [ ]);
        }
      )
    ];

  legendElements =
    key: m:
    let
      height = heightOf m.rows;
      x = m.legend.col * (card.width + card.gapX);
      y = card.top + m.legend.row * (height + card.gapY) + 8;
      entry =
        i: colour: words:
        let
          column = lib.mod i 2;
          line = i / 2;
          ex = x + column * 300;
          ey = y + 26 + line * 22;
        in
        [
          (block "${key} legend swatch ${toString i}" (place ex (ey + 4) 4 14) {
            fixed = colour;
          } "transparent" 2)
          (text "${key} legend ${toString i}" (place (ex + 14) ey 270 22) 11 ink.secondary "left" (
            fixed words
          ))
        ];
    in
    [
      (text "${key} legend title" (place x y 600 20) 11 ink.dim "left" (fixed "HOW TO READ A CARD"))
    ]
    ++ lib.concatLists (
      lib.imap0 (i: e: entry i e.colour e.words) [
        {
          colour = status.ok;
          words = "Oldest item is within the limit";
        }
        {
          colour = status.empty;
          words = "Empty, or no limit is measured";
        }
        {
          colour = status.near;
          words = "Oldest item has used 80 % of the limit";
        }
        {
          colour = ink.hairline;
          words = "Outline only: not measured yet";
        }
        {
          colour = status.over;
          words = "Oldest item is over the limit";
        }
        {
          colour = ink.detour;
          words = "Dashed arrow: a detour or a way back";
        }
      ]
    );

  canvas =
    key: grid:
    let
      m = machines.${key};
      width = m.columns * card.width + (m.columns - 1) * card.gapX;
    in
    {
      type = "canvas";
      title = "";
      description = m.line;
      datasource = prom;
      gridPos = grid;
      targets = lib.imap0 (i: t: {
        datasource = prom;
        refId = "Q${toString i}";
        inherit (t) expr;
        legendFormat = t.legend;
        instant = true;
        range = false;
      }) m.targets;
      fieldConfig = {
        defaults = {
          color.mode = "thresholds";
          thresholds = {
            mode = "absolute";
            steps = [
              {
                color = ink.primary;
                value = null;
              }
            ];
          };
        };
        overrides = [
          {
            matcher = {
              id = "byRegexp";
              options = "/ (items|slots|left|assigned)$/";
            };
            properties = [
              {
                id = "decimals";
                value = 0;
              }
            ];
          }
          {
            matcher = {
              id = "byRegexp";
              options = "/ (oldest|median)$/";
            };
            properties = [
              {
                id = "unit";
                value = "s";
              }
              {
                id = "decimals";
                value = 1;
              }
              {
                id = "mappings";
                value = [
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
              }
            ];
          }
          {
            matcher = {
              id = "byRegexp";
              options = "/ load$/";
            };
            properties = [
              {
                id = "mappings";
                value = look.loadMappings;
              }
            ];
          }
          {
            matcher = {
              id = "byName";
              options = "stuck alarm";
            };
            properties = [
              {
                id = "mappings";
                value = [
                  {
                    type = "value";
                    options."0" = {
                      text = "none stuck";
                      color = status.empty;
                      index = 0;
                    };
                  }
                  {
                    type = "range";
                    options = {
                      from = 1;
                      to = null;
                      result = {
                        text = "needs a reset";
                        color = status.over;
                        index = 1;
                      };
                    };
                  }
                ];
              }
            ];
          }
        ];
      };
      options = {
        inlineEditing = false;
        showAdvancedTypes = false;
        panZoom = true;
        zoomToContent = true;
        tooltip = {
          mode = "none";
          disableForOneClick = true;
        };
        root = {
          name = key;
          type = "frame";
          background.color.fixed = "transparent";
          border.color.fixed = "transparent";
          constraint = {
            horizontal = "left";
            vertical = "top";
          };
          placement = {
            left = 0;
            top = 0;
            inherit width;
            height = card.top + 2 * heightOf m.rows + card.gapY;
          };
          elements = [
            (text "${key} name" (place 0 0 130 22) 15 ink.primary "left" (fixed m.title))
            (text "${key} line" (place 130 1 (width - 130) 22) 12 ink.secondary "left" (fixed m.line))
          ]
          ++ lib.concatMap (nodeElements key m) m.nodes
          ++ lib.optionals (m ? legend) (legendElements key m);
        };
      };
    };

  tile =
    title: description: grid: unit: expr: extra:
    lib.recursiveUpdate {
      type = "stat";
      title = "";
      inherit description;
      datasource = prom;
      gridPos = grid;
      targets = [
        {
          datasource = prom;
          refId = "A";
          inherit expr;
          instant = true;
          range = false;
        }
      ];
      fieldConfig = {
        defaults = {
          inherit unit;
          displayName = title;
          noValue = "no data";
          color.mode = "thresholds";
          thresholds = {
            mode = "absolute";
            steps = [
              {
                color = ink.primary;
                value = null;
              }
            ];
          };
        };
        overrides = [ ];
      };
      options = {
        colorMode = "value";
        graphMode = "none";
        justifyMode = "center";
        orientation = "horizontal";
        textMode = "value_and_name";
        text = {
          titleSize = 13;
          valueSize = 26;
        };
        reduceOptions = {
          calcs = [ "lastNotNull" ];
          fields = "";
          values = false;
        };
      };
    } extra;

  grid = x: y: w: h: {
    inherit
      x
      y
      w
      h
      ;
  };
  alarm = steps: { fieldConfig.defaults.thresholds.steps = steps; };
  step = color: value: { inherit color value; };

  overLimit = lib.concatStringsSep " or " [
    "(max by (state) (factory_state_oldest_seconds{${mine}}) / on (state) (${limitVector "work-item"}) > 1)"
  ];
  problems = "(count(${overLimit}) or vector(0)) + (sum(factory_slots{${job},state=\"stuck\"}) or vector(0))";

  byName = name: properties: {
    matcher = {
      id = "byName";
      options = name;
    };
    inherit properties;
  };
  prop = id: value: { inherit id value; };
  perRepo = refId: expr: {
    datasource = prom;
    inherit refId expr;
    format = "table";
    instant = true;
    range = false;
  };
  everyRepo = "0 * count by (repo) (factory_state_items{${mine}})";
  projectStates = map (
    s: lib.findFirst (n: n.state == s) null machines.work-item.nodes
  ) look.workItemOrder;
  projectLink = n: {
    title = "Open ${n.title} for \${__data.fields.repo}";
    url = "/d/factory-work-item?var-state=${n.state}&var-repo=\${__data.fields.repo}";
  };
  projectColumns = [
    {
      field = "Value #NEW";
      expr = ''sum by (repo) (factory_issues{${mine},state="unlabelled"})'';
      properties = [
        (prop "displayName" "New")
        (prop "description" "New, not sorted: open issues with no label. No age is measured yet.")
        (prop "links" [
          {
            title = "Open New, not sorted for \${__data.fields.repo}";
            url = "/d/factory-work-item?var-state=untriaged&var-repo=\${__data.fields.repo}";
          }
        ])
      ];
    }
  ]
  ++ lib.concatMap (
    n:
    let
      short = look.workItemShort.${n.state};
      seconds = minutes n.limit * 60;
    in
    [
      {
        field = "Value #${n.state}";
        expr = ''sum by (repo) (factory_state_items{${mine},state="${n.state}"})'';
        properties = [
          (prop "displayName" short)
          (prop "description" "${n.title}: items in this state now.")
          (prop "links" [ (projectLink n) ])
        ];
      }
      {
        field = "Value #${n.state}_oldest";
        expr = ''max by (repo) (factory_state_oldest_seconds{${mine},state="${n.state}"})'';
        properties = [
          (prop "displayName" "${short} oldest")
          (prop "description" "${n.title}: how long the oldest item has waited. Limit ${n.limit}; amber at 80 % of it, red past it.")
          (prop "unit" "s")
          (prop "decimals" 0)
          (prop "custom.cellOptions" { type = "color-text"; })
          (prop "thresholds" {
            mode = "absolute";
            steps = [
              (step status.ok null)
              (step status.near (seconds * 4 / 5))
              (step status.over seconds)
            ];
          })
          (prop "mappings" [
            {
              type = "value";
              options."0" = {
                text = "none";
                color = status.empty;
                index = 0;
              };
            }
          ])
          (prop "links" [ (projectLink n) ])
        ];
      }
    ]
  ) projectStates
  ++ [
    {
      field = "Value #MERGED";
      expr = "count by (repo) (${merged} > time() - 86400) or ${everyRepo}";
      properties = [
        (prop "displayName" "Merged, 24 h")
        (prop "description" "Changes merged in the last 24 hours.")
      ];
    }
    {
      field = "Value #LIVE";
      expr = "count by (repo) (${verified}) or 0 * count by (repo) (factory_pr_verified_live_timestamp_seconds{${mine}} or ${awaiting})";
      properties = [
        (prop "displayName" "Live, 24 h")
        (prop "description" "Merged changes that passed a check on a host in the last 24 hours. Only the repository the hosts deploy from is followed to live; the others are done at merge.")
        (prop "mappings" [
          {
            type = "special";
            options = {
              match = "null";
              result = {
                text = "not followed";
                color = ink.dim;
                index = 0;
              };
            };
          }
        ])
      ];
    }
    {
      field = "Value #PIN";
      expr = "max by (repo) (factory_pin_behind_seconds{${mine}})";
      properties = [
        (prop "displayName" "Not pinned for")
        (prop "description" "Age of the oldest merged change that the deploy repository does not pin yet, so it reaches no host. Limit 3 days. Empty for the deploy repository itself.")
        (prop "unit" "s")
        (prop "decimals" 0)
        (prop "custom.cellOptions" { type = "color-text"; })
        (prop "thresholds" {
          mode = "absolute";
          steps = [
            (step status.ok null)
            (step status.near (3 * 86400 * 4 / 5))
            (step status.over (3 * 86400))
          ];
        })
        (prop "mappings" [
          {
            type = "value";
            options."0" = {
              text = "pinned";
              color = status.empty;
              index = 0;
            };
          }
          {
            type = "special";
            options = {
              match = "null";
              result = {
                text = "deploys itself";
                color = ink.dim;
                index = 1;
              };
            };
          }
        ])
      ];
    }
  ];
  byProject = {
    type = "table";
    title = "By project";
    description = "One row per repository: how many work items are in each state now and how long the oldest has waited, coloured by the state's limit. Select a number to open that state for that repository.";
    datasource = prom;
    gridPos = grid 0 12 24 8;
    targets = map (c: perRepo (lib.removePrefix "Value #" c.field) c.expr) projectColumns;
    transformations = [
      { id = "merge"; }
      {
        id = "sortBy";
        options.sort = [ { field = "repo"; } ];
      }
      {
        id = "organize";
        options = {
          excludeByName.Time = true;
          indexByName = lib.listToAttrs (
            lib.imap0 (i: f: lib.nameValuePair f i) ([ "repo" ] ++ map (c: c.field) projectColumns)
          );
        };
      }
    ];
    fieldConfig = {
      defaults = {
        unit = "none";
        noValue = "no data";
        color.mode = "thresholds";
        thresholds = {
          mode = "absolute";
          steps = [ (step ink.primary null) ];
        };
        custom = {
          align = "auto";
          cellOptions.type = "auto";
        };
      };
      overrides = [
        (byName "repo" [
          (prop "displayName" "Project")
          (prop "custom.minWidth" 130)
          (prop "links" [
            {
              title = "Show only \${__value.raw} on this page";
              url = "/d/factory-map?var-repo=\${__value.raw}";
            }
          ])
        ])
      ]
      ++ map (c: byName c.field c.properties) projectColumns;
    };
    options = {
      showHeader = true;
      cellHeight = "sm";
      footer.show = false;
    };
  };

  verdictMappings = [
    {
      type = "value";
      options."-1" = {
        text = "Scale down";
        color = status.over;
        index = 0;
      };
    }
    {
      type = "value";
      options."0" = {
        text = "Hold";
        color = ink.primary;
        index = 1;
      };
    }
    {
      type = "value";
      options."1" = {
        text = "Scale up";
        color = status.ok;
        index = 2;
      };
    }
  ];
  hostInput = input: ''max by (node) (factory:host_scale_input{input="${input}"})'';
  capacityColumns = [
    {
      field = "Value #CONF";
      expr = "max by (node) (factory_host_slots_configured)";
      properties = [
        (prop "displayName" "Slots configured")
        (prop "description" "Worker slots this host is set up to run.")
        (prop "decimals" 0)
      ];
    }
    {
      field = "Value #CAP";
      expr = "max by (node) (factory_host_slot_capacity)";
      properties = [
        (prop "displayName" "Capacity now")
        (prop "description" "Worker slots this host could carry now: its memory and cores less the p95 of its own services, divided by the cost of one slot (its 24 h peak memory, its p95 cores), whichever is smaller.")
        (prop "decimals" 0)
      ];
    }
    {
      field = "Value #HEAD";
      expr = "max by (node) (factory_host_slot_headroom)";
      properties = [
        (prop "displayName" "Headroom")
        (prop "description" "Capacity now minus slots configured. Below zero, the host runs more slots than it can carry.")
        (prop "decimals" 0)
        (prop "custom.cellOptions" { type = "color-text"; })
        (prop "thresholds" {
          mode = "absolute";
          steps = [
            (step status.over null)
            (step ink.primary 0)
          ];
        })
      ];
    }
    {
      field = "Value #VERDICT";
      expr = "max by (node, resource) (factory:host_scale_verdict)";
      properties = [
        (prop "displayName" "Verdict")
        (prop "description" "What this host's readings say: add slots, keep them, or remove some.")
        (prop "mappings" verdictMappings)
        (prop "custom.cellOptions" { type = "color-text"; })
      ];
    }
    {
      field = "Value #PSI";
      expr = hostInput "psi_memory_some";
      properties = [
        (prop "displayName" "PSI memory some")
        (prop "description" "Share of time at least one task on this host waited for memory.")
        (prop "unit" "percentunit")
      ];
    }
    {
      field = "Value #PSIFULL";
      expr = hostInput "psi_memory_full_10m";
      properties = [
        (prop "displayName" "PSI memory full 10 min")
        (prop "description" "Share of the last 10 minutes in which every task on this host waited for memory.")
        (prop "unit" "percentunit")
      ];
    }
    {
      field = "Value #OOM";
      expr = hostInput "slots_oom_kills_1h";
      properties = [
        (prop "displayName" "Guest OOM kills 1 h")
        (prop "description" "Processes the kernel killed for lack of memory inside this host's worker slots in the last hour.")
        (prop "decimals" 0)
      ];
    }
    {
      field = "Value #LOCK";
      expr = hostInput "heavy_lock_wait_max1h";
      properties = [
        (prop "displayName" "Heavy-lock wait max 1 h")
        (prop "description" "Longest wait in the last hour for the lock that lets one heavy build run at a time on this host.")
        (prop "unit" "s")
        (prop "decimals" 0)
      ];
    }
  ];
  byHost = {
    type = "table";
    title = "Capacity by host";
    description = "One row per host: slots configured, how many it could carry now and which resource limits it, the host's verdict and the readings behind it. A missing reading shows as no data, never as zero.";
    datasource = prom;
    gridPos = grid 0 51 24 7;
    targets = map (c: perRepo (lib.removePrefix "Value #" c.field) c.expr) capacityColumns;
    transformations = [
      { id = "merge"; }
      {
        id = "sortBy";
        options.sort = [ { field = "node"; } ];
      }
      {
        id = "organize";
        options = {
          excludeByName.Time = true;
          indexByName = lib.listToAttrs (
            lib.imap0 (i: f: lib.nameValuePair f i) (
              [
                "node"
                "Value #CONF"
                "Value #CAP"
                "Value #HEAD"
                "resource"
              ]
              ++ map (c: c.field) (lib.drop 3 capacityColumns)
            )
          );
        };
      }
    ];
    fieldConfig = {
      defaults = {
        unit = "none";
        noValue = "no data";
        color.mode = "thresholds";
        thresholds = {
          mode = "absolute";
          steps = [ (step ink.primary null) ];
        };
        custom = {
          align = "auto";
          cellOptions.type = "auto";
        };
      };
      overrides = [
        (byName "node" [
          (prop "displayName" "Host")
          (prop "custom.minWidth" 130)
        ])
        (byName "resource" [
          (prop "displayName" "Limiting resource")
          (prop "description" "What decides the verdict: memory or cpu when it is the capacity, or the over-commit reason (memory, oom, heavy-lock) when the verdict is scale down.")
        ])
      ]
      ++ map (c: byName c.field c.properties) capacityColumns;
    };
    options = {
      showHeader = true;
      cellHeight = "sm";
      footer.show = false;
    };
  };

  flow = [
    {
      title = "Wait for a worker";
      description = "Median time an item waited in Ready for a worker before a worker slot took it, over 24 h.";
      expr = stay "ready";
    }
    {
      title = "Build";
      description = "Median time from a worker taking an item to its change being opened for review, over 24 h.";
      expr = stay "running";
    }
    {
      title = "Wait for first review";
      description = "Median time from a change being opened to its first grade, over 24 h.";
      expr = "quantile(0.5, (factory_review_first_grade_timestamp_seconds{${mine}} > time() - 86400) - on (repo, pr) ${opened})";
    }
    {
      title = "Opened to merged";
      description = "Median time from a change being opened to its merge, over 24 h.";
      expr = "quantile(0.5, (${merged} > time() - 86400) - on (repo, pr) ${opened})";
    }
    {
      title = "Merged to live";
      description = "Median time from a merge to the first passing check on a host, over 24 h.";
      expr = mergeToLive;
    }
  ];
in
{
  uid = "factory-map";
  title = "Dark factory: state machine map";
  description = "Every state of the four machines in docs/factory-states.md with its live numbers. A card that is only an outline is not measured yet.";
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
  timepicker.hidden = true;
  templating.list = [ look.repoVariable ];
  panels = lib.imap1 (i: p: p // { id = i; }) (
    [
      (tile "Factory health"
        "Healthy when the exporter is fresh, no work item state is over its limit and no worker slot is stuck."
        (grid 0 0 6 2)
        "none"
        "((${problems}) and on () ${fresh}) or on () vector(-1)"
        {
          options.colorMode = "background_solid";
          fieldConfig.defaults.mappings = [
            {
              type = "value";
              options."-1" = {
                text = "No fresh data";
                color = status.empty;
                index = 0;
              };
            }
            {
              type = "value";
              options."0" = {
                text = "Healthy";
                color = status.ok;
                index = 1;
              };
            }
            {
              type = "range";
              options = {
                from = 1;
                to = null;
                result = {
                  text = "Needs attention";
                  color = status.over;
                  index = 2;
                };
              };
            }
          ];
        }
      )
      (tile "Over their limit"
        "Work item states whose oldest item has waited longer than the state's limit."
        (grid 6 0 3 2)
        "none"
        (zeroWhenFresh "count(${overLimit})")
        (alarm [
          (step ink.primary null)
          (step status.over 1)
        ])
      )
      (tile "Items in work"
        "Work items a worker or a reviewer is expected to move: ready, being built, in review, in a fix or approved."
        (grid 9 0 3 2)
        "none"
        ''sum(factory_state_items{${mine},state=~"ready|running|review|fix|mergeable"})''
        { }
      )
      (tile "Merged, not yet live"
        "Merged changes with no passing check on a host yet. The factory starts no new work above 2 by day."
        (grid 12 0 3 2)
        "none"
        ''sum(factory_state_items{${mine},state="merged_not_live"})''
        (alarm [
          (step ink.primary null)
          (step status.near 2)
          (step status.over 3)
        ])
      )
      (tile "Worker slots stuck" "Worker slots that hold leftover work and no running session."
        (grid 15 0 3 2)
        "none"
        ''sum(factory_slots{${job},state="stuck"})''
        (alarm [
          (step ink.primary null)
          (step status.over 1)
        ])
      )
      (tile "Live in 24 h" "Merged changes that passed a check on a host in the last 24 hours." (grid 18 0
        3
        2
      ) "none" liveCount { })
      (tile "Data age"
        "Time since the exporter last read GitHub and the hosts. Numbers older than 20 min are not trusted."
        (grid 21 0 3 2)
        "s"
        "time() - max(factory_outcomes_last_run_timestamp_seconds{${job}})"
        (
          lib.recursiveUpdate
            (alarm [
              (step ink.primary null)
              (step status.near 600)
              (step status.over 1200)
            ])
            {
              fieldConfig.defaults.decimals = 0;
            }
        )
      )
      (canvas "work-item" (grid 0 2 24 10))
      byProject
      (canvas "slot" (grid 0 20 12 8))
      (canvas "delivery" (grid 12 20 12 8))
      (canvas "improvement" (grid 0 28 12 8))
      {
        type = "text";
        title = "How to read this page";
        gridPos = grid 12 28 12 8;
        options = {
          mode = "markdown";
          content = ''
            The dark factory turns issues into changes that are live on the homelab, with no person in the loop for routine work. Four machines describe it. Each card on this page is one state of one machine.

            A card shows how many are in the state now, how many of them a worker holds (Assigned, n of m), how long the oldest has waited, and the limit for that wait. The stripe turns amber at 80 % of the limit and red past it. A card that is only an outline has no measurement yet; it is never shown as zero.

            The Project menu at the top narrows every work item and delivery number to the repositories you pick; worker slots are shared and stay whole. The By project table shows all of them side by side. The Capacity row at the bottom says, per host and for the fleet, whether to add worker slots, keep them or remove some, and which reading decided it.

            Select a card to open the page behind it, or start at the [work item deep dive](/d/factory-work-item). The states, limits and arrows come from [docs/factory-states.md](https://github.com/sammasak/nixos-config/blob/main/docs/factory-states.md); a check fails when this page and that document disagree.
          '';
        };
      }
      {
        type = "row";
        title = "The last 24 hours";
        collapsed = false;
        gridPos = grid 0 36 24 1;
        panels = [ ];
      }
    ]
    ++ lib.imap0 (i: f: tile f.title f.description (grid (i * 4) 37 4 3) "s" f.expr { }) flow
    ++ [
      (tile "Unattended merges"
        "Share of merges in 24 h that needed no comment from a person between the worker's claim and the merge."
        (grid 20 37 4 3)
        "percentunit"
        "sum(increase(factory_unattended_merges_total{${mine}}[24h])) / count(${merged} > time() - 86400)"
        { }
      )
      {
        type = "state-timeline";
        title = "Was each work item state within its limit?";
        description = "One row per state. Grey: empty. Green: the oldest item was within the limit. Amber: past 80 % of it. Red: over it.";
        datasource = prom;
        gridPos = grid 0 40 24 9;
        targets = [
          {
            datasource = prom;
            refId = "A";
            expr = "max by (state) (factory_state_oldest_seconds{${mine}}) / on (state) (${limitVector "work-item"})";
            legendFormat = "{{state}}";
            range = true;
            instant = false;
          }
        ];
        fieldConfig = {
          defaults = {
            color.mode = "thresholds";
            mappings = look.loadMappings;
            thresholds = {
              mode = "absolute";
              steps = [ (step status.empty null) ];
            };
            custom = {
              fillOpacity = 85;
              lineWidth = 0;
            };
          };
          overrides = lib.mapAttrsToList (state: name: {
            matcher = {
              id = "byName";
              options = state;
            };
            properties = [
              {
                id = "displayName";
                value = name;
              }
            ];
          }) look.workItemNames;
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
        type = "row";
        title = "Capacity";
        collapsed = false;
        gridPos = grid 0 48 24 1;
        panels = [ ];
      }
      (tile "Fleet verdict"
        "Whether the fleet should add worker slots, keep them, or remove some, from every host's memory and CPU readings and the queue."
        (grid 0 49 8 2)
        "none"
        "factory:scale_verdict"
        {
          fieldConfig.defaults.mappings = verdictMappings;
        }
      )
      (tile "Demand" "Whether tickets are waiting while the worker slots are busy." (grid 8 49 8 2) "none"
        "factory:scale_demand"
        {
          fieldConfig.defaults.mappings = [
            {
              type = "value";
              options."0" = {
                text = "No waiting work";
                color = ink.primary;
                index = 0;
              };
            }
            {
              type = "value";
              options."1" = {
                text = "Tickets wait";
                color = status.near;
                index = 1;
              };
            }
          ];
        }
      )
      (tile "Slots busy" "Share of the fleet's worker slots that are working now." (grid 16 49 8
        2
      ) "percentunit" "factory:slots_busy:ratio" { })
      byHost
    ]
  );
}
