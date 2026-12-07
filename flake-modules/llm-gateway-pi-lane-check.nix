{ lib, ... }:
let
  inherit (builtins.fromTOML (builtins.readFile ../modules/homelab/llm-gateway.toml)) projects;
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
    tier-2-too = with' {
      tiers = [
        2
        3
      ];
    };
    tier-2-only = with' { tiers = [ 2 ]; };
    no-tier = with' { tiers = [ ]; };
    tier-as-string = with' { tiers = [ "3" ]; };
    every-model = removeAttrs projects.pi-lane [ "models" ];
    auto = with' { models = [ "auto" ]; };
    local-and-auto = with' {
      models = [
        "local"
        "auto"
      ];
    };
    physical-model = with' { models = [ "asus-paddock/Qwen3.6-35B-A3B-UD-Q4_K_XL" ]; };
    models-as-string = with' { models = "local"; };
  };
in
{
  x86Checks.llm-gateway-pi-lane =
    { pkgs, ... }:
    assert lib.assertMsg (failing projects.pi-lane == [ ])
      "llm-gateway-pi-lane: the deployed [projects.pi-lane] fails: ${toString (failing projects.pi-lane)}";
    assert lib.all (
      n:
      lib.assertMsg (
        failing seeds.${n} != [ ]
      ) "llm-gateway-pi-lane: seed ${n} (${builtins.toJSON seeds.${n}}) passes"
    ) (lib.attrNames seeds);
    pkgs.writeText "llm-gateway-pi-lane" (builtins.toJSON (lib.mapAttrs (_: failing) seeds));
}
