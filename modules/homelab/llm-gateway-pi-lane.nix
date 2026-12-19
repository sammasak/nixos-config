{
  settings.projects.pi-lane = {
    priority = "batch";
    tiers = [
      1
      2
      3
    ];
    models = [
      "local"
      "auto"
    ];
  };
  settings.projects.pi-ticket = {
    priority = "batch";
    tiers = [ 3 ];
    models = [ "local" ];
  };
  assertions =
    projects:
    let
      lane = projects.pi-lane or { };
      ticket = projects.pi-ticket or { };
    in
    [
      {
        assertion =
          lane.priority or null == "batch"
          &&
            lane.tiers or null == [
              1
              2
              3
            ]
          &&
            lane.models or null == [
              "local"
              "auto"
            ];
        message = "modules/homelab/llm-gateway-pi-lane.nix: projects.pi-lane must hold priority = \"batch\", tiers = [1, 2, 3] and models = [\"local\", \"auto\"]: the agent slots ask for local while Paddock is ready and for auto (the free tiers, never billing) otherwise, and no physical cloud model is pinned by name; it has ${builtins.toJSON lane}.";
      }
      {
        assertion =
          ticket.priority or null == "batch"
          && ticket.tiers or null == [ 3 ]
          && ticket.models or null == [ "local" ];
        message = "pi-ticket requires a batch project restricted to tier 3 and the local model.";
      }
    ];
}
