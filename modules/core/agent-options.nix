# The agent options are declared beside their Home Manager modules, in ../programs/cli/*/options.nix.
{
  imports = [
    ../programs/cli/herdr/options.nix
    ../programs/cli/claude-code/options.nix
    ../programs/cli/cli-tools/options.nix
  ];
}
