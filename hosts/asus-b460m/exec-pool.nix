{
  imports = [ ../../modules/homelab/exec-pool-runner.nix ];

  homelab.execPool = {
    enable = true;
    roles = [ "runner" ];
    slots = 2;
    agents = [ "pi" ];
    modelless = false;
    capabilities = [ "paddock" ];
    light = {
      slots = 1;
      memory = "2G";
      cpu = 2;
      cpuQuota = "400%";
      agents = [ "claude" ];
      reservedFor = "paddock";
    };
    queueListener = "exec-pool-db";
    ownRefsOnly = true;
    slot.privateUsers = true;
  };
}
