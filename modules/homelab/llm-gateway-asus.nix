# asus's gateway provider (`settings`, merged before llm-gateway.toml's catalog) as assertions: `gateway` over acer's facts (llm-gateway.nix), `serving` against asus's
# Paddock and Pi's `local` (paddock.nix, only while homelab.paddock.enable is set); flake-modules/llm-gateway-asus-check.nix feeds wrong
# ones that must each fail, and reads asus's option values whether Paddock is enabled or not, so the gaming specialisation hides no drift.
{ lib }:
let
  where = "modules/homelab/llm-gateway-asus.nix";
  pi =
    (import ../programs/cli/pi/homelab-provider.nix {
      baseUrl = "";
      apiKey = "";
    }).models;
in
{
  piModels = pi;
  settings =
    {
      address,
      paddockPort,
      stem,
    }:
    let
      paddock = path: "http://${address}:${toString paddockPort}${path}";
    in
    {
      providers = [
        {
          name = "asus-paddock";
          kind = "self-hosted";
          base_url = paddock "/v1";
          max_concurrency = 1;
          health_url = paddock "/healthz";
        }
      ];
      models = [
        {
          provider = "asus-paddock";
          id = stem;
          tier = 3;
          cost_class = "free";
          enabled = true;
          context_window = 131072;
          tool_capable = true;
          notes = "tool calls by Paddock's qwen4 template, finish_reason tool_calls on asus; Pi tool loop gated by the #620 canary through the gateway (#807)";
        }
      ];
    };
  gateway =
    {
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
      catalog = fragment;
      baseCatalog = base;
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
          && paddock.kind or null == "self-hosted"
          && builtins.isInt (paddock.max_concurrency or null)
          && paddock.max_concurrency >= 1;
        message = "${where}: one provider, asus-paddock, of kind self-hosted (no key), its max_concurrency a positive integer; `serving` relates it to homelab.paddock.maxBatch on asus.";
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
    ];
  serving =
    {
      maxBatch,
      contextLength,
      stem,
      fragment,
      piModels ? pi,
    }:
    let
      piFile = "modules/programs/cli/pi/homelab-provider.nix";
      catalog = fragment;
      slots = map (q: q.max_concurrency or null) (
        lib.filter (q: q.name or null == "asus-paddock") (catalog.providers or [ ])
      );
      windows = map (m: m.context_window or null) (catalog.models or [ ]);
      ids = map (m: m.id or null) (catalog.models or [ ]);
      locals = lib.filter (m: m.id or null == "local") piModels;
      piWindow = (lib.head locals).contextWindow or null;
      onAsus =
        option: value:
        "homelab.paddock.${option} ${toString value} on asus (set in hosts/asus-b460m/configuration.nix or defaulted in modules/homelab/paddock.nix); edit one to match the other.";
    in
    [
      {
        assertion = lib.all builtins.isInt slots && slots == [ maxBatch ];
        message = "${where}: asus-paddock's max_concurrency ${builtins.toJSON slots} is not ${onAsus "maxBatch" maxBatch}";
      }
      {
        assertion = windows != [ ] && lib.all (w: w == contextLength) windows;
        message = "${where}: context_window ${builtins.toJSON windows} is not, for every model and at least one, ${onAsus "contextLength" contextLength}";
      }
      {
        assertion = ids == [ stem ];
        message = "${where}: its model ids ${builtins.toJSON ids} are not asus's served stem ${stem} alone (homelab.paddock.experiment, modules/homelab/paddock-arms.nix); the gateway would route a model Paddock does not serve.";
      }
      {
        assertion = lib.length locals == 1;
        message = "${piFile}: ${toString (lib.length locals)} models with id local, not one; homelab.paddock.contextLength on asus has nothing to match.";
      }
      {
        assertion = lib.length locals != 1 || piWindow == contextLength;
        message = "${piFile}: Pi's `local` contextWindow ${builtins.toJSON piWindow} is not ${onAsus "contextLength" contextLength}";
      }
    ];
}
