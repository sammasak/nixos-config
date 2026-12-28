{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  sopsFixture =
    name: keys:
    acer.pkgs.writeText name (lib.concatMapStrings (k: "${k}: ENC[AES256_GCM,data:fixture]\n") keys);
  present =
    extra:
    (acer.extendModules {
      modules = [
        {
          homelab.assistant.drive = {
            googleFile = sopsFixture "assistant-google-drive.yaml" [
              "api_key"
              "client_id"
            ];
            onedriveFile = sopsFixture "assistant-onedrive.yaml" [ "client_id" ];
          };
        }
        extra
      ];
    }).config;
  failed = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  names = [
    "GOOGLE_DRIVE_CLIENT_ID"
    "GOOGLE_DRIVE_API_KEY"
    "ONEDRIVE_CLIENT_ID_PERSONAL"
  ];
  facts = c: {
    flags = lib.getAttrs [
      "ENABLE_GOOGLE_DRIVE_INTEGRATION"
      "ENABLE_ONEDRIVE_INTEGRATION"
      "ENABLE_ONEDRIVE_BUSINESS"
    ] c.systemd.services.assistant.environment;
    inEnv = lib.filter (n: c.systemd.services.assistant.environment ? ${n}) names;
    secrets = lib.filter (
      n: lib.hasPrefix "assistant-google-drive/" n || lib.hasPrefix "assistant-onedrive/" n
    ) (lib.attrNames c.sops.secrets);
    template = lib.filter (n: lib.hasInfix "${n}=" c.sops.templates."assistant.env".content) names;
  };
  absent = facts acer.config;
  on = present { };
  onFacts = facts on;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-drive-eval =
          assert lib.assertMsg
            (
              absent == {
                flags = {
                  ENABLE_GOOGLE_DRIVE_INTEGRATION = "False";
                  ENABLE_ONEDRIVE_INTEGRATION = "False";
                  ENABLE_ONEDRIVE_BUSINESS = "False";
                };
                inEnv = [ ];
                secrets = [ ];
                template = [ ];
              }
            )
            "assistant-drive-eval: acer without the Drive secret files turns on Google Drive or OneDrive: ${builtins.toJSON absent}";
          assert lib.assertMsg
            (
              failed on == [ ]
              &&
                onFacts == {
                  flags = {
                    ENABLE_GOOGLE_DRIVE_INTEGRATION = "True";
                    ENABLE_ONEDRIVE_INTEGRATION = "True";
                    ENABLE_ONEDRIVE_BUSINESS = "False";
                  };
                  inEnv = [ ];
                  secrets = [
                    "assistant-google-drive/api_key"
                    "assistant-google-drive/client_id"
                    "assistant-onedrive/client_id"
                  ];
                  template = names;
                }
            )
            "assistant-drive-eval: with both secret files acer does not turn on Google Drive and personal OneDrive with every value through the sops environment file only: ${builtins.toJSON onFacts} ${toString (failed on)}";
          pkgs.writeText "assistant-drive-eval" "ok";
        assistant-drive-eval-seed =
          assert lib.assertMsg
            (lib.any (lib.hasInfix "GOOGLE_DRIVE_API_KEY") (
              failed (present {
                systemd.services.assistant.environment.GOOGLE_DRIVE_API_KEY =
                  "AIza${lib.fixedWidthString 35 "x" ""}";
              })
            ))
            "assistant-drive-eval-seed: the Drive API key in assistant.service's declared environment does not fail acer's evaluation";
          pkgs.writeText "assistant-drive-eval-seed" "ok";
      };
    };
}
