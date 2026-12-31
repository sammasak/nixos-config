{
  writeShellScriptBin,
  nix,
  flock,
  logger,
  heap ? null,
}:
let
  bound = if heap == null then "" else "export GC_MAXIMUM_HEAP_SIZE=${heap}\n";
  locked = cmd: ''
    lock=''${HEAVY_LOCK:-/run/work-locks/heavy-work.lock}
    if [ -n "''${HEAVY_LOCK_HELD:-}" ] || [ -n "''${NIXOS_QA_LOCKED:-}" ] || [ ! -e "$lock" ]; then
      exec ${nix}/bin/${cmd} "$@"
    fi
    gate=''${lock%/*}/scheduled-gate.lock
    pid=$$
    while [ "$pid" -gt 1 ]; do
      for fd in /proc/"$pid"/fd/*; do
        if [[ ($fd -ef $lock || $fd -ef $gate) && $(<"/proc/$pid/fdinfo/''${fd##*/}") == *$'\n'lock:* ]]; then
          HEAVY_LOCK_HELD=1 exec ${nix}/bin/${cmd} "$@"
        fi
      done
      read -r line 2>/dev/null </proc/"$pid"/stat || break
      read -r _ pid _ <<<"''${line##*) }"
    done
    wait=''${HEAVY_LOCK_WAIT_MAX:-7200}
    exec 9<"$lock"
    began=''${EPOCHREALTIME/./}
    if [ "$wait" = 0 ]; then
      ${flock} 9
    elif ! ${flock} -w "$wait" 9; then
      ${logger} -t heavy-lock "gave up after $wait s waiting for $lock: ${cmd}"
      echo "${cmd}: gave up after $wait s waiting for $lock (HEAVY_LOCK_WAIT_MAX), held by the host or another guest's heavy work; not running" >&2
      exit 75
    fi
    waited=$(((''${EPOCHREALTIME/./} - began) / 1000000))
    [ "$waited" = 0 ] || ${logger} -t heavy-lock "waited $waited s for $lock: ${cmd}"
    HEAVY_LOCK_HELD=1 exec ${nix}/bin/${cmd} "$@"
  '';
in
[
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
  (writeShellScriptBin "nix-instantiate" (bound + locked "nix-instantiate"))
  (writeShellScriptBin "nix-store" ''
    ${bound}heavy=
    for a in "$@"; do [[ $a != --realise && $a != -r ]] || heavy=1; done
    if [ -z "$heavy" ]; then
      exec ${nix}/bin/nix-store "$@"
    fi
    ${locked "nix-store"}
  '')
]
