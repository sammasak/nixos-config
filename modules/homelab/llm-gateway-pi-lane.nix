projects:
let
  lane = projects.pi-lane or { };
in
[
  {
    assertion =
      lane.priority or null == "batch"
      && lane.tiers or null == [ 3 ]
      && lane.models or null == [ "local" ];
    message = "modules/homelab/llm-gateway-pi-lane.toml: [projects.pi-lane] must hold priority = \"batch\", tiers = [3] and models = [\"local\"], so the gateway keeps the asus Pi lane on tier-3 local models; it has ${builtins.toJSON lane}.";
  }
]
