{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  wired = lib.all (
    name:
    lib.elem "timers.target" (acer.systemd.timers."${name}-backup".wantedBy or [ ])
    && acer.homelab.backupMetrics.jobs."${name}-backup" or null == "scratch_restore"
  ) (lib.attrNames acer.homelab.sqliteBackups);
in
{
  x86Checks.sqlite-backup =
    { pythonCheck, ... }:
    assert lib.assertMsg
      (
        lib.attrNames acer.homelab.sqliteBackups == [
          "llm-gateway"
          "open-webui"
        ]
        && wired
      )
      "sqlite-backup-check: acer-swift must back up llm-gateway and open-webui from a timer, with backup metrics";
    pythonCheck "sqlite-backup" { scripts.sqlite-backup = [ ]; };
}
