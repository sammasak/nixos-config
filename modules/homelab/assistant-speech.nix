{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.assistant;
  inherit (cfg.speech) port;
  server = pkgs.callPackage ../../pkgs/assistant-speech/package.nix { };
  hub = "https://huggingface.co/rhasspy/piper-voices/resolve/6992629d6fdfcf57cbf19cae34e747a532a390f6";
  voices = pkgs.linkFarm "piper-voices" (
    lib.concatLists (
      lib.mapAttrsToList
        (name: v: [
          {
            name = "${name}.onnx";
            path = pkgs.fetchurl {
              url = "${hub}/${v.dir}/${name}.onnx";
              hash = v.onnx;
            };
          }
          {
            name = "${name}.onnx.json";
            path = pkgs.fetchurl {
              url = "${hub}/${v.dir}/${name}.onnx.json";
              hash = v.json;
            };
          }
        ])
        {
          "en_US-ljspeech-medium" = {
            dir = "en/en_US/ljspeech/medium";
            onnx = "sha256-b1KnUeI0mr56dnNesJ3Bh1KYx36iNC/9L+95/4G4fyI=";
            json = "sha256-FB1hLMCpXtfvwcqTa4RcI2SWfy6SF8Xb/PafxNbGWGA=";
          };
          "sv_SE-nst-medium" = {
            dir = "sv/sv_SE/nst/medium";
            onnx = "sha256-3wEfVoJaWd0e/AgMOKZaHvcEB+YPYwUOkkb0Oj1+Rx4=";
            json = "sha256-1F3XTLtOylhpS/BKl+JDBECSR28opVriZCTwZTCGmAo=";
          };
        }
    )
  );
  voice = "en_US-ljspeech-medium";
  tts = {
    engine = "openai";
    openai.api_base_url = "http://127.0.0.1:${toString port}/v1";
    model = "piper";
    inherit voice;
    split_on = "punctuation";
  };
  pinned = {
    AUDIO_TTS_OPENAI_API_KEY = "";
    USER_PERMISSIONS_CHAT_TTS = "False";
  };
  expected =
    pinned
    // (pkgs.openWebuiSettings.render {
      settings.audio = { inherit tts; };
      secretFiles = { };
    }).environment;
  env = config.systemd.services.assistant.environment;
in
{
  options.homelab.assistant.speech.port = mkOption {
    type = types.port;
    default = 8114;
    readOnly = true;
    description = "The loopback port of assistant-speech.service, the piper server behind Open WebUI's openai text to speech engine, which only root and the assistant user open (modules/homelab/assistant-port.nix).";
  };

  config = lib.mkIf cfg.enable {
    homelab.assistant = {
      backendPorts = [ port ];
      settings.audio = { inherit tts; };
    };

    sam.memory.expendable."assistant-speech.slice" =
      "the assistant's text to speech: stateless, so a kill fails one spoken reply and the unit restarts; the assistant keeps answering";

    systemd = {
      slices.assistant-speech.sliceConfig.MemoryMax = "576M";
      services = {
        assistant = {
          path = [ pkgs.ffmpeg-headless ];
          environment = pinned;
        };
        assistant-speech = {
          description = "Piper text to speech for the assistant, OpenAI's speech API on loopback";
          wantedBy = [ "multi-user.target" ];
          after = [ "assistant-port-firewall.service" ];
          before = [ "assistant.service" ];
          serviceConfig = {
            ExecStart = lib.escapeShellArgs [
              (lib.getExe server)
              (toString port)
              voices
              voice
            ];
            DynamicUser = true;
            Slice = "assistant-speech.slice";
            OOMScoreAdjust = 500;
            Restart = "on-failure";
            RestartSec = 5;
            UMask = "0077";
            IPAddressAllow = "localhost";
            IPAddressDeny = "any";
            RestrictAddressFamilies = [
              "AF_INET"
              "AF_UNIX"
            ];
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateDevices = true;
            PrivateUsers = true;
            DevicePolicy = "closed";
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
            AmbientCapabilities = "";
            RestrictNamespaces = true;
            RestrictRealtime = true;
            RestrictSUIDSGID = true;
            LockPersonality = true;
            ProtectClock = true;
            ProtectHostname = true;
            ProtectKernelLogs = true;
            ProtectKernelModules = true;
            ProtectKernelTunables = true;
            ProtectControlGroups = true;
            ProtectProc = "invisible";
            SystemCallArchitectures = "native";
            SystemCallFilter = [
              "@system-service"
              "~@privileged"
            ];
          };
        };
      };
    };

    assertions = [
      {
        assertion = lib.all (n: env.${n} or null == expected.${n}) (lib.attrNames expected);
        message = "modules/homelab/assistant-speech.nix: assistant.service's environment overrides a pinned Open WebUI setting: ${
          toString (lib.filter (n: env.${n} or null != expected.${n}) (lib.attrNames expected))
        }; speech comes from assistant-speech.service on loopback, with an empty key.";
      }
    ];
  };
}
