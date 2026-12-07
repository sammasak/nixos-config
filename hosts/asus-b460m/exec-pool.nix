{
  imports = [ ../../modules/homelab/exec-pool-runner.nix ];

  homelab.execPool = {
    enable = false;
    roles = [ ];
    slots = 1;
    agents = [ "pi" ];
    queueListener = "exec-pool-db";
    ownRefsOnly = true;
    slot.privateUsers = true;
  };
}
