{ config, lib, ... }:
let
  s = config.systemd.slices;
  d = config.systemd.services.nix-daemon.serviceConfig;
  mib =
    v:
    if builtins.isInt v then
      v / 1048576
    else
      let
        m = builtins.match "([0-9]+)([MG])" v;
      in
      lib.toInt (builtins.elemAt m 0) * (if builtins.elemAt m 1 == "G" then 1024 else 1);
  held = c: mib c.MemoryMax + mib c.MemorySwapMax;
  quota = q: lib.toInt (lib.removeSuffix "%" q);
  ram = 15928;
  floor = 1536;
  own = 2560;
in
{
  assertions = [
    {
      assertion =
        d.Slice == "heavy.slice"
        && held s.heavy.sliceConfig + held s.environments.sliceConfig + floor + own <= ram;
      message = "hosts/msi-ms7758: the memory caps that can all be full at once, heavy.slice (nix-daemon's builds and the heavy lanes) and environments.slice (the slots), each with its swap, leave less than ${toString floor}M (NodeMemoryAvailableLow's floor) and ${toString own}M for the host's own of its ${toString ram}M; it reset at 0.25G on 30 Dec (#2469).";
    }
    {
      assertion = quota d.CPUQuota + quota s.environments.sliceConfig.CPUQuota <= 600;
      message = "hosts/msi-ms7758: nix-daemon's CPUQuota (max-jobs x cores) and the slots' take more than 6 of its 8 threads; at 8 it read 104 to 105 °C, its critical mark (#2469).";
    }
  ];
}
