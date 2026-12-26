{ lib }:
rec {
  prom = {
    type = "prometheus";
    uid = "prometheus";
  };
  ink = {
    primary = "#e8e8e8";
    secondary = "#9c9c9c";
    dim = "#74777f";
    card = "#22252b";
    hairline = "#3a3f47";
    arrow = "#8b9099";
    detour = "#5d626b";
    accent = "#338ced";
  };
  status = {
    empty = "#5b6069";
    ok = "#0aac23";
    near = "#fbb315";
    over = "#dc3c3d";
  };
  loadMappings = [
    {
      type = "value";
      options."0" = {
        text = "empty";
        color = status.empty;
        index = 0;
      };
    }
    {
      type = "range";
      options = {
        from = 0;
        to = 0.8;
        result = {
          text = "within limit";
          color = status.ok;
          index = 1;
        };
      };
    }
    {
      type = "range";
      options = {
        from = 0.8;
        to = 1;
        result = {
          text = "near limit";
          color = status.near;
          index = 2;
        };
      };
    }
    {
      type = "range";
      options = {
        from = 1;
        to = null;
        result = {
          text = "over limit";
          color = status.over;
          index = 3;
        };
      };
    }
    staleMapping
  ];
  workItemNames = {
    ready = "Ready for a worker";
    running = "Being built";
    review = "Waiting for review";
    fix = "Needs a fix";
    mergeable = "Approved to merge";
    merged_not_live = "Merged, not yet live";
    hold = "On hold";
  };
  allWorkItemNames = workItemNames // {
    untriaged = "New, not sorted";
    completed = "Done";
    unlinked = "Change with no issue";
    dropped = "Dropped";
  };
  stamp = ''factory_outcomes_last_run_timestamp_seconds{job="node-exporter"}'';
  age = "(time() - max(${stamp}))";
  fresh = "(${age} < 1200)";
  stale = "(${age} >= 1200)";
  staleMark = "vector(-2)";
  guard = marks: expr: "((${expr}) and on () ${fresh}) or ((${marks}) and on () ${stale})";
  marksBy =
    label: values:
    lib.concatMapStringsSep " or " (
      v: ''label_replace(${staleMark}, "${label}", "${v}", "", "")''
    ) values;
  staleMapping = {
    type = "value";
    options."-2" = {
      text = "stale";
      color = status.empty;
      index = 20;
    };
  };
  ageSteps = [
    {
      color = ink.primary;
      value = null;
    }
    {
      color = status.near;
      value = 600;
    }
    {
      color = status.over;
      value = 1200;
    }
  ];
  workItemOrder = [
    "ready"
    "running"
    "review"
    "fix"
    "mergeable"
    "merged_not_live"
    "hold"
  ];
  workItemShort = {
    ready = "Ready";
    running = "Building";
    review = "Review";
    fix = "Fix";
    mergeable = "Approved";
    merged_not_live = "Not live";
    hold = "Hold";
  };
  repoVariable = {
    name = "repo";
    label = "Project";
    type = "query";
    description = "The repositories whose work items this page counts.";
    datasource = prom;
    query = ''label_values(factory_state_items{job="node-exporter"}, repo)'';
    multi = true;
    includeAll = true;
    allValue = ".*";
    current = {
      text = "All";
      value = "$__all";
    };
    refresh = 2;
    sort = 1;
  };
}
