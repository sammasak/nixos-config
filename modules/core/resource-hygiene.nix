{ lib, ... }:
{
  # A cushion before the OOM killer reaches anything important.
  zramSwap = {
    enable = true;
    memoryPercent = 50;
  };

  services.journald.settings.Journal = {
    SystemMaxUse = lib.mkDefault "500M";
    MaxRetentionSec = "1month";
  };

  # User slices only. system.slice is DELIBERATELY left unmanaged: oomd would
  # judge the host services there on cgroup pressure alone, and the ones that
  # matter carry their own MemoryMax and OOMScoreAdjust.
  systemd.oomd.enableUserSlices = true;

  documentation = {
    nixos.enable = false;
    info.enable = false;
    doc.enable = false;
  };
}
