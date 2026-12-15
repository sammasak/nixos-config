projects:
let
  lane = projects.pi-lane or { };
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
    message = "modules/homelab/llm-gateway-pi-lane.toml: [projects.pi-lane] must hold priority = \"batch\", tiers = [1, 2, 3] and models = [\"local\", \"auto\"]: the agent slots ask for local while Paddock is ready and for auto (the free tiers, never billing) otherwise, and no physical cloud model is pinned by name; it has ${builtins.toJSON lane}.";
  }
]
