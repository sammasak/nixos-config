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
  failing =
    f:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (import ../modules/homelab/llm-gateway-asus.nix { inherit lib; } f)
    );
  # the rendering before asus existed, byte for byte, and the same with the fragment appended: equal store paths
  execStart = text: "${lib.getExe pkgs.llmGateway} ${pkgs.writeText "llm-gateway.toml" text}";
  edit =
    from: to:
    let
      text = lib.replaceStrings [ from ] [ to ] facts.fragment;
    in
    assert lib.assertMsg (
      text != facts.fragment
    ) "llm-gateway-asus-check: seed ${from} -> ${to} edits nothing";
    facts // { fragment = text; };
  unitWith =
    module:
    facts
    // {
      unit = (host.extendModules { modules = [ module ]; }).config.systemd.services.llm-gateway;
    };
  asus = config.flake.nixosConfigurations.asus-b460m;
  paddockWith = module: (asus.extendModules { modules = [ module ]; }).config.homelab.paddock;
  piModels =
    (import ../modules/programs/cli/pi/homelab-provider.nix {
      baseUrl = "";
      apiKey = "";
    }).models;
  agreement = {
    paddock = asus.config.homelab.paddock;
    inherit (facts) fragment;
    inherit piModels;
  };
  disagreeing =
    {
      paddock,
      fragment,
      piModels,
    }:
    let
      catalog = builtins.fromTOML fragment;
      slots = map (q: q.max_concurrency or null) (
        lib.filter (q: q.name or null == "asus-paddock") (catalog.providers or [ ])
      );
      windows = map (m: m.context_window or null) (catalog.models or [ ]);
      locals = lib.filter (m: m.id or null == "local") piModels;
      piWindow = (lib.head locals).contextWindow or null;
      setIn = "set in hosts/asus-b460m/configuration.nix or defaulted in modules/homelab/paddock.nix";
      toml = "modules/homelab/llm-gateway-asus.toml";
      piFile = "modules/programs/cli/pi/homelab-provider.nix";
    in
    map (a: a.message) (
      lib.filter (a: !a.assertion) [
        {
          assertion = slots == [ paddock.maxBatch ];
          message = "${toml}: asus-paddock's max_concurrency ${builtins.toJSON slots} is not homelab.paddock.maxBatch ${toString paddock.maxBatch} on asus (${setIn}); edit one to match the other.";
        }
        {
          assertion = lib.all (w: w == paddock.contextLength) windows;
          message = "${toml}: context_window ${builtins.toJSON windows} is not homelab.paddock.contextLength ${toString paddock.contextLength} on asus (${setIn}); edit one to match the other.";
        }
        {
          assertion = lib.length locals == 1;
          message = "${piFile}: ${toString (lib.length locals)} models with id local, not one; homelab.paddock.contextLength on asus has nothing to match.";
        }
        {
          assertion = lib.length locals != 1 || piWindow == paddock.contextLength;
          message = "${piFile}: Pi's `local` contextWindow ${builtins.toJSON piWindow} is not homelab.paddock.contextLength ${toString paddock.contextLength} on asus (${setIn}); edit one to match the other.";
        }
      ]
    );
  editFragment =
    from: to:
    let
      text = lib.replaceStrings [ from ] [ to ] agreement.fragment;
    in
    assert lib.assertMsg (
      text != agreement.fragment
    ) "llm-gateway-asus-check: drift ${from} -> ${to} edits nothing";
    text;
  piLocalWindow =
    w: map (m: if m.id == "local" then m // { contextWindow = w; } else m) agreement.piModels;
  drifts = {
    asus-batch-4 = agreement // {
      paddock = paddockWith { homelab.paddock.maxBatch = 4; };
    };
    gateway-two-slots = agreement // {
      fragment = editFragment "max_concurrency = 1" "max_concurrency = 2";
    };
    asus-context-16384 = agreement // {
      paddock = paddockWith { homelab.paddock.contextLength = 16384; };
    };
    gateway-context-16384 = agreement // {
      fragment = editFragment "context_window = 32768" "context_window = 16384";
    };
    pi-context-16384 = agreement // {
      piModels = piLocalWindow 16384;
    };
    pi-no-local = agreement // {
      piModels = lib.filter (m: m.id != "local") agreement.piModels;
    };
  };
  driftExpect = {
    asus-batch-4 = [ "is not homelab.paddock.maxBatch" ];
    gateway-two-slots = [ "is not homelab.paddock.maxBatch" ];
    asus-context-16384 = [
      "context_window [32768] is not"
      "`local` contextWindow 32768 is not"
    ];
    gateway-context-16384 = [ "context_window [16384] is not" ];
    pi-context-16384 = [ "`local` contextWindow 16384 is not" ];
    pi-no-local = [ "models with id local, not one" ];
  };
  agreeing = {
    batch-4 = agreement // {
      paddock = paddockWith { homelab.paddock.maxBatch = 4; };
      fragment = editFragment "max_concurrency = 1" "max_concurrency = 4";
    };
    context-16384 = agreement // {
      paddock = paddockWith { homelab.paddock.contextLength = 16384; };
      fragment = editFragment "context_window = 32768" "context_window = 16384";
      piModels = piLocalWindow 16384;
    };
  };
  zeroBatchRejected =
    !(builtins.tryEval (builtins.deepSeq (paddockWith { homelab.paddock.maxBatch = 0; }).maxBatch true))
    .success;
  seeds = {
    enabled-by-default = facts // {
      enabledByDefault = true;
    };
    in-base-catalog = facts // {
      base = base + fragment;
    };
    no-slots = edit "max_concurrency = 1" "max_concurrency = 0";
    paddock-wrong-port = edit ":11540/" ":11541/";
    paddock-no-health-probe = edit "health_url = \"http://${address}:11540" "# health_url = \"http://${address}:11540";
    above-tier-3 = edit "tier = 3" "tier = 2";
    tool-capable-unverified = edit "Paddock's qwen4 template" "unverified";
    start-requires-asus = unitWith {
      systemd.services.llm-gateway.requires = [ "paddock-asus-reachable.service" ];
    };
    start-probes-asus = unitWith {
      systemd.services.llm-gateway.serviceConfig.ExecStartPre =
        "${lib.getExe pkgs.curl} --fail http://${address}:11540/healthz";
    };
  };
  # each seed fails the assertion whose message holds this
  expect = {
    enabled-by-default = "must default to false";
    in-base-catalog = "names an asus provider";
    no-slots = "its max_concurrency a positive integer";
    paddock-wrong-port = "asus-paddock's base_url";
    paddock-no-health-probe = "asus-paddock's base_url";
    above-tier-3 = "tier 3: the local floor";
    tool-capable-unverified = "tool use is unverified";
    start-requires-asus = "must not require";
    start-probes-asus = "must not require";
  };
  onCatalog = builtins.fromTOML (facts.fragment + base);
  tier3 = map (m: m.provider) (lib.filter (m: m.tier == 3) onCatalog.models);
