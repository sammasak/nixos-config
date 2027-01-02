{
  config,
  lib,
  inputs,
  ...
}:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  acer = config.flake.nixosConfigurations.acer-swift.config;
  secs =
    v:
    if builtins.isInt v then
      v
    else
      let
        m = builtins.match "([0-9]+)(min|s)?" v;
      in
      lib.toInt (lib.elemAt m 0) * (if lib.elemAt m 1 == "min" then 60 else 1);
  timeouts =
    u:
    let
      sc = acer.systemd.services.${u}.serviceConfig or null;
    in
    if sc == null then
      null
    else
      [
        (secs (sc.TimeoutStartSec or 90))
        (secs (sc.TimeoutStopSec or 90))
      ];
  githubHosts = lib.concatStringsSep "," (
    lib.mapAttrsToList (_: c: c.config.networking.hostName) (
      lib.filterAttrs (_: c: c.config.sops.secrets ? github_egress_token) config.flake.nixosConfigurations
    )
  );
  waits = builtins.toJSON {
    tick = secs lenovo.systemd.user.services.factory-pick.serviceConfig.TimeoutStartSec;
    units = lib.genAttrs [
      "worker-snapshot-dev1@"
      "worker-reset@dev1"
      "worker-reset-keep@dev1"
      "container-idle-restart-dev1"
    ] timeouts;
  };
  t = lib.types;
  opt = type: lib.mkOption { inherit type; };
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  user = lenovo.sam.profile.username;
  seed =
    hooks:
    (lib.evalModules {
      specialArgs = { inherit (config.flake.nixosConfigurations.lenovo) pkgs; };
      modules = [
        ../modules/homelab/factory-pick.nix
        {
          options = {
            assertions = opt (t.listOf t.unspecified);
            systemd.user = opt t.raw;
            systemd.tmpfiles.rules = opt (t.listOf t.str);
            homelab.herdrMetrics.enable = opt t.bool;
            homelab.claudePlan.promFile = opt t.str;
            networking.hostName = opt t.str;
            sam = opt t.raw;
            users.users = opt t.raw;
            home-manager.users = opt t.raw;
            services = opt t.raw;
          };
          config = {
            homelab = {
              herdrMetrics.enable = true;
              claudePlan.promFile = "/var/lib/claude-plan-metrics/claude-plan.prom";
              factoryPick = { inherit hooks; };
            };
            systemd.tmpfiles.rules = [ "d /var/lib/herdr-metrics 0755 ${user} - -" ];
            networking.hostName = lenovo.networking.hostName;
            sam = {
              inherit (lenovo.sam) profile fleet;
              herdr.machines = [ ];
            };
            users.users.${user}.linger = true;
            home-manager.users.${user} = { };
            services.devEnvironments.egress.ntfy.port = 4112;
          };
        }
      ];
    }).config;
  hook = to: unit: {
    machine = "work-item";
    from = "mergeable";
    inherit to unit;
  };
  merged = "factory-hook-merged@.service";
  seeds = [
    (failed (seed [ ]) == [ ])
    (lib.length (failed (seed [ (hook "running" merged) ])) == 1)
    (lib.length (failed (seed [ (hook "completed" "factory-hook-gone.service") ])) == 1)
    (lib.length (failed (seed [ (hook "completed" "factory-hook-merged@") ])) == 1)
    (lib.length (failed (seed [ (hook "running" "factory-hook-gone.service") ])) == 2)
    (failed (seed [ (hook "completed" merged) ]) == [ ])
  ];
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-pick =
          assert lib.assertMsg
            (lib.all (u: lib.hasInfix "X-RestartIfChanged=false" u.text) [
              lenovo.systemd.user.units."factory-pick.service"
              lenovo.systemd.units."factory-outcomes.service"
            ])
            "a switch on lenovo restarts factory-pick.service or factory-outcomes.service and waits on a full pass (#2474)";
          assert lib.assertMsg (lib.all lib.id seeds)
            "modules/homelab/factory-pick.nix, evaluated alone: its merge hooks pass, and a hook on no table row or on no declared user unit fails one assertion each (#2140)";
          pkgs.runCommand "factory-pick"
            {
              nativeBuildInputs = [ pkgs.python3 ];
              passthru.selectedBy = [
                ../hosts/acer-swift/configuration.nix
                ../modules/homelab/factory-pick.nix
                ../modules/homelab/factory-outcomes.nix
                ../modules/homelab/usage-reset-pages.nix
              ];
            }
            ''
              mkdir -p scripts pkgs/factory-outcomes pkgs/factory-machine pkgs/factory-pick
              cp ${../pkgs/factory-outcomes/factory_outcomes.py} pkgs/factory-outcomes/factory_outcomes.py
              cp ${../pkgs/factory-pick/factory_pick.py} pkgs/factory-pick/factory_pick.py
              cp ${../pkgs/factory-machine/table.json} pkgs/factory-machine/table.json
              cp ${../scripts/gate_probe.py} scripts/gate_probe.py
              cp ${../scripts/prove-pr.py} scripts/prove-pr.py
              cp ${../scripts/test-factory-pick.py} scripts/test-factory-pick.py
              cp ${../pkgs/factory-machine/factory_machine.py} pkgs/factory-machine/factory_machine.py
              python3 scripts/test-factory-pick.py ${
                lib.getExe (pkgs.callPackage ../pkgs/factory-pick/package.nix { })
              } --unit ${pkgs.writeText "factory-pick-execstart" lenovo.systemd.user.services.factory-pick.serviceConfig.ExecStart} --github-hosts ${lib.escapeShellArg githubHosts} --skills ${inputs.skills} --waits ${pkgs.writeText "factory-pick-waits.json" waits}
              touch $out
            '';
      };
    };
}
