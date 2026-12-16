{ config, lib, ... }:

let
  custom = lib.attrNames (
    lib.filterAttrs (
      name: s: lib.hasPrefix "/run/secrets/" s.path && s.path != "/run/secrets/${name}"
    ) config.sops.secrets
  );
in
{
  assertions = [
    {
      assertion = custom == [ ];
      message = "sops secrets ${toString custom} set a custom path inside /run/secrets; drop it and read config.sops.secrets.<name>.path.";
    }
  ];

  sops = {
    age = lib.mkIf (config.sops.secrets != { } || config.sops.templates != { }) {
      sshKeyPaths = [ "/etc/ssh/ssh_host_ed25519_key" ];
      keyFile = "/var/lib/sops-nix/key.txt";
      generateKey = true;
    };

    secrets."nix_access_token" = {
      sopsFile = ../../secrets/homelab/github-access-token.yaml;
      owner = "root";
      mode = "0400";
    };
  };

  nix.extraOptions = lib.mkIf (config.sops.secrets ? nix_access_token) ''
    !include ${config.sops.secrets."nix_access_token".path}
  '';
}
