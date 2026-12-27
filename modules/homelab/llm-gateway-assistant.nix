rec {
  localModels =
    catalog:
    let
      selfHosted = map (p: p.name) (
        builtins.filter (p: p.kind or null == "self-hosted") (catalog.providers or [ ])
      );
    in
    map (m: "${m.provider}/${m.id}") (
      builtins.filter (m: m.enabled && m.tier == 3 && builtins.elem m.provider selfHosted) (
        catalog.models or [ ]
      )
    );
  models = catalog: [ "local" ] ++ localModels catalog;
  settings = catalog: {
    projects.assistant = {
      priority = "interactive";
      rpm = 30;
      tiers = [ 3 ];
      models = models catalog;
    };
  };
  localCatalog = catalog: localModels catalog != [ ];
  assertions =
    catalog: projects:
    let
      assistant = projects.assistant or { };
    in
    [
      {
        assertion =
          assistant.priority or null == "interactive"
          && assistant.rpm or null == 30
          && assistant.tiers or null == [ 3 ]
          && assistant.models or null == models catalog;
        message = "modules/homelab/llm-gateway-assistant.nix: projects.assistant must hold priority = \"interactive\", rpm = 30, tiers = [3] and models = ${builtins.toJSON (models catalog)}: the assistant reaches the local Paddock model only, as local or by its own name, never auto, best, a hosted tier or a pinned cloud model; it has ${builtins.toJSON assistant}.";
      }
    ];
}
