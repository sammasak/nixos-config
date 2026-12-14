# Keyboard-first TUI suite. Desktop-gated: the headless worker never runs an
# interactive dev session, and these grow its closure for nothing.
_: {
  programs = {
    # yazi previews ride ghostty's kitty-graphics protocol.
    yazi = {
      enable = true;
      shellWrapperName = "y";
    };
    lazygit.enable = true;
    zoxide.enable = true;
  };
}
