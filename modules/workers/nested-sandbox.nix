{ lib, pkgs, ... }:
let
  remountProc = pkgs.writeText "remount-proc.sh" ''
    read -r _pid _ < /proc/self/stat
    [ "$_pid" = "$$" ] || ${pkgs.util-linux}/bin/mount -t proc -o subset=pid proc /proc 2>/dev/null || :
    unset _pid
  '';

  bwrapSubsetProc = pkgs.writeShellApplication {
    name = "bwrap-subset-proc";
    runtimeInputs = [ pkgs.bubblewrap ];
    text = ''
      split=0
      for ((i = 1; i <= $#; i++)); do
        if [[ ''${!i} == -- ]]; then split=$i; break; fi
      done
      args=() armed=0
      for ((i = 1; i <= $#; i++)); do
        a=''${!i} j=$((i + 1))
        if (( split > 0 && i < split )) && [[ $a == --proc && ''${!j-} == /proc ]]; then
          args+=(--uid 0 --gid 0 --bind /proc /proc --cap-add CAP_SYS_ADMIN --cap-add CAP_SETPCAP --cap-add CAP_SETFCAP)
          armed=1; i=$j
        elif (( armed == 1 && i == split )); then
          args+=(-- ${pkgs.bash}/bin/bash -p -c '${pkgs.util-linux}/bin/mount -t proc -o subset=pid proc /proc && exec ${pkgs.util-linux}/bin/setpriv --no-new-privs --bounding-set=-all,+setfcap --inh-caps=-all --ambient-caps=-all "$@"' bash)
          armed=2
        else
          args+=("$a")
        fi
      done
      if (( armed == 1 )); then
        echo "bwrap-subset-proc: rewrote --proc but found no command separator" >&2
        exit 1
      fi
      if (( armed == 2 )); then export BASH_ENV=${remountProc}; fi
      exec bwrap "''${args[@]}"
    '';
  };

  crunSubsetPid = pkgs.writeShellApplication {
    name = "crun-subset-pid";
    runtimeInputs = [
      pkgs.jq
      pkgs.crun
    ];
    text = ''
      bundle=$PWD sub=
      for ((i = 1; i <= $#; i++)); do
        a=''${!i}
        case $a in
          --root|--log|--log-format|--cgroup-manager) i=$((i + 1)) ;;
          -b|--bundle) j=$((i + 1)); bundle=''${!j}; i=$j ;;
          --bundle=*) bundle=''${a#*=} ;;
          -*) ;;
          *) [[ -n $sub ]] || sub=$a ;;
        esac
      done
      if [[ $sub == create || $sub == run ]]; then
        if ! jq '(.mounts[]? | select(.destination == "/proc" and .type == "proc").options) |= (. + ["subset=pid"] | unique)' \
          "$bundle/config.json" > "$bundle/config.json.new"; then
          echo "crun-subset-pid: cannot add subset=pid to $bundle/config.json" >&2
          exit 1
        fi
        mv "$bundle/config.json.new" "$bundle/config.json"
      fi
      exec crun "$@"
    '';
  };
in
{
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    sandbox.bwrapPath = lib.getExe bwrapSubsetProc;
  };

  virtualisation.podman.enable = true;
  virtualisation.containers = {
    storage.settings.storage.driver = "vfs";
    containersConf.settings.engine = {
      cgroup_manager = "cgroupfs";
      events_logger = "file";
      runtime = "crun";
      runtimes.crun = [ (lib.getExe crunSubsetPid) ];
    };
  };
}
