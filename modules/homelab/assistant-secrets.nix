{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  sopsFile = ../../secrets/homelab/assistant.yaml;
  githubFile = ../../secrets/github/assistant-read.yaml;
  googleFile = ../../secrets/homelab/assistant-google-drive.yaml;
  onedriveFile = ../../secrets/homelab/assistant-onedrive.yaml;
  holds =
    file: keys:
    builtins.pathExists file
    && lib.all (
      k: lib.any (lib.hasPrefix "${k}: ENC[") (lib.splitString "\n" (builtins.readFile file))
    ) keys;
  inherit (cfg) drive;
  keyDir = "/run/assistant-gateway-key";
  keyEnv = "${keyDir}/env";
  extract = pkgs.writeText "assistant-gateway-key.awk" ''
    { gsub(/"/, "") }
    $1 == "assistant" { printf "OPENAI_API_KEY=%s\n", $2 > out; found = 1 }
    END { exit !found }
  '';
in
{
  imports = [
    ./assistant.nix
    ./assistant-github.nix
  ];

  config = lib.mkIf cfg.enable (
    lib.mkMerge [
      (lib.mkIf (builtins.pathExists githubFile) {
        sops = {
          secrets."assistant-github/token" = {
            sopsFile = githubFile;
            key = "token";
            mode = "0400";
          };
          templates."assistant-github.json" = {
            content = cfg.github.servers config.sops.placeholder."assistant-github/token";
            mode = "0400";
            restartUnits = [ "assistant-github.service" ];
          };
        };
        homelab.assistant.github.configFile = config.sops.templates."assistant-github.json".path;
      })
      {
        homelab.assistant.drive = {
          googleFile = lib.mkIf (holds googleFile [
            "api_key"
            "client_id"
          ]) googleFile;
          onedriveFile = lib.mkIf (holds onedriveFile [ "client_id" ]) onedriveFile;
        };
      }
      (lib.mkIf (drive.googleFile != null) {
        sops = {
          secrets = lib.genAttrs [ "assistant-google-drive/api_key" "assistant-google-drive/client_id" ] (n: {
            sopsFile = drive.googleFile;
            key = baseNameOf n;
            mode = "0400";
          });
          templates."assistant.env".content = ''
            GOOGLE_DRIVE_CLIENT_ID=${config.sops.placeholder."assistant-google-drive/client_id"}
            GOOGLE_DRIVE_API_KEY=${config.sops.placeholder."assistant-google-drive/api_key"}
          '';
        };
      })
      (lib.mkIf (drive.onedriveFile != null) {
        sops = {
          secrets."assistant-onedrive/client_id" = {
            sopsFile = drive.onedriveFile;
            key = "client_id";
            mode = "0400";
          };
          templates."assistant.env".content = ''
            ONEDRIVE_CLIENT_ID_PERSONAL=${config.sops.placeholder."assistant-onedrive/client_id"}
          '';
        };
      })
      {
        sops = {
          secrets =
            lib.genAttrs
              [
                "assistant/oidc_client_secret"
                "assistant/session_key"
              ]
              (n: {
                inherit sopsFile;
                key = baseNameOf n;
                mode = "0400";
              })
            // {
              "llm-gateway/project-keys.toml".restartUnits = [
                "assistant-gateway-key.service"
                "assistant.service"
              ];
            };
          templates."assistant.env" = {
            content = ''
              WEBUI_SECRET_KEY=${config.sops.placeholder."assistant/session_key"}
              OAUTH_CLIENT_SECRET=${config.sops.placeholder."assistant/oidc_client_secret"}
            '';
            mode = "0400";
            restartUnits = [ "assistant.service" ];
          };
        };

        homelab.assistant = {
          secretsFile = config.sops.templates."assistant.env".path;
          gatewayKeyFile = keyEnv;
        };

        systemd.services.assistant-gateway-key = {
          description = "Extract the llm-gateway's assistant project key for assistant.service";
          requiredBy = [ "assistant.service" ];
          before = [ "assistant.service" ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = "${pkgs.gawk}/bin/awk -F ' = ' -v out=${keyEnv} -f ${extract} ${
              config.sops.secrets."llm-gateway/project-keys.toml".path
            }";
            RuntimeDirectory = baseNameOf keyDir;
            RuntimeDirectoryMode = "0700";
            UMask = "0077";
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateNetwork = true;
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
          };
        };
      }
    ]
  );
}
