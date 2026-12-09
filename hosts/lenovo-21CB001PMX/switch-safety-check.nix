{
  config,
  factsCheck,
  pkgs,
  ...
}:
{
  sam.checks.switch-safety = factsCheck pkgs "switch-safety" ./test-switch-safety.py {
    claudeActivation =
      config.home-manager.users.${config.sam.profile.username}.home.activation.acceptClaudeStartupDialogs.data;
  };
}
