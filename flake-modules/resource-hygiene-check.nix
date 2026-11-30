# Every host keeps resource-hygiene.nix's and kernel-hardening.nix's floor; a seeded break proves the check can fail.
{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  broken = c: {
    zram = !c.zramSwap.enable || c.services.zram-generator.settings.zram0.zram-size != "50 / 100 * ram";
    oomd =
      !c.systemd.oomd.enable
      || c.systemd.oomd.enableSystemSlice
      || c.systemd.slices.user.sliceConfig.ManagedOOMMemoryPressure or null != "kill";
    journald =
      c.services.journald.settings.Journal.MaxRetentionSec or null != "1month"
      || !(c.services.journald.settings.Journal ? SystemMaxUse);
    sysctl = lib.any (k: c.boot.kernel.sysctl.${k} or null != 1) [
      "kernel.dmesg_restrict"
      "kernel.kptr_restrict"
      "kernel.yama.ptrace_scope"
    ];
  };
  failures = c: lib.attrNames (lib.filterAttrs (_: lib.id) (broken c));
  seeded =
    (hosts.acer-swift.extendModules {
      modules = [
        {
          zramSwap.enable = lib.mkForce false;
          systemd.oomd.enableSystemSlice = true;
          services.journald.settings.Journal.MaxRetentionSec = lib.mkForce "1week";
          boot.kernel.sysctl."kernel.kptr_restrict" = lib.mkForce 0;
        }
      ];
    }).config;
  report = lib.mapAttrs (_: h: failures h.config) hosts;
in
{
  x86Checks.resource-hygiene =
    { pkgs, ... }:
    assert lib.assertMsg (lib.all (f: f == [ ]) (
      lib.attrValues report
    )) "resource-hygiene: a host lost its floor: ${builtins.toJSON report}";
    assert lib.assertMsg (
      failures seeded == lib.attrNames (broken seeded)
    ) "resource-hygiene: the seeded break was not caught: ${builtins.toJSON (failures seeded)}";
    pkgs.writeText "resource-hygiene" (builtins.toJSON report);
}
