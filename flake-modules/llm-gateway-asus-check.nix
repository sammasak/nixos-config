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
    fragment = lib.replaceStrings [ "@asus@" ] [ address ] fragment;
    paddockPort = acer.sam.fleet.listeners.paddock-asus.port;
    enabledByDefault = host.options.homelab.llmGateway.asus.enable.default;
    unit = acer.systemd.services.llm-gateway;
  };
  relations = import ../modules/homelab/llm-gateway-asus.nix { inherit lib; };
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
  served =
    module:
    lib.getAttrs [
      "maxBatch"
      "contextLength"
    ] (asus.extendModules { modules = [ module ]; }).config.homelab.paddock
    // {
      inherit (facts) fragment;
      piModels =
        (import ../modules/programs/cli/pi/homelab-provider.nix {
          baseUrl = "";
          apiKey = "";
        }).models;
    };
  real = served { };
  piLocalWindow =
    w: map (m: if m.id == "local" then m // { contextWindow = w; } else m) real.piModels;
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
    paddock-wrong-port = gateway (facts // { fragment = edit ":11540/" ":11541/"; }) [
      "asus-paddock's base_url"
    ];
    paddock-no-health-probe = gateway (
      facts
      // {
        fragment = edit "health_url = \"http://${address}:11540" "# health_url = \"http://${address}:11540";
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
        "${lib.getExe pkgs.curl} --fail http://${address}:11540/healthz";
    }) [ "must not require" ];
    real-serving = serving real [ ];
    asus-batch-4 = serving (served { homelab.paddock.maxBatch = 4; }) [ "max_concurrency [1] is not" ];
    gateway-two-slots =
      serving (real // { fragment = edit "max_concurrency = 1" "max_concurrency = 2"; })
        [
          "max_concurrency [2] is not"
        ];
    asus-context-16384 = serving (served { homelab.paddock.contextLength = 16384; }) [
      "context_window [32768] is not"
      "`local` contextWindow 32768 is not"
    ];
    gateway-context-16384 = serving (
      real // { fragment = edit "context_window = 32768" "context_window = 16384"; }
    ) [ "context_window [16384] is not" ];
    gateway-no-model = serving (
      real // { fragment = changed (lib.head (lib.splitString "[[models]]" facts.fragment)); }
    ) [ "context_window [] is not" ];
    pi-context-16384 = serving (real // { piModels = piLocalWindow 16384; }) [
      "`local` contextWindow 16384 is not"
    ];
    pi-no-local = serving (real // { piModels = lib.filter (m: m.id != "local") real.piModels; }) [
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
        fragment = edit "context_window = 32768" "context_window = 16384";
        piModels = piLocalWindow 16384;
      }
    ) [ ];
    zero-batch-rejected =
      let
        zero = builtins.tryEval (
          builtins.deepSeq (serving (served { homelab.paddock.maxBatch = 0; }) [ ]) null
        );
      in
      {
        list = "the option type";
        got = lib.optional (!zero.success) "maxBatch = 0 rejected";
        expect = [ "maxBatch = 0 rejected" ];
      };
  };
  failsExactly =
    c: lib.length c.got == lib.length c.expect && lib.all (e: lib.any (lib.hasInfix e) c.got) c.expect;
  onCatalog = builtins.fromTOML (facts.fragment + base);
  tier3 = map (m: m.provider) (lib.filter (m: m.tier == 3) onCatalog.models);
in
{
  x86Checks.llm-gateway-asus =
    _:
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
}
