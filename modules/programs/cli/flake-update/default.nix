{
  lib,
  osConfig,
  pkgs,
  ...
}:
let
  flakeUpdate = pkgs.writeShellApplication {
    name = "nixos-config-flake-update";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.git
      pkgs.nix
    ];
    text = ''
      repo="$HOME/nixos-config"
      dry=()
      [ "''${1:-}" != --dry-run ] || dry=(--dry-run)

      if [ ! -d "$repo/.git" ]; then
        echo "flake-update: $repo is not a git checkout, nothing to do"
        exit 0
      fi

      branch="pool/nixpkgs-$(date +%G-W%V)"
      if git -C "$repo" ls-remote --exit-code --heads origin "$branch" >/dev/null; then
        echo "flake-update: $branch already exists, nothing to do"
        exit 0
      fi

      git -C "$repo" fetch -q origin main
      tree=$(mktemp -d)
      trap 'git -C "$repo" worktree remove --force "$tree"' EXIT
      git -C "$repo" worktree add -q --detach "$tree" origin/main
      [ ! -e "$repo/.pre-commit-config.yaml" ] || ln -s "$(readlink -f "$repo/.pre-commit-config.yaml")" "$tree/.pre-commit-config.yaml"

      nix flake update --flake "$tree" nixpkgs

      if git -C "$tree" diff --quiet -- flake.lock; then
        echo "flake-update: lock is already current, nothing to push"
        exit 0
      fi

      git -C "$tree" commit -q -m "flake: weekly nixpkgs update" -m "Why: keep the inputs current; the coordinator opens the PR." flake.lock
      git -C "$tree" push "''${dry[@]}" origin "HEAD:refs/heads/$branch"
      echo "flake-update: ''${dry[*]:+(dry run) }pushed $branch at $(git -C "$tree" rev-parse HEAD); open its PR against main"
    '';
  };
in
lib.mkIf (osConfig.networking.hostName == osConfig.sam.fleet.deployer) {
  home.packages = [ flakeUpdate ];

  systemd.user.services.nixos-config-flake-update = {
    Unit = {
      Description = "Weekly nixpkgs lock update, pushed as a pool/ branch";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${flakeUpdate}/bin/nixos-config-flake-update";
    };
  };

  systemd.user.timers.nixos-config-flake-update = {
    Unit = {
      Description = "Weekly nixpkgs lock update, pushed as a pool/ branch";
    };
    Timer = {
      OnCalendar = "Sun 05:00";
      Persistent = true;
      RandomizedDelaySec = "30m";
      Unit = "nixos-config-flake-update.service";
    };
    Install = {
      WantedBy = [ "timers.target" ];
    };
  };
}
