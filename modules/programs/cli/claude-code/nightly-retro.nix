{
  config,
  lib,
  pkgs,
  ...
}:
let
  state = "${config.xdg.stateHome}/nightly-retro/workspaces";
  proxyEnv = lib.getAttrs [
    "ANTHROPIC_BASE_URL"
    "CLAUDE_CODE_OAUTH_TOKEN"
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"
  ] config.home.sessionVariables;
  agent = pkgs.writeShellApplication {
    name = "claude-nightly-retro-agent";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      ${lib.toShellVars proxyEnv}
      export ${lib.concatStringsSep " " (lib.attrNames proxyEnv)}
      exec -a claude claude --model claude-fable-5-1 --permission-mode plan \
        --allowedTools=Bash,Read,Grep,Glob,WebFetch,WebSearch,Agent "$(cat ${./nightly-retro.md})"
    '';
  };
  launcher = pkgs.writeShellApplication {
    name = "claude-nightly-retro";
    runtimeInputs = with pkgs; [
      coreutils
      herdr
      jq
      systemd
    ];
    text = ''
      mkdir -p "$(dirname ${state})"
      touch ${state}
      kept=()
      while read -r workspace pane label; do
        [ -n "$label" ] || continue
        current=$(herdr workspace get "$workspace" 2>/dev/null | jq -r '.result.workspace.label // empty' || true)
        if [ "$current" != "$label" ] || [[ $label != retro-* ]]; then
          echo "nightly-retro: $workspace is no longer $label, dropped without closing"
        elif herdr agent get "$pane" >/dev/null 2>&1 \
          && ! herdr agent wait "$pane" --until idle --until "done" --timeout 5000 >/dev/null 2>&1; then
          echo "nightly-retro: $label ($workspace) is not idle, kept"
          kept+=("$workspace $pane $label")
        else
          if herdr workspace close "$workspace" >/dev/null; then
            echo "nightly-retro: closed $label ($workspace)"
          else
            echo "nightly-retro: could not close $label ($workspace), dropped"
          fi
        fi
      done <${state}
      : >${state}
      for k in "''${kept[@]}"; do
        echo "$k" >>${state}
      done

      label="retro-$(date +%m%d)"
      if herdr agent get "$label" >/dev/null 2>&1; then
        label="$label-$(date +%H%M)"
      fi
      created=$(herdr workspace create --label "$label" --cwd ${config.home.homeDirectory} --no-focus)
      workspace=$(jq -r '.result.workspace.workspace_id' <<<"$created")
      pane=$(jq -r '.result.root_pane.pane_id' <<<"$created")
      if [ -z "$pane" ] || [ "$pane" = null ]; then
        echo "nightly-retro: herdr workspace create gave no pane: $created"
        exit 1
      fi
      echo "$workspace $pane $label" >>${state}
      herdr pane run "$pane" "${agent}/bin/claude-nightly-retro-agent"
      for _ in $(seq 60); do
        herdr agent get "$pane" >/dev/null 2>&1 && break
        sleep 1
      done
      if herdr agent get "$pane" >/dev/null 2>&1 && herdr agent rename "$pane" "$label" >/dev/null; then
        echo "nightly-retro: $label started in $pane"
      else
        echo "nightly-retro: no agent registered in $pane within 60 s, left unnamed; the retro still runs"
      fi
      if herdr agent get "$pane" >/dev/null 2>&1 \
        && systemd-run --user --collect --no-block --service-type=oneshot \
          --unit="claude-nightly-retro-close-$workspace" \
          -p "ExecStartPost=${pkgs.herdr}/bin/herdr workspace close $workspace" \
          ${pkgs.herdr}/bin/herdr agent wait "$pane" --until "done" --timeout 43200000; then
        echo "nightly-retro: $label ($workspace) closes once $pane is done"
      fi
    '';
  };
in
{
  home.packages = [ launcher ];

  systemd.user.services.claude-nightly-retro = {
    Unit = {
      Description = "Nightly Fable retro in a Herdr workspace";
      After = [ "herdr.service" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${launcher}/bin/claude-nightly-retro";
    };
  };

  systemd.user.timers.claude-nightly-retro = {
    Unit.Description = "23:00 claude-nightly-retro";
    Timer = {
      OnCalendar = "*-*-* 23:00:00";
      Persistent = false;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
