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
        printf '#!${pkgs.runtimeShell}\necho "$*" >> "$HEAVY_LOCK.logged"\n' > $out/bin/logger
        chmod +x $out/bin/logger
      '';
      heapNix = pkgs.runCommand "heap-nix" { } ''
        mkdir -p $out/bin
        for n in nix nix-build nix-instantiate nix-store; do
          printf '#!${pkgs.runtimeShell}\necho "heap=''${GC_MAXIMUM_HEAP_SIZE-unset}"\n' > $out/bin/$n
          chmod +x $out/bin/$n
        done
      '';
      heapWrappers =
        extra:
        pkgs.symlinkJoin {
          name = "heavy-lock-wrappers-heap";
          paths = import ../modules/workers/heavy-lock-wrappers.nix (
            {
              inherit (pkgs) writeShellScriptBin;
              nix = heapNix;
              flock = "${pkgs.util-linux}/bin/flock";
              logger = "${fakeNix}/bin/logger";
            }
            // extra
          );
        };
      bounded = heapWrappers { heap = "2147483648"; };
      unbounded = heapWrappers { };
      guest = lib.evalModules {
        modules = [
          ../modules/workers/heavy-lock-nix.nix
          {
            options = {
              environment.systemPackages = lib.mkOption { type = lib.types.listOf lib.types.package; };
              environment.variables = lib.mkOption { type = lib.types.attrsOf lib.types.str; };
              nix.package = lib.mkOption { type = lib.types.package; };
            };
            config = {
              _module.args.pkgs = pkgs;
              environment.variables.GC_MAXIMUM_HEAP_SIZE = "2147483648";
              nix.package = heapNix;
            };
          }
        ];
      };
      guestWrappers = pkgs.symlinkJoin {
        name = "heavy-lock-wrappers-guest";
        paths = guest.config.environment.systemPackages;
      };
      wrappers = pkgs.symlinkJoin {
        name = "heavy-lock-wrappers";
        paths = import ../modules/workers/heavy-lock-wrappers.nix {
          inherit (pkgs) writeShellScriptBin;
          nix = fakeNix;
          flock = "${pkgs.util-linux}/bin/flock";
          logger = "${fakeNix}/bin/logger";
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
        "nix-instantiate --parse x.nix" = "ran held=unset";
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
              flock "$HEAVY_LOCK" sleep 6 &
              sleep 0.5
              start=$(date +%s)
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $((($(date +%s) - start) < 3))" "75 1" "held lock, HEAVY_LOCK_WAIT_MAX=1: exit 75 within about a second"
              case "$msg" in *"gave up after 1 s"*"not running"*) ok yes yes "the timeout names the limit and does not run nix";; *) ok "$msg" message "timeout message";; esac
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 sh -c 'exec 8<"$HEAVY_LOCK"; nix eval --expr 1' 2>&1) || rc=$?
              ok "$rc" 75 "held lock, an ancestor has the file open but does not lock it: waits, exit 75"
              ok "$(nix --version)" "ran held=unset" "held lock: an unlocked subcommand runs at once"
              ok "$(HEAVY_LOCK_HELD=1 nix eval --expr 1)" "ran held=1" "held lock: a nested call (HEAVY_LOCK_HELD) runs at once"
              ok "$(NIXOS_QA_LOCKED=1 nix eval --expr 1)" "ran held=unset" "held lock: under nixos:qa's lane (NIXOS_QA_LOCKED) runs at once"
              wait
              touch "$TMPDIR/scheduled-gate.lock"
              flock "$HEAVY_LOCK" sleep 4 &
              sleep 0.5
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 flock -o "$TMPDIR/scheduled-gate.lock" nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "heavy lane held elsewhere, the caller holds the scheduled-gate lane: runs at once, no lane held idle (#2226)"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 flock -o "$TMPDIR/light-work.lock" nix eval --expr 1 2>&1) || rc=$?
              ok "$rc" 75 "heavy lane held elsewhere, the caller holds light-work.lock: not a build lane, waits, exit 75"
              wait
              ok "$(HEAVY_LOCK=$TMPDIR/absent nix eval --expr 1)" "ran held=unset" "no lock file: runs unlocked"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=2 flock -o "$HEAVY_LOCK" nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "flock -o LOCK nix eval: the caller's flock holds it, so it runs at once"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=2 flock "$HEAVY_LOCK" nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "flock LOCK nix eval: the inherited descriptor holds it, so it runs at once"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=2 flock "$HEAVY_LOCK" sh -c 'nix eval --expr 1' 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "a grandchild of the holder runs at once"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=2 sh -c 'exec 8<"$HEAVY_LOCK"; flock 8; nix eval --expr 1' 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "an ancestor's fd holds the flock: runs at once"
              flock "$HEAVY_LOCK" sleep 2 &
              sleep 0.5
              start=$(date +%s)
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=0 nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg $((($(date +%s) - start) >= 1))" "0 ran held=1 1" "HEAVY_LOCK_WAIT_MAX=0: no limit, waits the holder out and runs"
              wait
              ok "$(grep -c '^-t heavy-lock waited [1-9][0-9]* s for .*: nix$' "$HEAVY_LOCK.logged")" 1 "a wait is logged once to the journal (logger -t heavy-lock)"
              ok "$(grep -c '^-t heavy-lock gave up after 1 s' "$HEAVY_LOCK.logged")" 3 "each give-up is logged to the journal"
              ok "$(grep -c 'waited 0 s' "$HEAVY_LOCK.logged")" 0 "no wait, no line"
              ok "$(grep -c 'HEAVY_LOCK_WAIT_MAX:-7200}' ${wrappers}/bin/heavy-lane)" 1 "unset, the wait is 7200 s: a slot build outlasts a gate that holds the lock for its whole run (#2073)"
              lane2=$TMPDIR/heavy-work-2.lock
              touch "$lane2"
              flock "$HEAVY_LOCK" sleep 5 &
              sleep 0.5
              ok "$(HEAVY_LOCK_WAIT_MAX=1 nix eval --expr 1)" "ran held=1" "two lanes, the first held elsewhere: runs at once on the second (#2226)"
              ok "$(flock -n "$lane2" echo free)" free "the second lane is let go when the job ends"
              flock "$lane2" sleep 2.5 &
              sleep 0.5
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 nix eval --expr 1 2>&1) || rc=$?
              ok "$rc" 75 "two lanes, both held elsewhere: waits, exit 75"
              start=$(date +%s)
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=5 nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg $((($(date +%s) - start) < 2))" "0 ran held=1 1" "two lanes, both held: runs as soon as either is let go, before the other"
              rc=0; msg=$(HEAVY_LOCK_WAIT_MAX=1 flock -o "$lane2" nix eval --expr 1 2>&1) || rc=$?
              ok "$rc $msg" "0 ran held=1" "an ancestor holds the second lane: runs at once"
              wait
              heavy-lane sleep 2 &
              sleep 0.5
              n=0
              ! flock -n "$HEAVY_LOCK" true || n=$((n + 1))
              ! flock -n "$lane2" true || n=$((n + 1))
              ok "$n" 1 "both lanes free: a job takes one, never two"
              wait
              for sig in TERM KILL; do
                flock "$HEAVY_LOCK" sleep 1 &
                flock "$lane2" sleep 4 &
                sleep 0.3
                heavy-lane sleep 30 &
                job=$!
                sleep 0.3
                kill -"$sig" "$job"
                sleep 1.5
                ok "$(flock -n "$HEAVY_LOCK" echo free)" free "a waiting job killed (SIG$sig) leaves no lane held once its holder lets go"
                wait
              done
              ok "$(GC_MAXIMUM_HEAP_SIZE=9G HEAVY_LOCK=$TMPDIR/absent PATH=${unbounded}/bin:$PATH nix eval --expr 1)" heap=9G "no heap given: the caller's GC_MAXIMUM_HEAP_SIZE passes through untouched"
              ok "$(env -u GC_MAXIMUM_HEAP_SIZE HEAVY_LOCK=$TMPDIR/absent PATH=${unbounded}/bin:$PATH nix eval --expr 1)" heap=unset "no heap given: none is set"
              ok "$(env -u GC_MAXIMUM_HEAP_SIZE HEAVY_LOCK=$TMPDIR/absent PATH=${guestWrappers}/bin:$PATH nix eval --expr 1)" heap=2147483648 "heavy-lock-nix.nix: a guest's environment.variables.GC_MAXIMUM_HEAP_SIZE reaches its wrappers"
              for cmd in "nix eval --expr 1" "nix --version" "nix-build x.nix" "nix-instantiate x.nix" "nix-instantiate --parse x.nix" "nix-store -q /nix/store/x" "nix-store --realise /nix/store/x"; do
                ok "$(env -u GC_MAXIMUM_HEAP_SIZE HEAVY_LOCK=$TMPDIR/absent PATH=${bounded}/bin:$PATH $cmd)" heap=2147483648 "a capped guest's $cmd runs under its heap (#2579)"
                ok "$(GC_MAXIMUM_HEAP_SIZE=5000M HEAVY_LOCK=$TMPDIR/absent PATH=${bounded}/bin:$PATH $cmd)" heap=2147483648 "a capped guest's $cmd: a caller's larger heap is overridden (#2579)"
              done
              [ "$failed" = 0 ]
              touch $out
            '';
      };
    };
}
