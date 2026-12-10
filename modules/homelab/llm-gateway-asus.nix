# asus's gateway provider (llm-gateway-asus.toml) as assertions over its facts: llm-gateway.nix asserts the real ones,
# flake-modules/llm-gateway-asus-check.nix feeds wrong ones that must each fail.
{ lib }:
{
  # llm-gateway.toml as read, and the fragment with @asus@ replaced
  base,
  fragment,
  address,
  # sam.fleet.listeners.paddock-asus.port
  paddockPort,
  enabledByDefault,
  # systemd.services.llm-gateway
  unit,
}:
let
  where = "modules/homelab/llm-gateway-asus.toml";
  catalog = builtins.fromTOML fragment;
  baseCatalog = builtins.fromTOML base;
  providers = catalog.providers or [ ];
  byName = lib.listToAttrs (map (q: lib.nameValuePair (q.name or "") q) providers);
  paddock = byName.asus-paddock or { };
  models = catalog.models or [ ];
  paddockUrl = path: "http://${address}:${toString paddockPort}${path}";
  # what could pull in, order or gate the gateway's start on asus
  links = lib.concatMap (f: unit.${f} or [ ]) [
    "requires"
    "requisite"
    "bindsTo"
    "wants"
    "after"
    "upholds"
    "partOf"
  ];
  hooks = builtins.toJSON {
    inherit (unit) serviceConfig unitConfig environment;
    preStart = unit.preStart or "";
    script = unit.script or "";
  };
  namesAsus = s: lib.hasInfix "asus" s || lib.hasInfix address s;
in
[
  {
    assertion = !enabledByDefault;
    message = "${where}: homelab.llmGateway.asus.enable must default to false; a host opts in.";
  }
  {
    assertion =
      !lib.any (q: lib.hasPrefix "asus" (q.name or "")) (baseCatalog.providers or [ ])
      && !lib.any (m: lib.hasPrefix "asus" (m.provider or "")) (baseCatalog.models or [ ]);
    message = "modules/homelab/llm-gateway.toml: names an asus provider or model, so asus is routed without homelab.llmGateway.asus.enable; keep it in ${where}.";
  }
  {
    assertion =
      lib.length providers == 1
      && paddock.kind or null == "ollama"
      && builtins.isInt (paddock.max_concurrency or null)
      && paddock.max_concurrency >= 1;
    message = "${where}: one provider, asus-paddock, of kind ollama (no key, self-hosted), its max_concurrency a positive integer; checks.x86_64-linux.llm-gateway-asus relates it to homelab.paddock.maxBatch on asus.";
  }
  {
    assertion =
      paddock.base_url or null == paddockUrl "/v1" && paddock.health_url or null == paddockUrl "/healthz";
    message = "${where}: asus-paddock's base_url and health_url must be ${paddockUrl "/v1"} and ${paddockUrl "/healthz"} (sam.fleet.listeners.paddock-asus); without the probe every request tries Paddock while it is stopped.";
  }
  {
    assertion =
      models != [ ] && lib.all (m: m.provider or null == "asus-paddock" && m.tier or null == 3) models;
    message = "${where}: its models are asus's and tier 3: the local floor, below every free cloud tier.";
  }
  {
    assertion =
      !lib.any (m: m.tool_capable or false && lib.hasInfix "unverified" (m.notes or "")) models;
    message = "${where}: a model is tool_capable while its notes say tool use is unverified (#494); verify a Pi tool loop on asus (the #620 canary through the gateway), then change the note with the flag.";
  }
  {
    assertion = !lib.any namesAsus links && !namesAsus hooks;
    message = "modules/homelab/llm-gateway.nix: llm-gateway.service must not require, wait for or probe asus at start; asus may be off, and the gateway must start and route without it.";
  }
]
