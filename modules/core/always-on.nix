# Always-on semantics for homelab nodes: never sleep, ignore the lid, the power
# button powers off. Imported by the homelab-agent, homelab-server and
# runtime-host roles, not by base.
{
  services.logind.settings.Login = {
    HandleLidSwitch = "ignore";
    HandleLidSwitchExternalPower = "ignore";
    HandleLidSwitchDocked = "ignore";
    IdleAction = "ignore";
    HandlePowerKey = "poweroff";
  };

  systemd.targets = {
    sleep.enable = false;
    suspend.enable = false;
    hibernate.enable = false;
    hybrid-sleep.enable = false;
  };
}