in
{
  x86Checks.llm-gateway-asus =
    _:
    assert lib.assertMsg (
      failing facts == [ ]
    ) "acer's own asus facts fail: ${toString (failing facts)}";
    assert lib.assertMsg (
      disagreeing agreement == [ ]
    ) "asus, acer and Pi disagree: ${toString (disagreeing agreement)}";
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
      lib.attrNames seeds == lib.attrNames expect
    ) "llm-gateway-asus: a seed without its expected failure";
    assert lib.all (
      n:
      lib.assertMsg (lib.any (lib.hasInfix expect.${n}) (failing seeds.${n}))
        "llm-gateway-asus: seed ${n} does not fail on \"${expect.${n}}\" (${toString (failing seeds.${n})})"
    ) (lib.attrNames seeds);
    assert lib.assertMsg (
      lib.attrNames drifts == lib.attrNames driftExpect
    ) "llm-gateway-asus: a drift without its expected failures";
    assert lib.all (
      n:
      let
        got = disagreeing drifts.${n};
      in
      lib.assertMsg
        (
          lib.length got == lib.length driftExpect.${n}
          && lib.all (e: lib.any (lib.hasInfix e) got) driftExpect.${n}
        )
        "llm-gateway-asus: drift ${n} does not fail on exactly ${
          builtins.toJSON driftExpect.${n}
        } (${toString got})"
    ) (lib.attrNames drifts);
    assert lib.all (
      n:
      lib.assertMsg (disagreeing agreeing.${n} == [ ])
        "llm-gateway-asus: agreeing case ${n} fails: ${toString (disagreeing agreeing.${n})}"
    ) (lib.attrNames agreeing);
    assert lib.assertMsg zeroBatchRejected
      "llm-gateway-asus: homelab.paddock.maxBatch = 0 on asus evaluates";
    pkgs.writeText "llm-gateway-asus" (
      builtins.toJSON {
        seeds = lib.mapAttrs (_: failing) seeds;
        drifts = lib.mapAttrs (_: disagreeing) drifts;
        agreeing = lib.mapAttrs (_: disagreeing) agreeing;
        inherit tier3;
      }
    );
}
