{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  inherit (acer.pkgs) openWebuiSettings;
  declared = lib.filter (
    k:
    let
      p = lib.splitString "." k;
    in
    lib.isOption (lib.attrByPath p null openWebuiSettings.options.settings)
    && lib.attrByPath p null acer.config.homelab.assistant.settings != null
  ) (lib.attrNames (openWebuiSettings.registry.settings // openWebuiSettings.registry.nested));
  blankModule = {
    homelab.assistant.settings = lib.foldl' lib.recursiveUpdate { } (
      map (k: lib.setAttrByPath (lib.splitString "." k) (lib.mkForce null)) declared
    );
  };
  blank =
    (acer.extendModules {
      modules = [ blankModule ];
    }).config;
  extend =
    module:
    (acer.extendModules {
      modules = [
        blankModule
        module
      ];
    }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  rendered =
    c:
    acer.pkgs.openWebuiSettings.render {
      inherit (c.homelab.assistant) settings;
      secretFiles = { };
    };
  facts =
    c:
    let
      env = c.systemd.services.assistant.environment;
      out = rendered c;
    in
    {
      inherit (out) managed environment;
      failed = lib.subtractLists (failed blank) (failed c);
      added = lib.subtractLists (lib.attrNames blank.systemd.services.assistant.environment) (
        lib.attrNames env
      );
      values = lib.mapAttrs (n: _: env.${n} or null) out.environment;
      file = env.OPEN_WEBUI_MANAGED_CONFIG or "";
    };
  rating = extend { homelab.assistant.settings.ui.enable_message_rating = true; };
  twice =
    (acer.extendModules {
      modules = [ { homelab.assistant.settings.rag.content_extraction_engine = ""; } ];
    }).config;
  rawRating =
    service:
    extend {
      homelab.assistant.settings.ui = {
        enable_message_rating = true;
        enable_user_webhooks = true;
      };
      systemd.services.assistant = service;
    };
  twiceFunction = rawRating (_: {
    environment = {
      ENABLE_MESSAGE_RATING = "True";
      ENABLE_USER_WEBHOOKS = lib.mkIf false "True";
    };
  });
  twiceServiceConfig = rawRating {
    serviceConfig.Environment = ''"WEBHOOK_NOTE=ENABLE_USER_WEBHOOKS ENABLE_USER_WEBHOOKS=True" ENABLE_MESSAGE_RATING=True'';
  };
  managedUnion = lib.foldl' (
    acc: keys:
    assert lib.assertMsg (
      lib.intersectLists acc keys == [ ]
    ) "assistant-settings-managed: two features manage ${toString (lib.intersectLists acc keys)}";
    acc ++ keys
  ) [ ] (lib.attrValues config.assistantManaged);
  twiceMessage = lib.any (
    m:
    lib.hasInfix "declares rag.content_extraction_engine, whose environment variable CONTENT_EXTRACTION_ENGINE" m
  ) (failed twice);
in
{
  options.assistantManaged = lib.mkOption {
    type = lib.types.attrsOf (lib.types.listOf lib.types.str);
    default = { };
    description = "Open WebUI settings keys acer's assistant.service manages through homelab.assistant.settings, by feature: each feature's check file adds its own list and asserts its keys are managed; assistant-settings-managed requires acer's managed list to be exactly their union, and a key in two lists fails evaluation.";
  };
  config.perSystem =
    { pkgs, system, ... }:
    let
      twiceSeed =
        name: form: c:
        assert lib.assertMsg
          (
            lib.any (lib.hasInfix "declares ui.enable_message_rating, whose environment variable ENABLE_MESSAGE_RATING") (
              failed c
            )
            && !(builtins.tryEval c.system.build.toplevel.drvPath).success
          )
          "${name}: declaring ui.enable_message_rating while assistant.service sets ENABLE_MESSAGE_RATING raw through ${form} does not fail the twice-declared assertion naming it";
        pkgs.writeText name "ok";
      managedCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            file = c.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG or "";
            want = builtins.toJSON (lib.sort lib.lessThan managedUnion);
          }
          ''
            if [ -z "$file" ] || ! jq -e --argjson w "$want" 'sort == $w' "$file"; then
              echo "assistant-settings-managed: acer's managed Open WebUI settings are not exactly the union of ${toString (lib.attrNames config.assistantManaged)} (each list is beside its feature's check): $file $want"
              exit 1
            fi
            touch $out
          '';
      neutralCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (facts c);
          }
          ''
            if ! jq -en --argjson f "$facts" '$f.managed == [] and $f.environment == {} and $f.file == ""'; then
              echo "assistant-settings-neutral: acer with its declared settings forced unset still carries Nix-managed Open WebUI settings: $facts"
              exit 1
            fi
            touch $out
          '';
      renderCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (facts c);
          }
          ''
            fail() {
              echo "assistant-settings-render: declaring ui.enable_message_rating does not add exactly ENABLE_MESSAGE_RATING=True and a managed list of that key: $1 $facts"
              exit 1
            }
            jq -en --argjson f "$facts" '$f.failed == []' || fail "assertions"
            jq -en --argjson f "$facts" '$f.environment == {ENABLE_MESSAGE_RATING: "True"}' || fail "renderer"
            jq -en --argjson f "$facts" '$f.values == $f.environment' || fail "unit environment"
            jq -en --argjson f "$facts" '($f.added | sort) == ["ENABLE_MESSAGE_RATING", "OPEN_WEBUI_MANAGED_CONFIG"]' || fail "added variables"
            jq -en --argjson f "$facts" '$f.file | startswith("/nix/store/")' || fail "no OPEN_WEBUI_MANAGED_CONFIG"
            file=$(jq -rn --argjson f "$facts" '$f.file')
            jq -e '. == ["ui.enable_message_rating"]' "$file" || fail "managed list"
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-settings-managed = managedCheck "assistant-settings-managed" acer.config;
        assistant-settings-managed-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-settings-managed-seed";
          drv = managedCheck "assistant-settings-managed-extra" twice;
          expectedBuilderLogEntries = [
            "assistant-settings-managed: acer's managed Open WebUI settings are not"
          ];
        };
        assistant-settings-neutral = neutralCheck "assistant-settings-neutral" blank;
        assistant-settings-neutral-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-settings-neutral-seed";
          drv = neutralCheck "assistant-settings-neutral-declared" rating;
          expectedBuilderLogEntries = [
            "assistant-settings-neutral: acer with its declared settings forced unset"
          ];
        };
        assistant-settings-render = renderCheck "assistant-settings-render" rating;
        assistant-settings-render-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-settings-render-seed";
          drv = renderCheck "assistant-settings-render-unset" blank;
          expectedBuilderLogEntries = [ "assistant-settings-render: declaring ui.enable_message_rating" ];
        };
        assistant-settings-twice-seed =
          assert lib.assertMsg
            (
              twiceMessage
              && !(builtins.tryEval twice.system.build.toplevel.drvPath).success
              && !lib.any (lib.hasInfix "whose environment variable") (failed acer.config)
            )
            "assistant-settings-twice-seed: declaring rag.content_extraction_engine, which assistant.service pins raw as CONTENT_EXTRACTION_ENGINE, does not fail the twice-declared assertion naming it";
          pkgs.writeText "assistant-settings-twice-seed" "ok";
        assistant-settings-twice-function-seed =
          twiceSeed "assistant-settings-twice-function-seed" "a submodule function"
            twiceFunction;
        assistant-settings-twice-serviceconfig-seed =
          twiceSeed "assistant-settings-twice-serviceconfig-seed" "serviceConfig.Environment"
            twiceServiceConfig;
      };
    };
}
