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
in
{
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
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-speech-assertion = speechCheck "assistant-speech-assertion" acer.config;
        assistant-speech-assertion-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-speech-assertion-seed";
          drv = speechCheck "assistant-speech-assertion-flipped" flipped;
          expectedBuilderLogEntries = [ "assistant-speech-assertion: acer's speech unit is not" ];
        };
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
