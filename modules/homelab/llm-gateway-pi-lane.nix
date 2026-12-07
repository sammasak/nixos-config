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
    message = "modules/homelab/llm-gateway.toml: [projects.pi-lane] must hold priority = \"batch\", tiers = [3] and models = [\"local\"], so the gateway keeps the asus Pi lane on local models behind interactive callers; it has ${builtins.toJSON lane}.";
  }
]
