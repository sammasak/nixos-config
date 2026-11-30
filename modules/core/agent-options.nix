# The agent options are declared in ../programs/cli/{herdr,claude-code,cli-tools}/options.nix.
{
  imports = [
    ../programs/cli/herdr/options.nix
    ../programs/cli/claude-code/options.nix
    ../programs/cli/cli-tools/options.nix
  ];
}
