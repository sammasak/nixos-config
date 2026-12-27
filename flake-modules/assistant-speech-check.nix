{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-speech-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-speech-vm = test { };
        assistant-speech-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-speech-vm-seed";
          drv =
            (test { systemd.services.assistant.environment.AUDIO_TTS_ENGINE = lib.mkForce ""; })
            .config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-speech-vm: speech failed" ];
        };
      };
    };
}
