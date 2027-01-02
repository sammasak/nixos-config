{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-speech-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  facts =
    c:
    let
      unit = c.systemd.services.assistant-speech.serviceConfig;
    in
    {
      slice = unit.Slice;
      oomScoreAdjust = unit.OOMScoreAdjust;
      dynamicUser = unit.DynamicUser;
      ipAddressDeny = unit.IPAddressDeny;
      sliceMax = c.systemd.slices.assistant-speech.sliceConfig.MemoryMax or null;
      expendable = c.sam.memory.expendable ? "assistant-speech.slice";
      portGuarded = lib.elem c.homelab.assistant.speech.port c.homelab.assistant.backendPorts;
      assistantMax = c.systemd.services.assistant.serviceConfig.MemoryMax;
    };
  want = {
    slice = "assistant-speech.slice";
    oomScoreAdjust = 500;
    dynamicUser = true;
    ipAddressDeny = "any";
    sliceMax = "576M";
    expendable = true;
    portGuarded = true;
    assistantMax = "1920M";
  };
  flipped =
    (acer.extendModules {
      modules = [ { systemd.services.assistant-speech.serviceConfig.OOMScoreAdjust = lib.mkForce 0; } ];
    }).config;
  speechKeys = [
    "audio.tts.engine"
    "audio.tts.model"
    "audio.tts.openai.api_base_url"
    "audio.tts.split_on"
    "audio.tts.voice"
  ];
  managedFacts = c: {
    managed = c.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG or "";
    rendered =
      (acer.pkgs.openWebuiSettings.render {
        inherit (c.homelab.assistant) settings;
        secretFiles = { };
      }).managed;
  };
  unmanaged =
    (acer.extendModules {
      modules = [
        {
          homelab.assistant.settings.audio.tts.voice = lib.mkForce null;
          systemd.services.assistant.environment.AUDIO_TTS_VOICE = "en_US-ljspeech-medium";
        }
      ];
    }).config;
  overridden =
    (acer.extendModules {
      modules = [ { homelab.assistant.settings.audio.tts.voice = lib.mkForce "sv_SE-nst-medium"; } ];
    }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  guarded = lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: AUDIO_TTS_VOICE;");
in
{
  assistantManaged.speech = speechKeys;
  assistantPins.speech = {
    AUDIO_TTS_ENGINE = "openai";
    AUDIO_TTS_OPENAI_API_BASE_URL = "http://127.0.0.1:8114/v1";
    AUDIO_TTS_OPENAI_API_KEY = "";
    AUDIO_TTS_MODEL = "piper";
    AUDIO_TTS_VOICE = "en_US-ljspeech-medium";
    AUDIO_TTS_SPLIT_ON = "punctuation";
    USER_PERMISSIONS_CHAT_TTS = "False";
  };
  perSystem =
    { pkgs, system, ... }:
    let
      speechCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (facts c);
            want = builtins.toJSON want;
          }
          ''
            if ! jq -en --argjson f "$facts" --argjson w "$want" '$f == $w'; then
              echo "assistant-speech-assertion: acer's speech unit is not DynamicUser, egress-denied, guarded on loopback, in its own expendable slice at OOMScoreAdjust 500, or the assistant's cap moved: $facts"
              exit 1
            fi
            touch $out
          '';
      managedCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (managedFacts c);
            want = builtins.toJSON speechKeys;
          }
          ''
            fail() {
              echo "assistant-speech-managed: acer's Nix-managed Open WebUI settings lack a speech key: $1 $facts"
              exit 1
            }
            jq -en --argjson f "$facts" --argjson w "$want" '$w - $f.rendered == []' || fail "declared"
            file=$(jq -rn --argjson f "$facts" '$f.managed')
            [ -n "$file" ] || fail "no OPEN_WEBUI_MANAGED_CONFIG"
            jq -e --argjson w "$want" '$w - . == []' "$file" || fail "managed list"
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-speech-managed = managedCheck "assistant-speech-managed" acer.config;
        assistant-speech-managed-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-speech-managed-seed";
          drv = managedCheck "assistant-speech-managed-raw" unmanaged;
          expectedBuilderLogEntries = [
            "assistant-speech-managed: acer's Nix-managed Open WebUI settings lack a speech key"
          ];
        };
        assistant-speech-settings-guard-seed =
          assert lib.assertMsg
            (
              guarded (failed overridden)
              && !(builtins.tryEval overridden.system.build.toplevel.drvPath).success
              && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (failed acer.config)
            )
            "assistant-speech-settings-guard-seed: overriding audio.tts.voice through homelab.assistant.settings does not fail evaluation naming AUDIO_TTS_VOICE";
          pkgs.writeText "assistant-speech-settings-guard-seed" "ok";
        assistant-speech-assertion = speechCheck "assistant-speech-assertion" acer.config;
        assistant-speech-assertion-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-speech-assertion-seed";
          drv = speechCheck "assistant-speech-assertion-flipped" flipped;
          expectedBuilderLogEntries = [ "assistant-speech-assertion: acer's speech unit is not" ];
        };
        assistant-speech-peak =
          pkgs.runCommand "assistant-speech-peak"
            {
              command = acer.config.systemd.services.assistant-speech.serviceConfig.ExecStart;
              cap =
                lib.toInt (lib.removeSuffix "M" acer.config.systemd.slices.assistant-speech.sliceConfig.MemoryMax)
                * 1048576;
            }
            ''
              ${lib.getExe pkgs.python3} -I ${../tests/assistant-speech-peak.py} "$command" "$cap"
              touch $out
            '';
        assistant-speech-vm = test { };
        assistant-speech-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-speech-vm-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              systemd.services.assistant.environment.AUDIO_TTS_ENGINE = lib.mkForce "";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-speech-vm: speech failed" ];
        };
      };
    };
}
