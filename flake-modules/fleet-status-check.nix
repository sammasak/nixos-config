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
  awake = c: lib.attrNames (lib.filterAttrs (_: h: !h.sleeps) c.sam.fleet.hosts);
  entries =
    c:
    map (e: e // { spec = builtins.fromJSON (e.spec or "null"); }) (
      lib.filter (e: e.info.id == "fleet") (
        builtins.fromJSON c.systemd.services.assistant.environment.TOOL_SERVER_CONNECTIONS
      )
    );
  pinned =
    c:
    let
      found = entries c;
      entry = lib.head found;
      enum =
        name:
        lib.concatMap (p: lib.optionals (p.name == name) p.schema.enum) (
          entry.spec.paths."/{host}-{check}".get.parameters or [ ]
        );
    in
    lib.length found == 1
    &&
      removeAttrs entry [ "spec" ] == {
        type = "openapi";
        url = "http://127.0.0.1:8097/hooks";
        path = "";
        auth_type = "none";
        key = "";
        config.enable = true;
        info = {
          id = "fleet";
          name = "Fleet status";
          description = "Read-only status of the owner's always-on hosts.";
        };
        spec_type = "json";
      }
    && lib.attrNames entry.spec.paths == [ "/{host}-{check}" ]
    && lib.attrNames entry.spec.paths."/{host}-{check}" == [ "get" ]
    && enum "host" == awake c
    && enum "check" == lib.attrNames c.homelab.fleetStatus.checks;
  altered = extra: (acer.extendModules { modules = [ extra ]; }).config;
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
          assert lib.assertMsg (pinned acer.config)
            "fleet-status-wiring: acer's assistant does not pin the fleet tool server as one loopback OpenAPI entry without a token, limited to the always-on hosts and the declared checks: ${builtins.toJSON (entries acer.config)}";
          pkgs.writeText "fleet-status-wiring" "ok";
        fleet-status-wiring-seed =
          assert lib.assertMsg
            (
              !pinned (altered {
                homelab.assistant.toolServers = lib.mkForce (
                  removeAttrs acer.config.homelab.assistant.toolServers [ "fleet" ]
                );
              })
              && !pinned (altered {
                homelab.assistant.toolServers.fleet.url = lib.mkForce "http://127.0.0.1:8098/hooks";
              })
              && !pinned (altered {
                homelab.assistant.toolServers.fleet.functions = [ "fleet_status" ];
              })
              && !pinned (altered {
                homelab.assistant.toolServers.fleet.spec = lib.mkForce (
                  builtins.toJSON { paths."/{host}-{check}".post = { }; }
                );
              })
            )
            "fleet-status-wiring-seed: acer without its fleet tool server, or with its address, its function filter or its spec altered, still passes fleet-status-wiring";
          pkgs.writeText "fleet-status-wiring-seed" "ok";
      };
    };
}
