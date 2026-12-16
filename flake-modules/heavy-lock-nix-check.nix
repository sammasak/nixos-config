{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    let
      fakeNix = pkgs.runCommand "fake-nix" { } ''
        mkdir -p $out/bin
        for n in nix nix-build nix-instantiate nix-store; do
          printf '#!${pkgs.runtimeShell}\necho "ran held=''${HEAVY_LOCK_HELD-unset}"\n' > $out/bin/$n
          chmod +x $out/bin/$n
        done
      '';
      wrappers = pkgs.symlinkJoin {
        name = "heavy-lock-wrappers";
        paths = import ../modules/workers/heavy-lock-wrappers.nix {
          inherit (pkgs) writeShellScriptBin;
          nix = fakeNix;
          flock = "${pkgs.util-linux}/bin/flock";
        };
      };
      cases = {
        "nix --version" = "ran held=unset";
        "nix shell p -c echo build" = "ran held=unset";
        "nix develop -c cargo build" = "ran held=unset";
        "nix hash file eval" = "ran held=unset";
        "nix flake metadata" = "ran held=unset";
        "nix path-info /nix/store/x" = "ran held=unset";
        "nix-store -q /nix/store/x" = "ran held=unset";
        "nix build .#x" = "ran held=1";
        "nix --option builders '' eval --expr 1" = "ran held=1";
        "nix -L --extra-experimental-features 'nix-command flakes' build .#x" = "ran held=1";
        "nix flake check" = "ran held=1";
        "nix derivation show .#x" = "ran held=1";
        "nix path-info --derivation .#x" = "ran held=1";
        "nix-build x.nix" = "ran held=1";
        "nix-instantiate x.nix" = "ran held=1";
        "nix-store --realise /nix/store/x" = "ran held=1";
      };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        heavy-lock-nix =
          pkgs.runCommand "heavy-lock-nix"
            {
              nativeBuildInputs = [
                pkgs.util-linux
                pkgs.coreutils
              ];
            }
            ''
              export PATH=${wrappers}/bin:$PATH HEAVY_LOCK=$TMPDIR/heavy-work.lock
              touch "$HEAVY_LOCK"
              failed=0
              ok() { if [ "$1" = "$2" ]; then echo "PASS: $3 -> $1"; else echo "FAIL: $3 -> $1, want $2"; failed=1; fi; }
              ${lib.concatStrings (
                lib.mapAttrsToList (cmd: want: ''
                  ok "$(${cmd})" ${lib.escapeShellArg want} ${lib.escapeShellArg cmd}
                '') cases
              )}
              flock "$HEAVY_LOCK" sleep 4 &
              sleep 0.5
              start=$(date +%s)
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $((($(date +%s) - start) < 3))" "75 1" "held lock, HEAVY_LOCK_WAIT_MAX=1: exit 75 within about a second"
              case "$msg" in *"gave up after 1 s"*"not running"*) ok yes yes "the timeout names the limit and does not run nix";; *) ok "$msg" message "timeout message";; esac
              ok "$(nix --version)" "ran held=unset" "held lock: an unlocked subcommand runs at once"
              ok "$(HEAVY_LOCK_HELD=1 nix eval --expr 1)" "ran held=1" "held lock: a nested call (HEAVY_LOCK_HELD) runs at once"
              ok "$(NIXOS_QA_LOCKED=1 nix eval --expr 1)" "ran held=unset" "held lock: under nixos:qa's lane (NIXOS_QA_LOCKED) runs at once"
              wait
              ok "$(HEAVY_LOCK=$TMPDIR/absent nix eval --expr 1)" "ran held=unset" "no lock file: runs unlocked"
              [ "$failed" = 0 ]
              touch $out
            '';
      };
    };
}
