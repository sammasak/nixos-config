# asus as acer's gateway provider: off, the deployed config is the base file's alone (the same store path); on, as
# acer has it, its one tier-3 provider (Paddock); and each wrong fact (modules/homelab/llm-gateway-asus.nix) fails its own assertion.
{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  acer = host.config;
  inherit (host) pkgs;
  off =
    (host.extendModules {
      modules = [
        {
          homelab.llmGateway.asus.enable = lib.mkForce false;
          homelab.llmGateway.piLane.enable = lib.mkForce false;
        }
      ];
    }).config;
  withoutLane =
    (host.extendModules {
      modules = [ { homelab.llmGateway.piLane.enable = lib.mkForce false; } ];
    }).config;
  base = builtins.readFile ../modules/homelab/llm-gateway.toml;
  fragment = builtins.readFile ../modules/homelab/llm-gateway-asus.toml;
  address = acer.sam.fleet.hosts.asus-b460m.address;
  facts = {
    inherit base address;
    fragment =
      lib.replaceStrings
        [ "@asus@" "@paddockPort@" "@paddockModel@" ]
        [
          address
          (toString acer.sam.fleet.listeners.paddock-asus.port)
          (import ../modules/homelab/paddock-arms.nix).served.stem
        ]
        fragment;
    paddockPort = acer.sam.fleet.listeners.paddock-asus.port;
    enabledByDefault = host.options.homelab.llmGateway.asus.enable.default;
    unit = acer.systemd.services.llm-gateway;
  };
  relations = import ../modules/homelab/llm-gateway-asus.nix { inherit lib; };
  port = toString facts.paddockPort;
  failing = assertions: map (a: a.message) (lib.filter (a: !a.assertion) assertions);
  # the rendering before asus existed, byte for byte, and the same with the fragment appended: equal store paths
  execStart = text: "${lib.getExe pkgs.llmGateway} ${pkgs.writeText "llm-gateway.toml" text}";
  changed =
    text:
    assert lib.assertMsg (text != facts.fragment) "llm-gateway-asus-check: a seed edits nothing";
    text;
  edit = from: to: changed (lib.replaceStrings [ from ] [ to ] facts.fragment);
  unitWith =
    module:
    facts
    // {
      unit = (host.extendModules { modules = [ module ]; }).config.systemd.services.llm-gateway;
    };
  asus = config.flake.nixosConfigurations.asus-b460m;
  paddockOn = module: (asus.extendModules { modules = [ module ]; }).config.homelab.paddock;
  served = module: {
    inherit (paddockOn module) maxBatch contextLength;
    stem = (import ../modules/homelab/paddock-arms.nix).served.stem;
    inherit (facts) fragment;
  };
  real = served { };
  gatewayEdit = from: to: real // { fragment = edit from to; };
  piLocalWindow =
    w: map (m: if m.id == "local" then m // { contextWindow = w; } else m) relations.piModels;
  gateway = f: expect: {
    list = "gateway";
    got = failing (relations.gateway f);
    inherit expect;
  };
  serving = s: expect: {
    list = "serving";
    got = failing (relations.serving s);
    inherit expect;
  };
  cases = {
    real-gateway = gateway facts [ ];
    enabled-by-default = gateway (facts // { enabledByDefault = true; }) [ "must default to false" ];
    in-base-catalog = gateway (facts // { base = base + fragment; }) [ "names an asus provider" ];
    no-slots = gateway (facts // { fragment = edit "max_concurrency = 1" "max_concurrency = 0"; }) [
      "its max_concurrency a positive integer"
    ];
    paddock-wrong-port =
      gateway (facts // { fragment = edit ":${port}/" ":${toString (facts.paddockPort + 1)}/"; })
        [
          "asus-paddock's base_url"
        ];
    paddock-no-health-probe = gateway (
      facts
      // {
        fragment = edit "health_url = \"http://${address}:${port}" "# health_url = \"http://${address}:${port}";
      }
    ) [ "asus-paddock's base_url" ];
    above-tier-3 = gateway (facts // { fragment = edit "tier = 3" "tier = 2"; }) [
      "tier 3: the local floor"
    ];
    tool-capable-unverified = gateway (
      facts // { fragment = edit "Paddock's qwen4 template" "unverified"; }
    ) [ "tool use is unverified" ];
    start-requires-asus = gateway (unitWith {
      systemd.services.llm-gateway.requires = [ "paddock-asus-reachable.service" ];
    }) [ "must not require" ];
    start-probes-asus = gateway (unitWith {
      systemd.services.llm-gateway.serviceConfig.ExecStartPre =
        "${lib.getExe pkgs.curl} --fail http://${address}:${port}/healthz";
    }) [ "must not require" ];
    real-serving = serving real [ ];
    asus-batch-4 = serving (served { homelab.paddock.maxBatch = 4; }) [ "max_concurrency [1] is not" ];
    gateway-two-slots = serving (gatewayEdit "max_concurrency = 1" "max_concurrency = 2") [
      "max_concurrency [2] is not"
    ];
    asus-context-16384 = serving (served { homelab.paddock.contextLength = 16384; }) [
      "context_window [131072] is not"
      "`local` contextWindow 131072 is not"
    ];
    gateway-context-16384 = serving (gatewayEdit "context_window = 131072" "context_window = 16384") [
      "context_window [16384] is not"
    ];
    gateway-no-model = serving (gatewayEdit "[[models]]" "[[unused]]") [
      "context_window [] is not"
      "its model ids [] are not"
    ];
    gateway-other-model =
      serving
        (gatewayEdit "id = \"${(import ../modules/homelab/paddock-arms.nix).served.stem}" "id = \"Other")
        [ "its model ids" ];
    asus-other-stem = serving (real // { stem = "Other-35B"; }) [ "its model ids" ];
    gateway-float-batch = serving (gatewayEdit "max_concurrency = 1" "max_concurrency = 1.0") [
      "max_concurrency [1.0] is not"
    ];
    pi-context-16384 = serving (real // { piModels = piLocalWindow 16384; }) [
      "`local` contextWindow 16384 is not"
    ];
    pi-no-local = serving (real // { piModels = lib.filter (m: m.id != "local") relations.piModels; }) [
      "models with id local, not one"
    ];
    agreeing-batch-4 = serving (
      served { homelab.paddock.maxBatch = 4; }
      // {
        fragment = edit "max_concurrency = 1" "max_concurrency = 4";
      }
    ) [ ];
    agreeing-context-16384 = serving (
      served { homelab.paddock.contextLength = 16384; }
      // {
        fragment = edit "context_window = 131072" "context_window = 16384";
        piModels = piLocalWindow 16384;
      }
    ) [ ];
  };
  failsExactly =
    c:
    lib.all (e: lib.count (lib.hasInfix e) c.got == 1) c.expect
    && lib.all (m: lib.count (e: lib.hasInfix e m) c.expect == 1) c.got;
  onCatalog = builtins.fromTOML (facts.fragment + base);
  maxBatchType = asus.options.homelab.paddock.maxBatch.type;
  tier3 = map (m: m.provider) (lib.filter (m: m.tier == 3) onCatalog.models);
in
{
  perSystem =
    { system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        llm-gateway-asus =
          assert lib.assertMsg (
            off.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart base
          ) "llm-gateway: with asus off the deployed config moved from llm-gateway.toml's rendering";
          assert lib.assertMsg
            (
              withoutLane.systemd.services.llm-gateway.serviceConfig.ExecStart
              == execStart (facts.fragment + base)
            )
            "llm-gateway: with asus on the deployed config is not llm-gateway-asus.toml then llm-gateway.toml";
          assert lib.assertMsg (lib.all (
            a: a.assertion
          ) off.assertions) "acer with asus off fails an assertion";
          assert lib.assertMsg (
            tier3 == [ "asus-paddock" ] && lib.any (p: p.name == "asus-paddock") onCatalog.providers
          ) "llm-gateway: with asus on, tier 3 is not Paddock's model alone (${toString tier3})";
          assert lib.assertMsg (
            !maxBatchType.check 0 && maxBatchType.check 1
          ) "llm-gateway-asus: asus's homelab.paddock.maxBatch type does not reject 0 and admit 1";
          assert lib.all (
            n:
            lib.assertMsg (failsExactly cases.${n})
              "llm-gateway-asus: ${cases.${n}.list} case ${n} does not fail on exactly ${
                builtins.toJSON cases.${n}.expect
              } (${toString cases.${n}.got})"
          ) (lib.attrNames cases);
          pkgs.writeText "llm-gateway-asus" (
            builtins.toJSON {
              cases = lib.mapAttrs (_: c: c.got) cases;
              inherit tier3;
            }
          );
      };
    };
}
