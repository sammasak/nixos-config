{
  config,
  lib,
  pkgs,
  ...
}:
let
  heavyLock = lib.getExe (pkgs.callPackage ../../pkgs/heavy-lock/package.nix { });
  nix = config.nix.package;
  locked =
    name: body:
    pkgs.writeShellScriptBin name ''
      export HEAVY_LOCK_WAIT_MAX=''${HEAVY_LOCK_WAIT_MAX:-1800}
      ${body}
    '';
in
{
  environment.systemPackages = map lib.hiPrio [
    (locked "nix" ''
      prev=
      for a in "$@"; do
        case "$prev $a" in
          *" build" | *" eval" | "flake check" | "flake show")
            exec ${heavyLock} ${nix}/bin/nix "$@"
            ;;
        esac
        prev=$a
      done
      exec ${nix}/bin/nix "$@"
    '')
    (locked "nix-build" ''exec ${heavyLock} ${nix}/bin/nix-build "$@"'')
    (locked "nix-instantiate" ''exec ${heavyLock} ${nix}/bin/nix-instantiate "$@"'')
  ];
}
