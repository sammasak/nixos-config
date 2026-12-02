# asus as acer's gateway provider: off, the deployed config is the base file's alone (the same store path); on, as
# acer has it, its two tier-3 providers (Paddock, then Ollama) before msi; each wrong fact (modules/homelab/llm-gateway-asus.nix) fails its own assertion, and so does homelab.paddock moving on asus without the gateway and Pi.
{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  acer = host.config;
  inherit (host) pkgs;
  off =
    (host.extendModules {
      modules = [ { homelab.llmGateway.asus.enable = lib.mkForce false; } ];
    }).config;
  base = builtins.readFile ../modules/homelab/llm-gateway.toml;
  fragment = builtins.readFile ../modules/homelab/llm-gateway-asus.toml;
  address = acer.sam.fleet.hosts.asus-b460m.address;
  facts = {
    inherit base address;
    fragment = lib.replaceStrings [ "@asus@" ] [ address ] fragment;
    inherit (acer.sam.fleet.listeners.ollama-asus) port;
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
  rendered =
    lib.replaceStrings
      [ "@msi@" "@acer@" ]
      [ acer.sam.fleet.hosts.msi-ms7758.address acer.sam.fleet.hosts.acer-swift.address ]
      base;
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
  seeds = {
    enabled-by-default = facts // {
      enabledByDefault = true;
    };
    in-base-catalog = facts // {
      base = base + fragment;
    };
    two-slots = edit "max_concurrency = 1" "max_concurrency = 2";
    wrong-port = edit ":11434/" ":11435/";
    paddock-wrong-port = edit ":11540/" ":11541/";
    paddock-no-health-probe = edit "health_url = \"http://${address}:11540" "# health_url = \"http://${address}:11540";
    above-tier-3 = edit "tier = 3" "tier = 2";
    no-health-probe = edit "health_url" "# health_url";
    tool-capable-unverified = edit "Ollama's qwen3.5 parser" "unverified";
    start-requires-asus = unitWith {
      systemd.services.llm-gateway.requires = [ "ollama-asus-reachable.service" ];
    };
    start-probes-asus = unitWith {
      systemd.services.llm-gateway.serviceConfig.ExecStartPre =
        "${lib.getExe pkgs.curl} --fail http://${address}:11434/api/tags";
    };
  };
  # each seed fails the assertion whose message holds this
  expect = {
    enabled-by-default = "must default to false";
    in-base-catalog = "names an asus provider";
    two-slots = "max_concurrency = 1";
    wrong-port = "base_url and health_url";
    paddock-wrong-port = "asus-paddock's base_url";
    paddock-no-health-probe = "asus-paddock's base_url";
    above-tier-3 = "tier 3, beside msi";
    no-health-probe = "base_url and health_url";
    tool-capable-unverified = "tool use is unverified";
    start-requires-asus = "must not require";
    start-probes-asus = "must not require";
  };
  asus = config.flake.nixosConfigurations.asus-b460m;
  asusFailing =
    module:
    map (a: a.message) (
      lib.filter (a: !a.assertion) (asus.extendModules { modules = [ module ]; }).config.assertions
    );
  paddockSeeds = {
    batch-without-gateway = {
      homelab.paddock.maxBatch = 4;
    };
    context-without-gateway = {
      homelab.paddock.contextLength = 16384;
    };
  };
  paddockExpect = {
    batch-without-gateway = [ "asus-paddock's max_concurrency" ];
    context-without-gateway = [
      "asus-paddock's context_window"
      "Pi's `local` contextWindow"
    ];
  };
  paddockFails = lib.mapAttrs (_: asusFailing) paddockSeeds;
  onCatalog = builtins.fromTOML (facts.fragment + rendered);
  tier3 = map (m: m.provider) (lib.filter (m: m.tier == 3) onCatalog.models);
in
{
  x86Checks.llm-gateway-asus =
    _:
    assert lib.assertMsg (
      failing facts == [ ]
    ) "acer's own asus facts fail: ${toString (failing facts)}";
    assert lib.assertMsg (
      off.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart rendered
    ) "llm-gateway: with asus off the deployed config moved from llm-gateway.toml's rendering";
    assert lib.assertMsg
      (acer.systemd.services.llm-gateway.serviceConfig.ExecStart == execStart (facts.fragment + rendered))
      "llm-gateway: with asus on the deployed config is not llm-gateway-asus.toml then llm-gateway.toml";
    assert lib.assertMsg (lib.all (
      a: a.assertion
    ) off.assertions) "acer with asus off fails an assertion";
    assert lib.assertMsg
      (
        tier3 == [
          "asus-paddock"
          "asus"
          "msi"
          "msi"
        ]
        && lib.any (p: p.name == "asus" && p.max_concurrency == 1) onCatalog.providers
      )
      "llm-gateway: with asus on, tier 3 is not Paddock's model, then asus's Ollama one, then msi's (${toString tier3})";
    assert lib.assertMsg (
      lib.attrNames seeds == lib.attrNames expect
    ) "llm-gateway-asus: a seed without its expected failure";
    assert lib.all (
      n:
      lib.assertMsg (lib.any (lib.hasInfix expect.${n}) (failing seeds.${n}))
        "llm-gateway-asus: seed ${n} does not fail on \"${expect.${n}}\" (${toString (failing seeds.${n})})"
    ) (lib.attrNames seeds);
    assert lib.assertMsg (
      asusFailing { } == [ ]
    ) "asus fails its own assertions: ${toString (asusFailing { })}";
    assert lib.assertMsg (
      lib.attrNames paddockSeeds == lib.attrNames paddockExpect
    ) "llm-gateway-asus: a paddock seed without its expected failures";
    assert lib.all (
      n:
      lib.assertMsg
        (
          lib.length paddockFails.${n} == lib.length paddockExpect.${n}
          && lib.all (e: lib.any (lib.hasInfix e) paddockFails.${n}) paddockExpect.${n}
        )
        "llm-gateway-asus: paddock seed ${n} does not fail exactly on ${toString paddockExpect.${n}} (${toString paddockFails.${n}})"
    ) (lib.attrNames paddockSeeds);
    pkgs.writeText "llm-gateway-asus" (
      builtins.toJSON {
        seeds = lib.mapAttrs (_: failing) seeds;
        inherit paddockFails;
        inherit tier3;
      }
    );
}
