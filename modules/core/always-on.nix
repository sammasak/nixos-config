# Always-on semantics for homelab nodes: never sleep, ignore the lid,
# power button still works. Imported by the homelab-agent,
# homelab-server and runtime-host roles, so every host but naked-pi.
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
