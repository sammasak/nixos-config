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
      [ "''${1:-}" != --dry-run ] || { dry=(--dry-run); shift; }
      input=''${1:-nixpkgs} rev=''${2:-}

      if [ ! -d "$repo/.git" ]; then
        echo "flake-update: $repo is not a git checkout, nothing to do"
        exit 0
      fi

      branch="pool/nixpkgs-$(date +%G-W%V)"
      if [ "$input" != nixpkgs ]; then
        [[ "$rev" =~ ^[0-9a-f]{40}$ ]] || { echo "flake-update: $input needs a 40-hex rev, got '$rev'" >&2; exit 2; }
        branch="pool/$input-''${rev:0:12}"
      fi
      if git -C "$repo" ls-remote --exit-code --heads origin "$branch" >/dev/null; then
        echo "flake-update: $branch already exists, nothing to do"
        exit 0
      fi

      git -C "$repo" fetch -q origin main
      tree=$(mktemp -d)
      trap 'git -C "$repo" worktree remove --force "$tree"' EXIT
      git -C "$repo" worktree add -q --detach "$tree" origin/main
      [ ! -e "$repo/.pre-commit-config.yaml" ] || ln -s "$(readlink -f "$repo/.pre-commit-config.yaml")" "$tree/.pre-commit-config.yaml"

      if [ "$input" = nixpkgs ]; then
        nix flake update --flake "$tree" nixpkgs
        subject="flake: weekly nixpkgs update"
      else
        old=$(sed -nE "s/^ *$input\.url = \"git\+[^\"]*[?&]rev=([0-9a-f]{40})\";$/\1/p" "$tree/flake.nix")
        [ -n "$old" ] || { echo "flake-update: $input is not pinned by rev in flake.nix" >&2; exit 2; }
        sed -i "s/$old/$rev/g" "$tree/flake.nix"
        nix flake lock --flake "$tree"
        subject="flake: $input ''${old:0:8} -> ''${rev:0:8}"
      fi

      if git -C "$tree" diff --quiet -- flake.nix flake.lock; then
        echo "flake-update: lock is already current, nothing to push"
        exit 0
      fi

      git -C "$tree" commit -q -m "$subject" -m "Why: keep the inputs current; the coordinator opens the PR." flake.nix flake.lock
      git -C "$tree" push "''${dry[@]}" origin "HEAD:refs/heads/$branch"
      echo "flake-update: ''${dry[*]:+(dry run) }pushed $branch at $(git -C "$tree" rev-parse HEAD); open its PR against main"
    '';
  };
in
lib.mkIf (osConfig.networking.hostName == osConfig.sam.fleet.deployer) {
  home.packages = [ flakeUpdate ];

  systemd.user.services.nixos-config-flake-update = {
    Unit = {
      Description = "The nixpkgs lock update, pushed as pool/nixpkgs-<ISO week>; nixpkgs-weekly-lane runs it";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${flakeUpdate}/bin/nixos-config-flake-update";
    };
  };
}
