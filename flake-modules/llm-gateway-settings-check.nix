{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  inherit (host) pkgs;
  failing =
    module:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (host.extendModules { modules = [ module ]; }).config.assertions
    );
  seeds = {
    enabled-paid-model = {
      module = {
        homelab.llmGateway.settings.models = [
          {
            provider = "gemini";
            id = "seed-paid";
            tier = 1;
            cost_class = "paid";
            enabled = true;
            context_window = 1;
          }
        ];
      };
      expect = "an enabled one must be free";
    };
    pi-lane-without-models = {
      module = {
        homelab.llmGateway.piLane.enable = lib.mkForce true;
        homelab.llmGateway.settings.projects.pi-lane.models = lib.mkForce [ ];
      };
      expect = "projects.pi-lane must hold";
    };
  };
  config' = lib.last (
    lib.splitString " " host.config.systemd.services.llm-gateway.serviceConfig.ExecStart
  );
in
{
  perSystem =
    { system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        llm-gateway-settings-seeds-acer-swift =
          assert lib.all (
            n:
            lib.assertMsg (lib.any (lib.hasInfix seeds.${n}.expect) (failing seeds.${n}.module))
              "llm-gateway-settings: seed ${n} does not fail on ${seeds.${n}.expect} (${
                toString (failing seeds.${n}.module)
              })"
          ) (lib.attrNames seeds);
          pkgs.writeText "llm-gateway-settings-seeds" (
            builtins.toJSON (lib.mapAttrs (_: s: failing s.module) seeds)
          );
        llm-gateway-parse-acer-swift =
          pkgs.runCommand "llm-gateway-parse-acer-swift" { nativeBuildInputs = [ pkgs.llmGateway ]; }
            ''
              llm-gateway ${config'} > log 2>&1 && { echo "llm-gateway started without its credentials" >&2; exit 1; }
              grep -q 'cannot read /run/credentials/llm-gateway.service/project-keys.toml' log || { cat log >&2; exit 1; }
              cp log $out
            '';
      };
    };
}
