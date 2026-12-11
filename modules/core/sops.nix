{ config, lib, ... }:

let
  cfg = config.sam.hostSecrets;
  username = config.sam.profile.username;
  dev = config.services.devEnvironments;
  custom = lib.attrNames (
    lib.filterAttrs (
      name: s: lib.hasPrefix "/run/secrets/" s.path && s.path != "/run/secrets/${name}"
    ) config.sops.secrets
  );
in
{
  options.sam.hostSecrets = {
    enable = lib.mkEnableOption "per-machine operator credentials via sops-nix";
  };

  config = lib.mkMerge [
    {
      assertions = [
        {
          assertion = custom == [ ];
          message = "sops secrets ${toString custom} set a custom path inside /run/secrets; drop it and read config.sops.secrets.<name>.path.";
        }
      ];
    }
    (lib.mkIf cfg.enable {
      sops = {
        age = {
          sshKeyPaths = lib.mkDefault [ "/etc/ssh/ssh_host_ed25519_key" ];
          keyFile = lib.mkDefault "/var/lib/sops-nix/key.txt";
          generateKey = lib.mkDefault true;
        };

        secrets = {
          "claude_oauth_token" =
            lib.mkIf
              (config.sam.profile.devTools || lib.any dev.egress.anthropic.for (lib.attrValues dev.instances))
              {
                sopsFile = ../../secrets/claude/oauth.yaml;
                owner = username;
                mode = "0400";
              };

          "llm_gateway_pi_key" = lib.mkIf config.sam.profile.pi {
            sopsFile = ../../secrets/claude/llm-gateway.yaml;
            owner = username;
            mode = "0400";
          };

          "nix_access_token" = {
            sopsFile = ../../secrets/homelab/github-access-token.yaml;
            owner = "root";
            mode = "0400";
          };

          "ntfy/publish_token".sopsFile = ../../secrets/homelab/ntfy.yaml;
        };

        templates."ntfy-publish.header" = {
          content = "Authorization: Bearer ${config.sops.placeholder."ntfy/publish_token"}\n";
          owner = username;
          mode = "0400";
        };
      };

      nix.extraOptions = ''
        !include ${config.sops.secrets."nix_access_token".path}
      '';
    })
  ];
}
