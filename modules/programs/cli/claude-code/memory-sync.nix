{ config, pkgs, ... }:
let
  dir = "${config.home.homeDirectory}/.claude/projects/-home-${config.home.username}/memory";
  memorySync = pkgs.writeShellApplication {
    name = "claude-memory-sync";
    runtimeInputs = with pkgs; [
      coreutils
      gawk
      git
      openssh
    ];
    text = ''
      cd ${dir}
      if [ -n "$(git status --porcelain)" ]; then
        git add -A
        secrets='gh[opsu]_[A-Za-z0-9]{20,}|tk_[A-Za-z0-9]{20,}|AGE-SECRET-KEY-|-----BEGIN [A-Z ]*PRIVATE KEY-----|sk-ant-'
        hits=$(git diff --cached --no-ext-diff --no-textconv -U0 --text --no-color --no-prefix |
          awk -v re="$secrets" '/^diff --git /{h=1} h && /^\+\+\+ /{f=substr($0,5); sub(/\t$/, "", f); next} /^@@/{h=0; next} !h && /^\+/ && $0 ~ re && !seen[f]++ {printf "%s ", f}')
        if [ -n "$hits" ]; then
          git reset -q
          echo "memory-sync: refused, secret pattern added in: $hits"
          exit 1
        fi
        git -c user.name=sammasak -c user.email=23168291+sammasak@users.noreply.github.com commit -q -m "memory: $(date -u +%F)"
      fi
      if ! ahead=$(git rev-list --count '@{upstream}..HEAD' 2>/dev/null); then
        echo "memory-sync: branch $(git branch --show-current) has no upstream; set one with git push -u origin HEAD"
        exit 1
      fi
      if [ "$ahead" -eq 0 ]; then
        echo "memory-sync: clean"
        exit 0
      fi
      git push -q
      echo "memory-sync: pushed $(git rev-parse --short HEAD)"
    '';
  };
in
{
  home.packages = [ memorySync ];

  systemd.user.services.claude-memory-sync = {
    Unit.Description = "Commit and push Claude's auto-memory";
    Service = {
      Type = "oneshot";
      ExecStart = "${memorySync}/bin/claude-memory-sync";
    };
  };

  systemd.user.timers.claude-memory-sync = {
    Unit.Description = "Hourly claude-memory-sync";
    Timer = {
      OnCalendar = "hourly";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
