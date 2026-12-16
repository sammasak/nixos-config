# Every host keeps the resource, kernel-hardening and documentation-off floor (kptr_restrict is upstream's default); three seeds prove each predicate can fail.
{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  sysctls = {
    "kernel.dmesg_restrict" = 1;
    "kernel.kptr_restrict" = 1;
    "kernel.yama.ptrace_scope" = 1;
  };
  broken = c: {
    zram = !c.zramSwap.enable || c.zramSwap.swapDevices < 1;
    oomd =
      c.systemd.oomd.enableSystemSlice
      || (c.systemd.slices.user.sliceConfig.ManagedOOMMemoryPressure or null) != "kill";
    journald =
      builtins.match "0[a-z]*|infinity|" (
        toString (c.services.journald.settings.Journal.MaxRetentionSec or null)
      ) != null
      || (c.services.journald.settings.Journal.SystemMaxUse or null) == null;
    sysctl = lib.any (k: (c.boot.kernel.sysctl.${k} or null) != sysctls.${k}) (lib.attrNames sysctls);
    documentation = lib.any (d: c.documentation.${d}.enable) [
      "nixos"
      "info"
      "doc"
    ];
  };
  failures = c: lib.attrNames (lib.filterAttrs (_: lib.id) (broken c));
  seed = modules: (hosts.acer-swift.extendModules { modules = [ modules ]; }).config;
  seeds = map seed [
    {
      zramSwap.enable = lib.mkForce false;
      systemd.oomd.enableSystemSlice = true;
      services.journald.settings.Journal.MaxRetentionSec = "infinity";
      boot.kernel.sysctl."kernel.kptr_restrict" = lib.mkForce 0;
      documentation.info.enable = lib.mkForce true;
    }
    {
      zramSwap.swapDevices = 0;
      systemd.oomd.enableUserSlices = lib.mkForce false;
      services.journald.settings.Journal.SystemMaxUse = lib.mkForce null;
      boot.kernel.sysctl."kernel.yama.ptrace_scope" = lib.mkForce 0;
      documentation.doc.enable = lib.mkForce true;
    }
    {
      zramSwap.enable = lib.mkForce false;
      systemd.oomd.enableSystemSlice = true;
      services.journald.settings.Journal.SystemMaxUse = lib.mkForce null;
      boot.kernel.sysctl."kernel.dmesg_restrict" = lib.mkForce 0;
      documentation.nixos.enable = lib.mkForce true;
    }
  ];
  report = lib.mapAttrs (_: h: failures h.config) hosts;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        resource-hygiene =
          assert lib.assertMsg (lib.all (f: f == [ ]) (
            lib.attrValues report
          )) "resource-hygiene: a host lost its floor: ${builtins.toJSON report}";
          assert lib.assertMsg (lib.all (
            s: failures s == lib.attrNames (broken s)
          ) seeds) "resource-hygiene: a seeded break was not caught: ${builtins.toJSON (map failures seeds)}";
          pkgs.writeText "resource-hygiene" (builtins.toJSON report);
      };
    };
}
