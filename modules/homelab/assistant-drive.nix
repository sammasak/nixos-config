{ config, lib, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.assistant.drive;
  flag = file: if file != null then "True" else "False";
in
{
  options.homelab.assistant.drive = {
    googleFile = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "The sops file with the owner's Google Drive picker credentials (api_key, client_id); set by modules/homelab/assistant-secrets.nix only when secrets/homelab/assistant-google-drive.yaml holds both keys, and without it Google Drive stays off.";
    };
    onedriveFile = mkOption {
      type = types.nullOr types.path;
      default = null;
      description = "The sops file with the owner's OneDrive app registration (client_id, personal Microsoft accounts only); set by modules/homelab/assistant-secrets.nix only when secrets/homelab/assistant-onedrive.yaml holds it, and without it OneDrive stays off.";
    };
  };

  config = lib.mkIf config.homelab.assistant.enable {
    systemd.services.assistant.environment = {
      ENABLE_GOOGLE_DRIVE_INTEGRATION = flag cfg.googleFile;
      ENABLE_ONEDRIVE_INTEGRATION = flag cfg.onedriveFile;
      ENABLE_ONEDRIVE_BUSINESS = "False";
    };
  };
}
