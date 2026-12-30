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
  wired = h: !h.sleeps || h.power != null;
  awake = c: lib.attrNames (lib.filterAttrs (_: wired) c.sam.fleet.hosts);
  windowed =
    c: lib.filterAttrs (_: h: h.power != null && h.alwaysOnUntilOwnerSays == null) c.sam.fleet.hosts;
  window =
    c:
    let
      inherit (c.systemd)
        sockets
        services
        targets
        timers
        ;
      checks = lib.attrNames c.homelab.fleetStatus.checks;
      held =
        host: h:
        let
          side = s: "fleet-status-${host}-${s}";
          boot = services.${side "boot"} or { };
        in
        lib.all (
          check:
          let
            on = sockets."fleet-status-${host}-${check}" or { };
            off = sockets."fleet-status-${host}-${check}-off" or { };
            answer = services."fleet-status-${host}-${check}-off@".serviceConfig or { };
          in
          on.wantedBy or null == [ "${side "on"}.target" ]
          && lib.elem "fleet-status-${host}-${check}-off.socket" (on.conflicts or [ ])
          && off.wantedBy or null == [ "${side "off"}.target" ]
          && off.listenStreams or null == on.listenStreams or [ ]
          && answer.IPAddressDeny or null == "any"
          && lib.hasSuffix "/bin/echo off" (answer.ExecStart or "")
        ) checks
        && lib.elem "${side "off"}.target" (targets.${side "on"}.conflicts or [ ])
        && targets.${side "off"}.wantedBy or null == [ ]
        && targets.${side "on"}.wantedBy or null == [ ]
        &&
          timers.${side "on"}.timerConfig or null == {
            OnCalendar = h.power.wake;
            Unit = "${side "on"}.target";
          }
        &&
          timers.${side "off"}.timerConfig or null == {
            OnCalendar = h.power.off;
            Unit = "${side "off"}.target";
          }
        && boot.wantedBy or null == [ "multi-user.target" ]
        && !(boot.restartIfChanged or true)
        && lib.hasSuffix "/bin/systemctl start --no-block ${side "off"}.target" (
          boot.serviceConfig.ExecStart or ""
        );
    in
    windowed c != { } && lib.all lib.id (lib.mapAttrsToList held (windowed c));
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
          description = "Read-only status of the owner's hosts.";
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
      awake = hosts ? ${hostName} && wired hosts.${hostName};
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
            "fleet-status-wiring: the hosts with fleet-status users are not exactly the fleet's always-on and power-window hosts: ${builtins.toJSON wiring}";
          assert lib.assertMsg (pinned acer.config)
            "fleet-status-wiring: acer's assistant does not pin the fleet tool server as one loopback OpenAPI entry without a token, limited to the always-on and power-window hosts and the declared checks: ${builtins.toJSON (entries acer.config)}";
          assert lib.assertMsg (window acer.config)
            "fleet-status-wiring: on acer a power-window host's checks do not answer off from boot (fleet-status-<h>-boot) and from its power-off timer, or are read over SSH other than from the target its power-on timer (sam.fleet.hosts.<h>.power.wake) starts";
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
          assert lib.assertMsg
            (
              !window (altered {
                systemd.sockets.fleet-status-msi-ms7758-uptime.wantedBy = [ "sockets.target" ];
              })
              && !window (altered {
                systemd.sockets.fleet-status-asus-b460m-failed.conflicts = lib.mkForce [ ];
              })
              && !window (altered {
                systemd.timers.fleet-status-msi-ms7758-on.timerConfig.OnCalendar = lib.mkForce "*-*-* 11:00";
              })
              && !window (altered {
                systemd.timers.fleet-status-asus-b460m-off.timerConfig.Unit =
                  lib.mkForce "fleet-status-asus-b460m-on.target";
              })
              && !window (altered {
                systemd.targets.fleet-status-msi-ms7758-off.wantedBy = [ "multi-user.target" ];
              })
              && !window (altered {
                systemd.services.fleet-status-msi-ms7758-boot.restartIfChanged = lib.mkForce true;
              })
              && !window (altered {
                systemd.services.fleet-status-asus-b460m-boot.serviceConfig.ExecStart =
                  lib.mkForce "${lib.getExe' acer.pkgs.systemd "systemctl"} start --no-block fleet-status-asus-b460m-on.target";
              })
              && !window (altered {
                systemd.services."fleet-status-msi-ms7758-generation-off@".serviceConfig.IPAddressDeny =
                  lib.mkForce "";
              })
              && !window (altered {
                sam.fleet.hosts.msi-ms7758.power.off = lib.mkForce "Mon-Fri 23:00";
                systemd.timers.fleet-status-msi-ms7758-off.timerConfig.OnCalendar = lib.mkForce "Mon-Fri 21:00";
              })
            )
            "fleet-status-wiring-seed: acer with a power-window host's SSH socket wanted at boot, its off conflict dropped, a timer off its power window or pointed at the other side, the off side wanted by a target a switch restarts, the boot unit rerun on change or starting the on side, or the off answer allowed a network, still passes fleet-status-wiring";
          pkgs.writeText "fleet-status-wiring-seed" "ok";
      };
    };
}
