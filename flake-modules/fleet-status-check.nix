{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/fleet-status-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  seeded = name: user: key: message: {
    inherit name;
    drv =
      (test (
        { config, ... }:
        {
          assertions = lib.mkForce [ ];
          users.users.${user}.openssh.authorizedKeys.keys = lib.mkForce [
            (key config.homelab.fleetStatus.checks)
          ];
        }
      )).config.rawTestDerivation;
    expectedBuilderLogEntries = [ message ];
  };
  from = ''from="${acer.config.sam.fleet.hosts.acer-swift.address}"'';
  snakeoil = (import "${acer.pkgs.path}/nixos/tests/ssh-keys.nix" acer.pkgs).snakeOilEd25519PublicKey;
  wiring = lib.mapAttrsToList (
    _: c:
    let
      inherit (c.config.networking) hostName;
      inherit (c.config.sam.fleet) hosts;
    in
    {
      inherit hostName;
      reached = c.config.users.users ? fleet-status-uptime;
      awake = hosts ? ${hostName} && !hosts.${hostName}.sleeps;
    }
  ) config.flake.nixosConfigurations;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        fleet-status-vm = test { };
        fleet-status-vm-command-seed = pkgs.testers.testBuildFailure' (
          seeded "fleet-status-vm-command-seed" "fleet-status-uptime" (
            _: "restrict,${from} ${snakeoil}"
          ) "fleet-status-vm: a command outside the allow-list ran"
        );
        fleet-status-vm-from-seed = pkgs.testers.testBuildFailure' (
          seeded "fleet-status-vm-from-seed" "fleet-status-uptime" (
            checks: ''restrict,command="${checks.uptime}" ${snakeoil}''
          ) "fleet-status-vm: a source other than the caller logged in"
        );
        fleet-status-vm-passthrough-seed = pkgs.testers.testBuildFailure' (
          seeded "fleet-status-vm-passthrough-seed" "fleet-status-failed" (
            checks: ''restrict,${from},command="${checks.failed} $SSH_ORIGINAL_COMMAND" ${snakeoil}''
          ) "fleet-status-vm: a check passed the client's command line on"
        );
        fleet-status-wiring =
          assert lib.assertMsg (lib.all (w: w.reached == w.awake) wiring)
            "fleet-status-wiring: the hosts with fleet-status users are not exactly the fleet's always-on hosts: ${builtins.toJSON wiring}";
          assert lib.assertMsg (
            map (c: c.info.id) (
              builtins.fromJSON acer.config.systemd.services.assistant.environment.TOOL_SERVER_CONNECTIONS
            ) == [ "fleet" ]
          ) "fleet-status-wiring: acer's assistant does not pin exactly the fleet tool server";
          pkgs.writeText "fleet-status-wiring" "ok";
      };
    };
}
