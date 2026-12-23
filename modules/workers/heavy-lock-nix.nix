{
  config,
  lib,
  pkgs,
  ...
}:
{
  environment.systemPackages = map lib.hiPrio (
    import ./heavy-lock-wrappers.nix {
      inherit (pkgs) writeShellScriptBin;
      nix = config.nix.package;
      flock = "${pkgs.util-linux}/bin/flock";
      logger = "${pkgs.util-linux}/bin/logger";
    }
  );
}
