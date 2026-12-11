{ lib }:
let
  local =
    lib.findFirst (m: m.id == "local") (throw "homelab-provider.nix: no model with id local")
      (import ./homelab-provider.nix {
        baseUrl = "";
        apiKey = "";
      }).models;
  window = local.contextWindow;
  gatewayLimit = window * 3 / 4;
  trigger = gatewayLimit - 4096;
in
{
  inherit window gatewayLimit trigger;

  localCompaction = {
    reserveTokens = window - trigger;
    keepRecentTokens = window / 8;
  };

  merge = "$d + . * $p";
}
