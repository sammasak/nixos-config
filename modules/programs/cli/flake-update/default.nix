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
      input=''${1:-nixpkgs} base=''${2:-origin/main} flake=''${3:-} branch=''${4:-lane/nixpkgs-$(date +%G-W%V)}
      if [ "$input" != nixpkgs ] && { [ -z "$flake" ] || [ -z "''${4:-}" ]; }; then
        echo "flake-update: an app pin needs NAME BASE FLAKE BRANCH" >&2
        exit 2
      fi

      if [ ! -d "$repo/.git" ]; then
        echo "flake-update: $repo is not a git checkout, nothing to do"
        exit 0
      fi

      if git -C "$repo" ls-remote --exit-code --heads origin "$branch" >/dev/null; then
        echo "flake-update: $branch already exists, nothing to do"
        exit 0
      fi

      git -C "$repo" fetch -q origin main
      tree=$(mktemp -d)
      trap 'git -C "$repo" worktree remove --force "$tree"' EXIT
      git -C "$repo" worktree add -q --detach "$tree" "$base"
      [ ! -e "$repo/.pre-commit-config.yaml" ] || ln -s "$(readlink -f "$repo/.pre-commit-config.yaml")" "$tree/.pre-commit-config.yaml"

      if [ "$input" = nixpkgs ]; then
        nix flake update --flake "$tree" nixpkgs
        subject="flake: weekly nixpkgs update"
      else
        cp "$flake" "$tree/flake.nix"
        nix flake lock "$tree"
        subject="flake: $input -> ''${branch##*-}"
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
      Description = "The nixpkgs lock update, pushed as lane/nixpkgs-<ISO week>; nixpkgs-weekly-lane runs it";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${flakeUpdate}/bin/nixos-config-flake-update";
    };
  };
}
