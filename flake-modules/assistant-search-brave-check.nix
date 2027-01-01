{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  fixture = "/run/assistant-search-brave-check.env";
  keyless = [
    "bing"
    "seznam"
    "mwmbl"
  ];
  extend = m: (acer.extendModules { modules = [ m ]; }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  facts = c: {
    keepOnly = c.services.searx.settings.use_default_settings.engines.keep_only;
    brave = lib.filter (e: e.name == "braveapi") c.services.searx.settings.engines;
    secret = c.sops.secrets ? "brave-search/key";
    envFiles = lib.toList c.systemd.services.searx-init.serviceConfig.EnvironmentFile;
    failed = failed c;
  };
  keyFile = builtins.pathExists ../secrets/homelab/brave-search.yaml;
  braveOn = [
    {
      name = "braveapi";
      disabled = false;
      inactive = false;
      api_key = "$BRAVE_API_KEY";
    }
  ];
  absentOk =
    f:
    f.keepOnly == keyless
    && f.brave == [ ]
    && !f.secret
    && f.envFiles == [ "/run/assistant-search.env" ]
    && f.failed == [ ];
  presentOk =
    f:
    f.keepOnly == keyless ++ [ "braveapi" ]
    && f.brave == braveOn
    &&
      f.envFiles == [
        "/run/assistant-search.env"
        fixture
      ]
    && f.failed == [ ];
  liveOk =
    f:
    if keyFile then
      f.keepOnly == keyless ++ [ "braveapi" ]
      && f.brave == braveOn
      && f.secret
      && lib.length f.envFiles == 2
      && lib.head f.envFiles == "/run/assistant-search.env"
      && f.failed == [ ]
    else
      absentOk f;
  live = facts acer.config;
  present = facts (extend {
    homelab.assistant.search.braveKeyFile = lib.mkForce fixture;
  });
  leaked = facts (extend {
    services.searx.settings.use_default_settings.engines.keep_only = lib.mkForce (
      keyless ++ [ "braveapi" ]
    );
  });
  stored = facts (extend {
    homelab.assistant.search.braveKeyFile = lib.mkForce "${builtins.storeDir}/brave.env";
  });
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-search-brave-eval =
          assert lib.assertMsg (liveOk live)
            "assistant-search-brave-eval: acer ${
              if keyFile then
                "with secrets/homelab/brave-search.yaml does not enable braveapi with its secret and env file"
              else
                "without secrets/homelab/brave-search.yaml is not exactly the keyless engines with no secret"
            }: ${builtins.toJSON live}";
          assert lib.assertMsg (presentOk present)
            "assistant-search-brave-eval: with a key file acer does not enable braveapi with the key substituted at runtime only: ${builtins.toJSON present}";
          assert lib.assertMsg (
            !absentOk leaked
          ) "assistant-search-brave-eval: seed: braveapi kept without a key passes the absent check";
          assert lib.assertMsg (lib.any (lib.hasInfix "must lie outside the Nix store") stored.failed)
            "assistant-search-brave-eval: seed: a key file in the store raises no assertion";
          pkgs.writeText "assistant-search-brave-eval" "ok";
      };
    };
}
