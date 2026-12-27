{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  acer = host.config;
  inherit (host) pkgs;
  execStart =
    settings:
    "${lib.getExe pkgs.llmGateway} ${(pkgs.formats.toml { }).generate "llm-gateway.toml" settings}";
  base = builtins.fromTOML (builtins.readFile ../modules/homelab/llm-gateway.toml);
  assistant = import ../modules/homelab/llm-gateway-assistant.nix;
  deployed = acer.homelab.llmGateway.settings;
  extend = module: (host.extendModules { modules = [ module ]; }).config;
  on = extend { homelab.llmGateway.assistant.enable = true; };
  noLocal = extend {
    homelab.llmGateway.assistant.enable = true;
    homelab.llmGateway.asus.enable = lib.mkForce false;
  };
  onCatalog = on.homelab.llmGateway.settings;
  inherit (assistant.settings onCatalog) projects;
  local = assistant.localModels onCatalog;
  everyModel = map (m: "${m.provider}/${m.id}") onCatalog.models;
  kinds = lib.listToAttrs (map (p: lib.nameValuePair p.name p.kind) onCatalog.providers);
  selfHosted = m: kinds.${m.provider} == "self-hosted";
  admits =
    target: m:
    if target == "auto" then
      true
    else if target == "best" then
      m.tier == 1
    else if target == "local" then
      selfHosted m
    else
      "${m.provider}/${m.id}" == target;
  within =
    project: m:
    m.enabled
    && builtins.elem m.tier (
      project.tiers or [
        1
        2
        3
      ]
    );
  reached =
    project:
    map (m: "${m.provider}/${m.id}") (
      builtins.filter (
        m: within project m && builtins.any (t: admits t m) (project.models or [ "auto" ])
      ) onCatalog.models
    );
  allows =
    project: target:
    builtins.elem target (
      project.models or [
        "auto"
        "best"
        "local"
      ]
    )
    && builtins.any (m: within project m && admits target m) onCatalog.models;
  hosted = builtins.filter (n: kinds.${lib.head (lib.splitString "/" n)} != "self-hosted");
  failing =
    project:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (
        assistant.assertions onCatalog (if project == null then { } else { assistant = project; })
      )
    );
  with' = attrs: projects.assistant // attrs;
  seeds = {
    removed = null;
    tiers-best-and-local = with' {
      tiers = [
        1
        3
      ];
    };
    tiers-every = with' {
      tiers = [
        1
        2
        3
      ];
    };
    tiers-absent = removeAttrs projects.assistant [ "tiers" ];
    models-local-and-auto = with' {
      models = [
        "local"
        "auto"
      ];
    };
    models-auto = with' { models = [ "auto" ]; };
    models-absent = removeAttrs projects.assistant [ "models" ];
    models-cloud-id = with' { models = [ "gemini/gemini-3.6-flash" ]; };
    models-local-unnamed = with' { models = [ "local" ]; };
    models-named-and-cloud-id = with' {
      models = projects.assistant.models ++ [ "gemini/gemini-3.6-flash" ];
    };
    models-local-and-best = with' {
      models = [
        "local"
        "best"
      ];
    };
  };
  assistantOn = onCatalog.projects.assistant;
  report = {
    seeds = lib.mapAttrs (_: failing) seeds;
    assistant = {
      reached = reached assistantOn;
      allows = lib.genAttrs [ "auto" "best" "local" ] (allows assistantOn);
      listed = assistantOn.models;
      byName = lib.genAttrs everyModel (allows assistantOn);
    };
    open-webui = {
      reached = reached onCatalog.projects.open-webui;
      hosted = hosted (reached onCatalog.projects.open-webui);
      allows = lib.genAttrs [ "auto" "best" "local" ] (allows onCatalog.projects.open-webui);
    };
  };
in
{
  perSystem =
    { system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        llm-gateway-assistant =
          assert lib.assertMsg
            (
              !host.options.homelab.llmGateway.assistant.enable.default
              && !(base.projects ? assistant)
              && deployed.projects ? assistant == acer.homelab.llmGateway.assistant.enable
              && acer.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart deployed
            )
            "llm-gateway-assistant: homelab.llmGateway.assistant.enable is not off by default, llm-gateway.toml names assistant, or acer's gateway config does not hold the project exactly when acer sets it";
          assert lib.assertMsg
            (
              onCatalog == deployed // { projects = deployed.projects // projects; }
              && on.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart onCatalog
              && lib.all (a: a.assertion) on.assertions
            )
            "llm-gateway-assistant: with the assistant on, acer's gateway config is not its config plus llm-gateway-assistant.nix's project, or an assertion fails: ${
              toString (map (a: a.message) (lib.filter (a: !a.assertion) on.assertions))
            }";
          assert lib.assertMsg (report.assistant.reached != [ ] && hosted report.assistant.reached == [ ])
            "llm-gateway-assistant: the assistant project reaches a hosted model or none: ${toString report.assistant.reached}";
          assert lib.assertMsg
            (
              report.assistant.allows == {
                auto = false;
                best = false;
                local = true;
              }
            )
            "llm-gateway-assistant: the assistant project does not refuse auto and best and allow local: ${builtins.toJSON report.assistant.allows}";
          assert lib.assertMsg
            (
              local != [ ]
              && report.assistant.listed == [ "local" ] ++ local
              && report.assistant.byName == lib.genAttrs everyModel (n: builtins.elem n local)
              && hosted everyModel != [ ]
            )
            "llm-gateway-assistant: the assistant project does not list local and each self-hosted tier-3 model by name, or it allows a hosted model by name: ${builtins.toJSON report.assistant}";
          assert lib.assertMsg (
            failing projects.assistant == [ ]
          ) "llm-gateway-assistant: the pinned project fails: ${toString (failing projects.assistant)}";
          assert lib.assertMsg
            (lib.any (a: !a.assertion && lib.hasInfix "assistant.enable requires" a.message) noLocal.assertions)
            "llm-gateway-assistant: the assistant on with asus off passes, though local then reaches no model";
          assert lib.all (
            n:
            lib.assertMsg (
              failing seeds.${n} != [ ]
            ) "llm-gateway-assistant: seed ${n} (${builtins.toJSON seeds.${n}}) passes"
          ) (lib.attrNames seeds);
          pkgs.writeText "llm-gateway-assistant" (builtins.toJSON report);
      };
    };
}
