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
      heavyLock = lib.getExe (pkgs.callPackage ../../pkgs/heavy-lock/package.nix { });
    }
  );
}
