# Every value the scripts/test-*.py gates read from the hosts, in one evaluation: nixos:qa builds this once
# (GATE_PROBE), which also realises each store path a value names, and a test run on its own builds only its
# section (scripts/gate_probe.py). A section reads exactly what its test asserts on, nothing is decided here;
# a value a test checks before it would have read it is `or null`, so its check, not the probe, reports it gone.
{
  root ? ./..,
  only ? null,
}:
let
  flake = builtins.getFlake (toString root);
  inherit (flake.inputs.nixpkgs) lib;
  hosts = flake.nixosConfigurations;
  lenovo = hosts.lenovo.config;
  acer = hosts.acer-swift.config;
  msi = hosts.msi-ms7758.config;
  hm = c: c.home-manager.users.lukas;
  failing = c: map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  extend = host: modules: (hosts.${host}.extendModules { inherit modules; }).config;
  claudeOf = c: {
    inherit (hm c) home-files;
    settings = (hm c).programs.claude-code.settings;
    fish = (hm c).programs.fish.functions;
    package = (hm c).programs.claude-code.package;
    finalPackage = (hm c).programs.claude-code.finalPackage;
    activation = (hm c).home.activation.acceptClaudeStartupDialogs.data or null;
    services = builtins.attrNames (hm c).systemd.user.services;
  };

  sections = {
    daily-deploy =
      let
        unit = c: {
          enable = c.homelab.dailyDeploy.enable or null;
          service =
            if c.systemd.user.services ? daily-deploy then
              let
                u = c.systemd.user.services.daily-deploy;
              in
              {
                inherit (u.serviceConfig) ExecStart Type TimeoutStartSec;
                inherit (u) unitConfig;
                config = u.environment.DAILY_DEPLOY_CONFIG;
              }
            else
              null;
          timer =
            if c.systemd.user.timers ? daily-deploy then
              { inherit (c.systemd.user.timers.daily-deploy) timerConfig wantedBy unitConfig; }
            else
              null;
        };
      in
      {
        lenovo = unit lenovo;
        off = unit (extend "lenovo" [ { homelab.dailyDeploy.enable = false; } ]);
        acer-swift = unit acer;
        msi-ms7758 = unit msi;
        failingLenovo = failing lenovo;
      };

    # the worker "host" is the guest of a probe instance declared only here (the committed config declares none)
    worker-permissions = {
      "acer-swift/probe" =
        claudeOf
          (extend "acer-swift" [
            ({ lib, ... }: { services.devEnvironments.instances = lib.mkForce { probe = { }; }; })
          ]).containers.probe.config;
      lenovo = claudeOf lenovo // {
        inherit (lenovo.sam.herdr) trustedDirs;
      };
      msi-ms7758.fish.claude = (hm msi).programs.fish.functions.claude or null;
    };

    # every host, so a collector enabled anywhere else is seen; context discarded: nothing here needs a build
    power-roles = {
      hosts = lib.mapAttrs (
        _:
        { config, ... }:
        let
          tuning = config.systemd.services.cpu-power-tuning or null;
        in
        {
          inherit (config.sam.profile) roles;
          noSuspend = config.sam.noSuspend.enable;
          sleep = config.environment.etc."systemd/sleep.conf".text;
          lid = lib.genAttrs [
            "HandleLidSwitch"
            "HandleLidSwitchExternalPower"
            "HandleLidSwitchDocked"
          ] (key: config.services.logind.settings.Login.${key} or null);
          watchdog = {
            runtime = config.systemd.settings.Manager.RuntimeWatchdogSec or null;
            reboot = config.systemd.settings.Manager.RebootWatchdogSec or null;
          };
          desktop = config.sam.desktop.enable;
          nmApplet = config.programs.nm-applet.enable;
          powerProfiles = config.services.power-profiles-daemon.enable;
          upower = config.services.upower.enable;
          homeWifi = config.networking.networkmanager.ensureProfiles.profiles ? home-wifi;
          thermal = {
            inherit (config.sam.thermal) enable platform energyPerformancePreference;
            thermald = config.services.thermald.enable;
            thinkfan = config.services.thinkfan.enable;
            tuning = if tuning == null then null else { inherit (tuning) wantedBy script; };
          };
          failing = failing config;
        }
      ) hosts;
      seeded = {
        service = failing (
          extend "acer-swift" [
            {
              systemd.services.resume-hook = {
                wantedBy = [ "suspend.target" ];
                script = "true";
              };
            }
          ]
        );
        wrappedTimer = failing (
          extend "acer-swift" [
            (
              { lib, ... }:
              {
                systemd.timers.resume-timer = lib.mkIf true {
                  wantedBy = lib.mkAfter [ "hibernate.target" ];
                  timerConfig.OnActiveSec = "1";
                };
              }
            )
          ]
        );
        targetWants = failing (
          extend "msi-ms7758" [ { systemd.targets.suspend.wants = [ "resume-want.service" ]; } ]
        );
        resumeCommands = failing (extend "black-pi" [ { powerManagement.resumeCommands = "true"; } ]);
        upstreamHookTouched = failing (
          extend "lenovo" [ { systemd.services.thinkfan-sleep.serviceConfig.Nice = 1; } ]
        );
        upstreamResume = failing (
          extend "black-pi" [
            (
              { modulesPath, ... }:
              {
                _file = "${modulesPath}/services/hardware/seeded-upstream.nix";
                powerManagement.resumeCommands = "true";
              }
            )
          ]
        );
        unitsEdge = failing (
          extend "acer-swift" [
            {
              systemd.units."resume-unit.service" = {
                text = "";
                wantedBy = [ "suspend-then-hibernate.target" ];
              };
            }
          ]
        );
        targetHook = failing (
          extend "asus-b460m" [ { systemd.targets.resume-sync.wantedBy = [ "sleep.target" ]; } ]
        );
        mountHook = failing (
          extend "black-pi" [
            {
              systemd.mounts = [
                {
                  what = "tmpfs";
                  where = "/run/resume-seed";
                  type = "tmpfs";
                  wantedBy = [ "hibernate.target" ];
                }
              ];
            }
          ]
        );
        mountWrapped = failing (
          extend "black-pi" [
            (
              { lib, ... }:
              {
                systemd.automounts = [
                  {
                    where = "/run/resume-wrapped";
                    wantedBy = lib.mkAfter [ "suspend.target" ];
                  }
                ];
              }
            )
          ]
        );
        mountElementWrapped = failing (
          extend "black-pi" [
            (
              { lib, ... }:
              {
                systemd.mounts = [
                  (lib.mkIf true {
                    what = "tmpfs";
                    where = lib.mkDefault "/run/resume-element";
                    type = "tmpfs";
                    requiredBy = [ "hybrid-sleep.target" ];
                  })
                ];
              }
            )
          ]
        );
        sleepScriptTarget = failing (
          extend "msi-ms7758" [
            {
              environment.etc.resume-renamed = {
                target = "systemd/system-sleep/resume-renamed";
                text = "true";
              };
            }
          ]
        );
        disabledUnit = failing (
          extend "acer-swift" [
            {
              systemd.services.resume-disabled = {
                enable = false;
                wantedBy = [ "suspend.target" ];
                script = "true";
              };
            }
          ]
        );
        splitEnable = failing (
          extend "msi-ms7758" [
            (
              { lib, ... }:
              {
                systemd.services.resume-split = {
                  enable = lib.mkDefault false;
                  wantedBy = [ "suspend.target" ];
                  script = "true";
                };
                environment.etc.resume-split-script = {
                  enable = lib.mkDefault false;
                  target = "systemd/system-sleep/resume-split-script";
                  text = "true";
                };
              }
            )
            {
              systemd.services.resume-split.enable = true;
              environment.etc.resume-split-script.enable = true;
            }
          ]
        );
        sleepScriptOff = failing (
          extend "msi-ms7758" [
            (
              { lib, ... }:
              {
                environment.etc."systemd/system-sleep/resume-off" = lib.mkIf false { text = "true"; };
                systemd.mounts = [
                  (lib.mkIf false {
                    what = "tmpfs";
                    where = "/run/resume-off";
                    type = "tmpfs";
                    wantedBy = [ "suspend.target" ];
                  })
                ];
              }
            )
          ]
        );
        sleepDir = failing (extend "msi-ms7758" [ { environment.etc."systemd/system-sleep".text = ""; } ]);
        sleepScript = failing (
          extend "msi-ms7758" [ { environment.etc."systemd/system-sleep/resume-script".text = "true"; } ]
        );
        shutdownHook = failing (extend "black-pi" [ { powerManagement.powerDownCommands = "true"; } ]);
        thermalSleeps = failing (
          extend "acer-swift" [ ({ lib, ... }: { sam.noSuspend.enable = lib.mkForce false; }) ]
        );
      };
    };

    # acer's Caddyfile as deployed (realised, so caddy fmt has run) and the Caddy that runs it

    # the cross-host half of the fleet contract (scripts/test-fleet-contract.py): every host's accept rules against
    # black-pi's inside-names probe; the per-host half is flake-modules/fleet-contract-check.nix
    fleet-contract =
      let
        blackPi = hosts.black-pi.config;
        inherit (lenovo.sam.fleet) listeners;
      in
      {
        listeners = lib.mapAttrs (_: l: {
          inherit (l)
            host
            port
            proto
            from
            ;
        }) listeners;
        inherit (lenovo.sam.fleet) lanCidr;
        firewall = lib.mapAttrs' (
          _: h:
          let
            fw = h.config.networking.firewall;
          in
          lib.nameValuePair h.config.networking.hostName {
            inherit (fw) allowedTCPPorts allowedUDPPorts extraCommands;
          }
        ) hosts;
        addresses = lib.mapAttrs (_: h: [ h.address ] ++ h.extraAddresses) lenovo.sam.fleet.hosts;
        sleeps = lib.mapAttrs (_: h: h.sleeps) lenovo.sam.fleet.hosts;
        ntfyEndpoint = { inherit (lenovo.sam.fleet.ntfy) host port proto; };
        insideNames = lib.concatMap (j: map (c: c.labels.name) j.static_configs) (
          lib.filter (j: j.job_name == "inside-names")
            (builtins.fromJSON (builtins.unsafeDiscardStringContext blackPi.services.prometheus.configText))
            .scrape_configs
        );
      };
  };
in
{
  inherit sections;
  json = hosts.lenovo.pkgs.writeText "gate-probe.json" (
    builtins.toJSON (if only == null then sections else lib.getAttrs only sections)
  );
}
