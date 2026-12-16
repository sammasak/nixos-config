{ config, lib, ... }:
{
  sops.secrets.llm_gateway_pi_key = lib.mkIf config.sam.profile.pi {
    sopsFile = ../../../../secrets/claude/llm-gateway.yaml;
    owner = config.sam.profile.username;
    mode = "0400";
  };
}
