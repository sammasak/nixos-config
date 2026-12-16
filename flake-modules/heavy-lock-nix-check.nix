{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    let
      fakeNix = pkgs.runCommand "fake-nix" { } ''
        mkdir -p $out/bin
        printf '#!${pkgs.runtimeShell}\necho locked\nexec "$@"\n' > $out/bin/heavy-lock
        chmod +x $out/bin/heavy-lock
        for n in nix nix-build nix-instantiate nix-store; do
          printf '#!${pkgs.runtimeShell}\necho "ran ''${HEAVY_LOCK_WAIT_MAX-unset}"\n' > $out/bin/$n
          chmod +x $out/bin/$n
        done
      '';
      fakeLock = "${fakeNix}/bin/heavy-lock";
      wrappers = pkgs.symlinkJoin {
        name = "heavy-lock-wrappers";
        paths = import ../modules/workers/heavy-lock-wrappers.nix {
          inherit (pkgs) writeShellScriptBin;
          nix = fakeNix;
          heavyLock = fakeLock;
        };
      };
      cases = {
        "nix --version" = "ran unset";
        "nix shell p -c echo build" = "ran unset";
        "nix develop -c cargo build" = "ran unset";
        "nix hash file eval" = "ran unset";
        "nix flake metadata" = "ran unset";
        "nix path-info /nix/store/x" = "ran unset";
        "nix-store -q /nix/store/x" = "ran unset";
        "nix build .#x" = "locked ran 1800";
        "nix --option builders '' eval --expr 1" = "locked ran 1800";
        "nix -L --extra-experimental-features 'nix-command flakes' build .#x" = "locked ran 1800";
        "nix flake check" = "locked ran 1800";
        "nix derivation show .#x" = "locked ran 1800";
        "nix path-info --derivation .#x" = "locked ran 1800";
        "nix-build x.nix" = "locked ran 1800";
        "nix-instantiate x.nix" = "locked ran 1800";
        "nix-store --realise /nix/store/x" = "locked ran 1800";
        "HEAVY_LOCK_WAIT_MAX=600 nix eval --expr 1" = "locked ran 600";
      };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        heavy-lock-nix = pkgs.runCommand "heavy-lock-nix" { } ''
          export PATH=${wrappers}/bin:$PATH
          failed=0
          ${lib.concatStrings (
            lib.mapAttrsToList (cmd: want: ''
              got=$(${cmd} | tr '\n' ' ' | sed 's/ $//')
              if [ "$got" = ${lib.escapeShellArg want} ]; then echo "PASS: "${lib.escapeShellArg cmd}" -> $got"
              else echo "FAIL: "${lib.escapeShellArg cmd}" -> $got, want "${lib.escapeShellArg want}; failed=1; fi
            '') cases
          )}
          [ "$failed" = 0 ]
          touch $out
        '';
      };
    };
}
