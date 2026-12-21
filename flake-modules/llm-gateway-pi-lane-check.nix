{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  acer = host.config;
  inherit (host) pkgs;
  execStart =
    settings:
    "${lib.getExe pkgs.llmGateway} ${(pkgs.formats.toml { }).generate "llm-gateway.toml" settings}";
  base = builtins.fromTOML (builtins.readFile ../modules/homelab/llm-gateway.toml);
  piLane = import ../modules/homelab/llm-gateway-pi-lane.nix;
  inherit ((import ../modules/homelab/paddock-arms.nix).served) stem;
  deployed = acer.homelab.llmGateway.settings;
  on = (host.extendModules { modules = [ { homelab.llmGateway.piLane.enable = true; } ]; }).config;
  free = (host.extendModules { modules = [ { sam.agents.freeHosted.enable = true; } ]; }).config;
  freeRoute = c: {
    signer = lib.elem "ticket-free" c.services.devEnvironments.hostEgress;
    site = c.services.devEnvironments.egress ? ticket-free;
    bundle = c.environment.etc."pi-ticket/free.json".enable or false;
    key = lib.hasInfix "pi-ticket-free" c.systemd.services.agents-lane-key.script;
  };
  inherit (piLane.settings) projects;
  failing =
    lane:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (
        piLane.assertions (
          if lane == null then removeAttrs projects [ "pi-lane" ] else projects // { pi-lane = lane; }
        )
      )
    );
  with' = attrs: projects.pi-lane // attrs;
  ticketFails =
    overrides:
    lib.any (a: !a.assertion) (
      piLane.assertions (projects // { pi-ticket = projects.pi-ticket // overrides; })
    );
  freeFails =
    overrides:
    lib.any (a: !a.assertion) (
      piLane.assertions (projects // { pi-ticket-free = projects.pi-ticket-free // overrides; })
    );
  seeds = {
    absent = null;
    interactive = with' { priority = "interactive"; };
    no-priority = removeAttrs projects.pi-lane [ "priority" ];
    every-tier = removeAttrs projects.pi-lane [ "tiers" ];
    local-tier-only = with' { tiers = [ 3 ]; };
    no-local-tier = with' {
      tiers = [
        1
        2
      ];
    };
    unknown-tier = with' {
      tiers = [
        1
        2
        3
        4
      ];
    };
    no-tier = with' { tiers = [ ]; };
    tier-as-string = with' {
      tiers = [
        "1"
        "2"
        "3"
      ];
    };
    every-model = removeAttrs projects.pi-lane [ "models" ];
    local-only = with' { models = [ "local" ]; };
    auto-only = with' { models = [ "auto" ]; };
    auto-before-local = with' {
      models = [
        "auto"
        "local"
      ];
    };
    best-too = with' {
      models = [
        "local"
        "auto"
        "best"
      ];
    };
    cloud-model-pinned = with' {
      models = [
        "local"
        "auto"
        "gemini/gemini-3.6-flash"
      ];
    };
    physical-local = with' { models = [ "asus-paddock/${stem}" ]; };
    models-as-string = with' { models = "local"; };
  };
in
{
  perSystem =
    { system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        llm-gateway-pi-lane =
          assert lib.assertMsg (
            piLane.freeCatalog deployed.models
            &&
              lib.all
                (
                  tier:
                  !piLane.freeCatalog [
                    {
                      inherit tier;
                      enabled = true;
                      cost_class = "prepaid-capped";
                    }
                  ]
                )
                [
                  1
                  2
                ]
          ) "The hosted ticket route must reject prepaid models even alongside free models.";
          assert lib.assertMsg
            (
              !host.options.homelab.llmGateway.piLane.enable.default
              && !(base.projects ? pi-lane)
              && !(base.projects ? pi-ticket)
              && !(base.projects ? pi-ticket-free)
              && deployed.projects ? pi-ticket-free == acer.homelab.llmGateway.piLane.enable
              && deployed.projects ? pi-ticket == acer.homelab.llmGateway.piLane.enable
              && deployed.projects ? pi-lane == acer.homelab.llmGateway.piLane.enable
              && acer.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart deployed
            )
            "llm-gateway-pi-lane: homelab.llmGateway.piLane.enable is not off by default, llm-gateway.toml names pi-lane, or acer's gateway config does not hold the lane exactly when acer sets it";
          assert lib.assertMsg
            (
              !host.options.sam.agents.freeHosted.enable.default
              && !acer.sam.agents.freeHosted.enable
              && lib.all (x: !x) (lib.attrValues (freeRoute acer))
            )
            "the free-hosted ticket route (4114 signer, free.json, extracted pi-ticket-free key) is not off by default on acer: ${builtins.toJSON (freeRoute acer)}";
          assert lib.assertMsg
            (lib.all lib.id (lib.attrValues (freeRoute free)) && lib.all (a: a.assertion) free.assertions)
            "with sam.agents.freeHosted on, acer does not carry the whole free-hosted ticket route: ${builtins.toJSON (freeRoute free)}";
          assert lib.assertMsg
            (
              on.homelab.llmGateway.settings == deployed // { projects = deployed.projects // projects; }
              &&
                on.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart on.homelab.llmGateway.settings
              && lib.all (a: a.assertion) on.assertions
            )
            "llm-gateway-pi-lane: with piLane on, acer's gateway config is not its config plus llm-gateway-pi-lane.nix's project, or an assertion fails";
          assert lib.assertMsg (failing projects.pi-lane == [ ])
            "llm-gateway-pi-lane: the deployed [projects.pi-lane] fails: ${toString (failing projects.pi-lane)}";
          assert lib.assertMsg
            (
              freeFails {
                tiers = [
                  1
                  2
                  3
                ];
              }
              && freeFails { models = [ "local" ]; }
              && freeFails { priority = "interactive"; }
              && lib.any (a: !a.assertion) (piLane.assertions (removeAttrs projects [ "pi-ticket-free" ]))
              && ticketFails {
                tiers = [
                  1
                  3
                ];
              }
              && ticketFails {
                models = [
                  "local"
                  "auto"
                ];
              }
              && ticketFails { priority = "interactive"; }
              && lib.any (a: !a.assertion) (piLane.assertions (removeAttrs projects [ "pi-ticket" ]))
            )
            "the ticket project must fail closed on missing configuration, hosted tiers, aliases or priority drift";
          assert lib.all (
            n:
            lib.assertMsg (
              failing seeds.${n} != [ ]
            ) "llm-gateway-pi-lane: seed ${n} (${builtins.toJSON seeds.${n}}) passes"
          ) (lib.attrNames seeds);
          pkgs.writeText "llm-gateway-pi-lane" (builtins.toJSON (lib.mapAttrs (_: failing) seeds));
      };
    };
}
