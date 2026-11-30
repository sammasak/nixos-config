# Every host keeps resource-hygiene.nix's and kernel-hardening.nix's floor; two seeded breaks prove each predicate can fail.
{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  retention =
    (import ../modules/core/resource-hygiene.nix { inherit lib; })
    .services.journald.settings.Journal.MaxRetentionSec;
  sysctls = (import ../modules/core/kernel-hardening.nix).boot.kernel.sysctl // {
    "kernel.kptr_restrict" = 1;
  };
  broken = c: {
    zram = !c.zramSwap.enable || c.zramSwap.memoryPercent != 50;
    oomd =
      !c.systemd.oomd.enable
      || c.systemd.oomd.enableSystemSlice
      || c.systemd.slices.user.sliceConfig.ManagedOOMMemoryPressure or null != "kill";
    journald =
      c.services.journald.settings.Journal.MaxRetentionSec or null != retention
      || c.services.journald.settings.Journal.SystemMaxUse or null == null;
    sysctl = lib.any (k: c.boot.kernel.sysctl.${k} or null != sysctls.${k}) (lib.attrNames sysctls);
    documentation = lib.any (d: c.documentation.${d}.enable) [
      "nixos"
      "info"
      "doc"
    ];
  };
  failures = c: lib.attrNames (lib.filterAttrs (_: lib.id) (broken c));
  seed = modules: ((lib.head (lib.attrValues hosts)).extendModules { modules = [ modules ]; }).config;
  seeds = map seed [
    {
      zramSwap.enable = lib.mkForce false;
      systemd.oomd.enableSystemSlice = true;
      services.journald.settings.Journal.MaxRetentionSec = lib.mkForce "1week";
      boot.kernel.sysctl."kernel.kptr_restrict" = lib.mkForce 0;
      documentation.info.enable = lib.mkForce true;
    }
    {
      zramSwap.memoryPercent = lib.mkForce 25;
      systemd.oomd.enableUserSlices = lib.mkForce false;
      services.journald.settings.Journal.SystemMaxUse = lib.mkForce null;
      boot.kernel.sysctl."kernel.yama.ptrace_scope" = lib.mkForce 0;
      documentation.doc.enable = lib.mkForce true;
    }
  ];
  report = lib.mapAttrs (_: h: failures h.config) hosts;
in
{
  x86Checks.resource-hygiene =
    { pkgs, ... }:
    assert lib.assertMsg (lib.all (f: f == [ ]) (
      lib.attrValues report
    )) "resource-hygiene: a host lost its floor: ${builtins.toJSON report}";
    assert lib.assertMsg (lib.all (
      s: failures s == lib.attrNames (broken s)
    ) seeds) "resource-hygiene: a seeded break was not caught: ${builtins.toJSON (map failures seeds)}";
    pkgs.writeText "resource-hygiene" (builtins.toJSON report);
}
