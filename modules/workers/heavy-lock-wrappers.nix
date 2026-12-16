{
  writeShellScriptBin,
  nix,
  heavyLock,
}:
let
  locked = "HEAVY_LOCK_WAIT_MAX=\${HEAVY_LOCK_WAIT_MAX:-1800} exec ${heavyLock}";
in
[
  (writeShellScriptBin "nix" ''
    words=()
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
    case "''${words[0]:-} ''${words[1]:-}" in
      "build "* | "eval "* | "flake check" | "derivation show")
        ${locked} ${nix}/bin/nix "$@"
        ;;
      "path-info "*)
        for a in "$@"; do [[ $a != --derivation ]] || ${locked} ${nix}/bin/nix "$@"; done
        ;;
    esac
    exec ${nix}/bin/nix "$@"
  '')
  (writeShellScriptBin "nix-build" ''${locked} ${nix}/bin/nix-build "$@"'')
  (writeShellScriptBin "nix-instantiate" ''${locked} ${nix}/bin/nix-instantiate "$@"'')
  (writeShellScriptBin "nix-store" ''
    for a in "$@"; do
      [[ $a != --realise && $a != -r ]] || ${locked} ${nix}/bin/nix-store "$@"
    done
    exec ${nix}/bin/nix-store "$@"
  '')
]
