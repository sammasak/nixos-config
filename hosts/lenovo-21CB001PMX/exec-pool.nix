{
  imports = [
    ../../modules/homelab/exec-pool-runner.nix
    (
      { config, lib, ... }:
      let
        slots = map (n: "pool${toString n}") (lib.range 1 config.homelab.execPool.slots);
      in
      {
        systemd.slices.environments.sliceConfig = {
          MemoryHigh = "9G";
          MemorySwapMax = lib.mkForce "2G";
          CPUWeight = 50;
        };
        systemd.services =
          lib.genAttrs (map (n: "container@${n}") slots) (_: {
            serviceConfig.OOMScoreAdjust = 500;
          })
          //
            lib.genAttrs
              (
                [
                  "dev-env-egress"
                  "dev-env-records"
                  "dev-env-records@"
                  "dev-env-reset@"
                  "exec-pool-exec@"
                  "exec-pool-push-filter"
                  "nav-metrics-guest@"
                ]
                ++ lib.concatMap (n: [
                  "exec-pool-runner-${n}"
                  "shunt-metrics-guest-${n}"
                  "worker-${n}"
                ]) slots
              )
              (_: {
                serviceConfig = {
                  Slice = "environments.slice";
                  OOMScoreAdjust = 500;
                };
              });
        sam.memory.expendable."environments.slice" =
          "the pool's slots, claiming only at night while the owner is off lenovo";
      }
    )
  ];

  homelab.execPool = {
    enable = true;
    roles = [ "runner" ];
    slots = 2;
    agents = [ "claude" ];
    queueListener = "exec-pool-db";
    monitoring = true;
    ownRefsOnly = true;
    slot.privateUsers = true;
    claimWindow = {
      start = "21:00";
      end = "08:30";
    };
  };

  services.devEnvironments = {
    prefix = "lenovo";
    pool.memory = "10G";
    blockedNetworks = [
      "10.0.0.0/8"
      "172.16.0.0/12"
      "192.168.0.0/16"
      "169.254.0.0/16"
      "100.64.0.0/10"
    ];
  };

  networking = {
    nat.enable = true;
    networkmanager.unmanaged = [ "interface-name:ve-*" ];
  };
  boot.enableContainers = true;
}
