{
  imports = [ ../../modules/homelab/exec-pool-runner.nix ];

  sam.memory.expendable."environments.slice" =
    "the pool's slots, claiming only at night while the owner is off lenovo";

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
    pool.expendable = 500;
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
