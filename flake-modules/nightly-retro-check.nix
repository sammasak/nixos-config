{ config, lib, ... }:
let
  home = config.flake.nixosConfigurations.lenovo.config.home-manager.users.lukas;
  launcher = lib.head home.systemd.user.services.claude-nightly-retro.Service.ExecStart;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        nightly-retro =
          pkgs.runCommand "nightly-retro"
            {
              nativeBuildInputs = with pkgs; [
                coreutils
                gnused
                jq
              ];
            }
            ''
              mkdir bin
              cat >bin/herdr <<'EOF'
              #!${pkgs.runtimeShell}
              echo "herdr $*" >>"$LOG"
              case "$1 $2" in
                "workspace get") echo '{"result":{"workspace":{"label":"retro-1224"}}}' ;;
                "workspace create") echo '{"result":{"workspace":{"workspace_id":"w42"},"root_pane":{"pane_id":"w42:p1"}}}' ;;
                "agent get") { [ "$3" = "w42:p1" ] && [ "$REGISTER" = 1 ]; } || [ "$3" = "w7:p1" ] ;;
              esac
              EOF
              cat >bin/systemd-run <<'EOF'
              #!${pkgs.runtimeShell}
              printf '%s\n' "$@" >"$RUN"
              EOF
              printf '#!${pkgs.runtimeShell}\n' >bin/sleep
              chmod +x bin/*
              export PATH=$PWD/bin:$PATH LOG=$PWD/log RUN=$PWD/run REGISTER=1
              mkdir -p state/nightly-retro
              echo "w7 w7:p1 retro-1224" >state/nightly-retro/workspaces
              sed -e '/^export PATH=/d' -e 's|${home.xdg.stateHome}|'"$PWD"'/state|g' ${launcher} >launcher
              bash launcher

              grep -qx 'herdr workspace close w7' log
              [ "$(grep -c 'workspace close' log)" = 1 ]
              want=$(printf '%s\n' --user --collect --no-block --service-type=oneshot \
                --unit=claude-nightly-retro-close-w42 \
                -p "ExecStartPost=${pkgs.herdr}/bin/herdr workspace close w42" \
                ${pkgs.herdr}/bin/herdr agent wait w42:p1 --until done --timeout 43200000)
              [ "$(cat run)" = "$want" ] || { echo "waiter: $(cat run)"; exit 1; }

              rm run
              REGISTER=0 bash launcher
              [ ! -e run ] || { echo "waiter started for an unregistered agent: $(cat run)"; exit 1; }
              touch $out
            '';
      };
    };
}
