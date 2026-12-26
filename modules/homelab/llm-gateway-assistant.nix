{
  settings.projects.assistant = {
    priority = "interactive";
    rpm = 30;
    tiers = [ 3 ];
    models = [ "local" ];
  };
  localCatalog =
    catalog:
    let
      selfHosted = map (p: p.name) (
        builtins.filter (p: p.kind or null == "self-hosted") (catalog.providers or [ ])
      );
    in
    builtins.any (m: m.enabled && m.tier == 3 && builtins.elem m.provider selfHosted) (
      catalog.models or [ ]
    );
  assertions =
    projects:
    let
      assistant = projects.assistant or { };
    in
    [
      {
        assertion =
          assistant.priority or null == "interactive"
          && assistant.rpm or null == 30
          && assistant.tiers or null == [ 3 ]
          && assistant.models or null == [ "local" ];
        message = "modules/homelab/llm-gateway-assistant.nix: projects.assistant must hold priority = \"interactive\", rpm = 30, tiers = [3] and models = [\"local\"]: the assistant reaches the local Paddock model only, never auto, best, a hosted tier or a pinned cloud model; it has ${builtins.toJSON assistant}.";
      }
    ];
}
