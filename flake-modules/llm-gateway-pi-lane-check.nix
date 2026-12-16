{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  acer = host.config;
  inherit (host) pkgs;
  execStart = text: "${lib.getExe pkgs.llmGateway} ${pkgs.writeText "llm-gateway.toml" text}";
  stem = (import ../modules/homelab/paddock-arms.nix).served.stem;
  deployed =
    lib.replaceStrings
      [ "@asus@" "@paddockPort@" "@paddockModel@" ]
      [
        acer.sam.fleet.hosts.asus-b460m.address
        (toString acer.sam.fleet.listeners.paddock-asus.port)
        stem
      ]
      (builtins.readFile ../modules/homelab/llm-gateway-asus.toml)
    + builtins.readFile ../modules/homelab/llm-gateway.toml;
  on = (host.extendModules { modules = [ { homelab.llmGateway.piLane.enable = true; } ]; }).config;
  fragment = builtins.readFile ../modules/homelab/llm-gateway-pi-lane.toml;
  inherit (builtins.fromTOML (builtins.readFile ../modules/homelab/llm-gateway-pi-lane.toml))
    projects
    ;
  failing =
    lane:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (
        import ../modules/homelab/llm-gateway-pi-lane.nix (
          if lane == null then removeAttrs projects [ "pi-lane" ] else projects // { pi-lane = lane; }
        )
      )
    );
  with' = attrs: projects.pi-lane // attrs;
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
          assert lib.assertMsg
            (
              !host.options.homelab.llmGateway.piLane.enable.default
              && !lib.hasInfix "pi-lane" deployed
              &&
                acer.systemd.services.llm-gateway.serviceConfig.ExecStart
                == execStart (deployed + lib.optionalString acer.homelab.llmGateway.piLane.enable fragment)
            )
            "llm-gateway-pi-lane: homelab.llmGateway.piLane.enable is not off by default, llm-gateway.toml names pi-lane, or acer's gateway config is not llm-gateway.toml's plus the fragment exactly when acer sets it";
          assert lib.assertMsg
            (
              on.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart (deployed + fragment)
              && lib.all (a: a.assertion) on.assertions
            )
            "llm-gateway-pi-lane: with piLane on, acer's gateway config is not its config with llm-gateway-pi-lane.toml appended, or an assertion fails";
          assert lib.assertMsg (failing projects.pi-lane == [ ])
            "llm-gateway-pi-lane: the deployed [projects.pi-lane] fails: ${toString (failing projects.pi-lane)}";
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
