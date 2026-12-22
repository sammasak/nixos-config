{ config, pkgs, ... }:
let
  # Mirrors the starship prompt (directory, git branch) plus model and context use.
  statusline = pkgs.writeShellScript "claude-statusline" ''
    input=$(cat)
    jq=${pkgs.jq}/bin/jq
    dir=$(echo "$input" | $jq -r '.workspace.current_dir // .cwd')
    model=$(echo "$input" | $jq -r '.model.display_name')
    used=$(echo "$input" | $jq -r '.context_window.used_percentage // empty')
    limits=$(echo "$input" | $jq -c '.rate_limits // empty')
    if [ -n "$limits" ]; then
      cache=$HOME/.cache/claude-code
      tmp=$cache/rate-limits.json.$$
      { mkdir -p "$cache" && printf '%s\n' "$limits" > "$tmp" && mv -f "$tmp" "$cache/rate-limits.json"; } \
        || rm -f "$tmp"
    fi 2>/dev/null
    br=$(GIT_OPTIONAL_LOCKS=0 git -C "$dir" symbolic-ref --short HEAD 2>/dev/null \
      || GIT_OPTIONAL_LOCKS=0 git -C "$dir" rev-parse --short HEAD 2>/dev/null)
    printf '\033[36m%s\033[0m' "''${dir/#$HOME/\~}"
    [ -n "$br" ] && printf ' on \033[35m%s\033[0m' "$br"
    printf ' \033[2m%s\033[0m' "$model"
    [ -n "$used" ] && printf ' \033[33mctx %.0f%%\033[0m' "$used"
    echo
  '';
in
{
  home.file.".claude/statusline".source = statusline;

  programs = {
    claude-code.settings.statusLine = {
      type = "command";
      command = "${config.home.homeDirectory}/${config.home.file.".claude/statusline".target}";
    };

    # Auto-approve with destructive classes carved out: deny wins over allow,
    # and a denied call is refused outright (deny rules never prompt).
    claude-code.settings.permissions = {
      allow = [
        "Read"
        "Write"
        "Edit"
        "Bash"
        "Glob"
        "Grep"
        "WebFetch"
        "WebSearch"
      ];
      deny = [
        # Prefix-only coarse backstop; cleverer spellings and all fs deletion
        # (deny cannot be approved, and a root-rm prefix refuses legit deep deletes) are validate-bash's.
        "Bash(git push --force:*)"
        "Bash(git push -f:*)"
        "Bash(git push --no-verify:*)"
      ];
    };

    # Bound agent sessions on both laptops so coding tools remain useful without
    # allowing an agent or build to make the interactive desktop unusable.
    fish.functions = {
      agent-run = ''
        set -l command $argv[1]
        set -e argv[1]
        systemd-run --user --scope --quiet \
          -p CPUWeight=50 -p CPUQuota=400% -p MemoryHigh=4G -p MemoryMax=5G \
          -p IOWeight=50 -- $command $argv
      '';
      ccap = ''
        agent-run claude $argv
      '';
      codexcap = ''
        agent-run codex $argv
      '';
    };
  };
}
