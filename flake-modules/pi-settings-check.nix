{ lib, ... }:
let
  s = import ../modules/programs/cli/pi/settings.nix { inherit lib; };
  local = s.localCompaction;
  defaults.retry.maxRetries = 5;
  pinned = {
    defaultModel = "auto";
    compaction.modelOverrides."homelab/local" = local;
  };
  cases = {
    empty = {
      user = { };
      want = {
        retry.maxRetries = 5;
        defaultModel = "auto";
        compaction.modelOverrides."homelab/local" = local;
      };
    };
    user-compaction-kept = {
      user = {
        defaultModel = "best";
        retry.maxRetries = 1;
        compaction = {
          enabled = false;
          keepRecentTokens = 9000;
          modelOverrides."other/model".reserveTokens = 1;
          modelOverrides."homelab/local" = {
            reserveTokens = 1;
            keepRecentTokens = 2;
          };
        };
      };
      want = {
        defaultModel = "auto";
        retry.maxRetries = 1;
        compaction = {
          enabled = false;
          keepRecentTokens = 9000;
          modelOverrides."other/model".reserveTokens = 1;
          modelOverrides."homelab/local" = local;
        };
      };
    };
  };
  run = pkgs: name: c: ''
    jq -S --argjson d ${lib.escapeShellArg (builtins.toJSON defaults)} --argjson p ${lib.escapeShellArg (builtins.toJSON pinned)} ${lib.escapeShellArg s.merge} ${pkgs.writeText "${name}.json" (builtins.toJSON c.user)} > got.json
    jq -S . ${pkgs.writeText "${name}-want.json" (builtins.toJSON c.want)} > want.json
    diff -u want.json got.json || { echo "pi-settings: case ${name}: the merged settings.json differs" >&2; exit 1; }
  '';
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pi-settings =
          assert lib.assertMsg (s.window - local.reserveTokens == s.trigger && s.trigger < s.gatewayLimit)
            "pi-settings: homelab/local compacts at ${toString s.trigger}, not below the gateway's ${toString s.gatewayLimit}";
          assert lib.assertMsg (local.keepRecentTokens + 4096 < s.trigger)
            "pi-settings: homelab/local keeps ${toString local.keepRecentTokens} recent tokens, which with a 4096-token summary leaves no room under ${toString s.trigger}";
          pkgs.runCommand "pi-settings" { nativeBuildInputs = [ pkgs.jq ]; } (
            lib.concatStrings (lib.mapAttrsToList (run pkgs) cases) + "touch $out\n"
          );
      };
    };
}
