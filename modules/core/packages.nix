{
  config,
  pkgs,
  lib,
  ...
}:
let
  hasDesktop = config.sam.desktop.enable;
in
{
  documentation = {
    nixos.enable = false;
    info.enable = false;
    doc.enable = false;
  };

  programs = {
    fuse.userAllowOther = true;
    mtr.enable = true;
  };

  environment.systemPackages =
    with pkgs;
    [
      # Core utilities
      vim
      wget
      curl
      htop
      tmux
      killall
      lm_sensors

      unrar
      unzip
      jq

      # Development
      git
      gh
      fzf
      fd
      ripgrep
      tldr
    ]
    ++ lib.optionals config.sam.profile.devTools [
      claude-code
      devenv
      # nodejs + chromium look desktop-only but stay on headless devTools hosts
      # for agents' browser tooling; the Playwright MCP servers
      # (modules/programs/cli/claude-code/mcp.nix) carry their own store paths. Do not gate behind hasDesktop.
      nodejs
      chromium
    ]
    ++ [ just ]
    # Split around `just` to keep systemPackages order, and so every other host's
    # toplevel, unchanged; nh is an aarch64 cache miss a 1 GiB board cannot build.
    ++ lib.optionals config.sam.profile.devTools [
      # nh wraps nixos-rebuild with a readable TUI and a build diff; nvd is the
      # diff engine it shells out to (and is useful standalone).
      nh
      nvd
    ]
    ++ [
      nix-prefetch-scripts

      appimage-run
      gawk # scripts/bench.sh needs asort and a state machine
    ]
    ++ lib.optionals hasDesktop [
      # Desktop utilities
      xdg-utils
      gnome-disk-utility
      brightnessctl
      pavucontrol
      playerctl
      libnotify
      yad
      wl-clipboard
      grim
      slurp
      hyprpicker
      grimblast
      swappy
      wf-recorder
      cliphist
      awww
    ];
}
