{
  writeShellScriptBin,
  nix,
  flock,
  logger,
  heap ? null,
}:
let
  bound = if heap == null then "" else "export GC_MAXIMUM_HEAP_SIZE=${heap}\n";
  heavyLane = writeShellScriptBin "heavy-lane" ''
    lock=''${HEAVY_LOCK:-/run/work-locks/heavy-work.lock}
    if [ -n "''${HEAVY_LOCK_HELD:-}" ] || [ -n "''${NIXOS_QA_LOCKED:-}" ] || [ ! -e "$lock" ]; then
      exec "$@"
    fi
    lanes=("$lock")
    for f in "''${lock%.lock}"-[0-9]*.lock; do
      [ ! -e "$f" ] || lanes+=("$f")
    done
    gate=''${lock%/*}/scheduled-gate.lock
    pid=$$
    while [ "$pid" -gt 1 ]; do
      for fd in /proc/"$pid"/fd/*; do
        for l in "''${lanes[@]}" "$gate"; do
          if [[ $fd -ef $l && $(<"/proc/$pid/fdinfo/''${fd##*/}") == *$'\n'lock:* ]]; then
            HEAVY_LOCK_HELD=1 exec "$@"
          fi
        done
      done
      read -r line 2>/dev/null </proc/"$pid"/stat || break
      read -r _ pid _ <<<"''${line##*) }"
    done
    name=''${1##*/}
    wait=''${HEAVY_LOCK_WAIT_MAX:-7200}
    limit=()
    [ "$wait" = 0 ] || limit=(-w "$wait")
    began=''${EPOCHREALTIME/./}
    fds=()
    declare -A waiting
    trap 'kill "''${!waiting[@]}" 2>/dev/null; exit 130' INT TERM HUP QUIT
    for i in "''${!lanes[@]}"; do
      exec {fd}<"''${lanes[i]}"
      (
        for o in "''${fds[@]}"; do
          exec {o}<&-
        done
        exec ${flock} "''${limit[@]}" "$fd"
      ) &
      fds+=("$fd")
      waiting[$!]=$i
    done
    got=
    while [ -z "$got" ] && ((''${#waiting[@]} > 0)); do
      rc=0
      done=
      wait -n -p done "''${!waiting[@]}" || rc=$?
      [ -n "''${done:-}" ] || break
      [ "$rc" != 0 ] || got=''${waiting[$done]}
      unset "waiting[$done]"
    done
    for p in "''${!waiting[@]}"; do
      kill "$p" 2>/dev/null
      wait "$p" 2>/dev/null
    done
    trap - INT TERM HUP QUIT
    [ -z "$got" ] || exec 9<&"''${fds[got]}"
    for fd in "''${fds[@]}"; do
      exec {fd}<&-
    done
    if [ -z "$got" ]; then
      ${logger} -t heavy-lock "gave up after $wait s waiting for $lock (''${#lanes[@]} lanes): $name"
      echo "$name: gave up after $wait s waiting for $lock (''${#lanes[@]} lanes, HEAVY_LOCK_WAIT_MAX), held by the host or another guest's heavy work; not running" >&2
      exit 75
    fi
    waited=$(((''${EPOCHREALTIME/./} - began) / 1000000))
    [ "$waited" = 0 ] || ${logger} -t heavy-lock "waited $waited s for ''${lanes[got]}: $name"
    HEAVY_LOCK_HELD=1 exec "$@"
  '';
  locked = cmd: ''exec ${heavyLane}/bin/heavy-lane ${nix}/bin/${cmd} "$@"'';
in
[
  heavyLane
  (writeShellScriptBin "nix" ''
    ${bound}words=()
    skip=0
    for a in "$@"; do
      if ((skip > 0)); then
        skip=$((skip - 1))
      elif [[ $a == --option || $a == --extra-option ]]; then
        skip=2
      elif [[ $a =~ ^(--extra-experimental-features|--experimental-features|--store|--eval-store|--log-format|--max-jobs|-j|--cores|-I|--include|--builders|--substituters|--extra-substituters)$ ]]; then
        skip=1
      elif [[ $a != -* ]]; then
        words+=("$a")
        ((''${#words[@]} < 2)) || break
      fi
    done
    heavy=
    case "''${words[0]:-} ''${words[1]:-}" in
      "build "* | "eval "* | "flake check" | "derivation show") heavy=1 ;;
      "path-info "*) for a in "$@"; do [[ $a != --derivation ]] || heavy=1; done ;;
    esac
    if [ -z "$heavy" ]; then
      exec ${nix}/bin/nix "$@"
    fi
    ${locked "nix"}
  '')
  (writeShellScriptBin "nix-build" (bound + locked "nix-build"))
  (writeShellScriptBin "nix-instantiate" ''
    ${bound}for a in "$@"; do
      if [[ $a == --parse ]]; then
        exec ${nix}/bin/nix-instantiate "$@"
      fi
    done
    ${locked "nix-instantiate"}
  '')
  (writeShellScriptBin "nix-store" ''
    ${bound}heavy=
    for a in "$@"; do [[ $a != --realise && $a != -r ]] || heavy=1; done
    if [ -z "$heavy" ]; then
      exec ${nix}/bin/nix-store "$@"
    fi
    ${locked "nix-store"}
  '')
]
