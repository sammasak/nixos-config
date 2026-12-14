{ config, pkgs, ... }:
let
  dir = "${config.home.homeDirectory}/.claude/projects/-home-${config.home.username}/memory";
  memorySync = pkgs.writeShellApplication {
    name = "claude-memory-sync";
    runtimeInputs = with pkgs; [
      coreutils
      git
      openssh
    ];
    text = ''
      cd ${dir}
      if [ -z "$(git status --porcelain)" ]; then
        echo "memory-sync: clean"
        exit 0
      fi
      git add -A
      secrets='gh[opsu]_[A-Za-z0-9]{20,}|tk_[A-Za-z0-9]{20,}|AGE-SECRET-KEY-|-----BEGIN [A-Z ]*PRIVATE KEY-----|sk-ant-'
      rc=0
      hits=$(git grep --cached -lE "$secrets") || rc=$?
      if [ "$rc" -ne 1 ]; then
        git reset -q
        echo "memory-sync: refused (git grep $rc), secret pattern in: $(echo "$hits" | tr '\n' ' ')"
        exit 1
      fi
      git -c user.name=sammasak -c user.email=23168291+sammasak@users.noreply.github.com commit -q -m "memory: $(date -u +%F)"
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
