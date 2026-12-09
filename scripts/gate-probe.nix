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
  localNix = (hm lenovo).home.file."claude-code-skills/devenv.local.nix".text or null;
  skills = flake.inputs.skills.outPath;
  wakeup = lib.findFirst (p: (p.name or "") == "coordinator-wakeup") null (hm lenovo).home.packages;
  report = lib.findFirst (p: (p.name or "") == "coordinator-report") null (hm lenovo).home.packages;
  actOf = c: lib.findFirst (p: (p.name or "") == "coordinator-act") null (hm c).home.packages;
  decision = "https://github.com/sammasak/nixos-config/issues/1227#issuecomment-1";
  lenovoDeploy = extend "lenovo" [
    {
      sam.herdr.coordinatorWakeup = {
        mayDeploy = true;
        deployDecision = decision;
      };
    }
  ];

  claudeOf = c: {
    inherit (hm c) home-files;
    settings = (hm c).programs.claude-code.settings;
    fish = (hm c).programs.fish.functions;
    package = (hm c).programs.claude-code.package;
    finalPackage = (hm c).programs.claude-code.finalPackage;
    activation = (hm c).home.activation.acceptClaudeStartupDialogs.data or null;
    services = builtins.attrNames (hm c).systemd.user.services;
  };

  # every visible sam.* and homelab.* option leaf a host declares, submodule sub-options included (named by the
  # parent's path, no attrsOf key: sam.fleet.hosts.address), with its description (null if none) and declaring files
  optionLeaves =
    options:
    let
      walk =
        path: opts:
        lib.concatLists (
          lib.mapAttrsToList (
            n: o:
            if lib.isOption o && (o.visible or true) == false then
              [ ]
            else if lib.isOption o then
              [
                {
                  name = lib.concatStringsSep "." (path ++ [ n ]);
                  # a string, or a literalMD-style { text } from an older module
                  description =
                    let
                      d = o.description or null;
                    in
                    if d == null || builtins.isString d then d else d.text or "";
                  files = map toString o.declarations;
                }
              ]
              ++ walk (path ++ [ n ]) (
                lib.filterAttrs (k: _: !lib.hasPrefix "_" k) (o.type.getSubOptions (path ++ [ n ]))
              )
            else if builtins.isAttrs o then
              walk (path ++ [ n ]) o
            else
              [ ]
          ) opts
        );
    in
    walk [ "sam" ] (options.sam or { }) ++ walk [ "homelab" ] (options.homelab or { });

  sections = {
    # counts for the Platform health dashboard, recorded by nixos:qa (pkgs/platform-record/platform_record.py), not asserted on
    coverage = lib.mapAttrs (_: h: {
      assertions = builtins.length h.config.assertions;
      checks = builtins.length h.config.system.checks;
    }) hosts;
    # scripts/test-readability.py. Seeded: leaves without a description or with filler (blank, TODO, own name)
    option-docs = {
      hosts = lib.mapAttrs (_: h: optionLeaves h.options) hosts;
      seeded =
        optionLeaves
          (hosts.lenovo.extendModules {
            modules = [
              {
                options.sam.seededUndescribed = lib.mkOption {
                  type = lib.types.bool;
                  default = false;
                };
                options.sam.seededEmpty = lib.mkOption {
                  type = lib.types.bool;
                  default = false;
                  description = " ";
                };
                options.sam.seededTodo = lib.mkOption {
                  type = lib.types.bool;
                  default = false;
                  description = "TODO";
                };
                options.sam.seededOwnName = lib.mkOption {
                  type = lib.types.bool;
                  default = false;
                  description = "seededOwnName";
                };
                options.sam.seededHidden = lib.mkOption {
                  type = lib.types.bool;
                  default = false;
                  visible = false;
                };
                options.homelab.seededDescribed = lib.mkOption {
                  type = lib.types.attrsOf (
                    lib.types.submodule { options.port = lib.mkOption { type = lib.types.port; }; }
                  );
                  default = { };
                  description = "Seeded: described itself, its submodule's port is not.";
                };
              }
            ];
          }).options;
    };
    # ~/.claude.json activation
    switch-safety = {
      claudeActivation = (hm lenovo).home.activation.acceptClaudeStartupDialogs.data;
    };

    nvim-check = {
      nvim = (hm lenovo).programs.neovim.finalPackage;
      init = (hm lenovo).xdg.configFile."nvim/init.lua".text;
      nix = (hm lenovo).xdg.configFile."nvim/nix.lua".text;
    };

    native-otel-relay =
      let
        s = lenovo.systemd.services.native-otel-relay.serviceConfig;
      in
      {
        execStart = s.ExecStart;
        execStartPre = s.ExecStartPre or null;
        loadCredential = s.LoadCredential;
        runtimeDirectory = s.RuntimeDirectory;
        authTemplate = lenovo.sops.templates."native-otel-relay-auth.conf".content or null;
        authRestartUnits = lenovo.sops.templates."native-otel-relay-auth.conf".restartUnits or null;
      };

    claude-settings = { inherit (claudeOf lenovo) home-files package; };

    coordinator-wiring = {
      inherit skills;
      files = lib.mapAttrs (_: c: builtins.attrNames (hm c).home.file) {
        lenovo = lenovo;
        acer-swift = acer;
      };
      local =
        if localNix == null then
          null
        else
          import (builtins.toFile "devenv.local.nix" (builtins.unsafeDiscardStringContext localNix));
      codex = lib.mapAttrs (_: c: (hm c).home.file.".codex/config.toml".text or null) {
        lenovo = lenovo;
        acer-swift = acer;
      };
      timers = lib.mapAttrs (_: c: (hm c).systemd.user.timers) {
        lenovo = lenovo;
        acer-swift = acer;
      };
      # each host's fleet Bash hooks before a tool call, in order
      bashHooks =
        lib.mapAttrs
          (
            _: c:
            lib.concatMap (e: map (h: h.command) e.hooks) (
              builtins.filter (e: (e.matcher or "") == "Bash")
                (hm c).programs.claude-code.settings.hooks.PreToolUse
            )
          )
          {
            lenovo = lenovo;
            acer-swift = acer;
          };
      inherit (lenovo.sam.fleet) deployer;
      services = (hm lenovo).systemd.user.services;
      wakeup = wakeup.outPath or null;
      script = wakeup.text or null;
      report = report.outPath or null;
      reportScript = report.text or null;
      failing = {
        lenovo = failing lenovo;
        acerWakeup = failing (extend "acer-swift" [ { sam.herdr.coordinatorWakeup.enable = true; } ]);
        mayDeployAlone = failing (extend "lenovo" [ { sam.herdr.coordinatorWakeup.mayDeploy = true; } ]);
        lenovoDeploy = failing lenovoDeploy;
      };
      actOff = (actOf lenovo).outPath or null;
      actOn = (actOf lenovoDeploy).outPath or null;
      inherit decision;
    };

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
        wakeup = (hm lenovo).systemd.user.services.coordinator-wakeup.Service.ExecStart or null;
        # the file the unit runs; toString, since ExecStart may be a list
        wakeupScript = toString (
          (hm lenovo).systemd.user.services.coordinator-wakeup.Service.ExecStart or ""
        );
      };
      msi-ms7758.fish.claude = (hm msi).programs.fish.functions.claude or null;
      # what every environment's Claude starts as (modules/workers/core.nix's agents default), evaluated on acer
      agentCommand = acer.services.devEnvironments.agents.claude.command;
    };

    ollama-portforward.unit = lenovo.systemd.user.services.ollama-portforward.serviceConfig;

    known-hosts = {
      pinned = {
        lenovo = lenovo.programs.ssh.knownHosts;
        acer-swift = acer.programs.ssh.knownHosts;
      };
      knownHostsFile = lenovo.environment.etc."ssh/ssh_known_hosts".text;
      sshConfig = lib.mapAttrs (_: c: c.environment.etc."ssh/ssh_config".text) {
        lenovo = lenovo;
        acer-swift = acer;
      };
      sshOpts = lib.mapAttrs (_: n: n.sshOpts) (
        lib.getAttrs [ "lenovo" "acer-swift" "black-pi" ] flake.deploy.nodes
      );
      # each declared sops secret's file, repo-relative, and the identities sops-nix decrypts with
      sops =
        let
          files =
            c: lib.mapAttrs (_: s: lib.removePrefix "${flake.outPath}/" (toString s.sopsFile)) c.sops.secrets;
        in
        {
          hosts = builtins.mapAttrs (_: h: {
            inherit (h.config.networking) hostName;
            files = files h.config;
            keys = lib.mapAttrs (_: s: { inherit (s) key format; }) h.config.sops.secrets;
            age = { inherit (h.config.sops.age) sshKeyPaths keyFile generateKey; };
            gnupg = { inherit (h.config.sops.gnupg) home sshKeyPaths; };
          }) hosts;
          # re-seed if black-pi becomes a recipient of claude/native-otlp-auth.yaml or turns nativeOtel on
          seeded = files (
            extend "black-pi" [ ({ lib, ... }: { sam.profile.nativeOtel = lib.mkForce true; }) ]
          );
        };
      deployNodes = builtins.attrNames flake.deploy.nodes;
      fleet = lenovo.sam.fleet.hosts;
      failing = {
        lenovo = failing lenovo;
        unpinned = failing (
          extend "lenovo" [
            (
              { lib, ... }:
              {
                programs.ssh.knownHosts = lib.mkForce (removeAttrs lenovo.programs.ssh.knownHosts [ "asus-b460m" ]);
              }
            )
          ]
        );
        uncached = failing (
          extend "black-pi" [ ({ lib, ... }: { sam.storeCache.enable = lib.mkForce true; }) ]
        );
      };
      roles = lib.mapAttrs (_: h: h.config.sam.profile.roles) hosts;
    };

    build-bounds = {
      daemon = lib.mapAttrs (_: c: c.systemd.services.nix-daemon.serviceConfig or null) {
        lenovo = lenovo;
        acer-swift = acer;
        msi-ms7758 = msi;
      };
      settings = lenovo.nix.settings or null;
      userSlice = lenovo.systemd.slices.user.sliceConfig or null;
      nixworkSlice = lenovo.systemd.slices.system-nixwork.sliceConfig or null;
      memory = {
        inherit (lenovo.sam.memory) ram floors;
        systemSliceMin = lenovo.systemd.slices.system.sliceConfig.MemoryMin or null;
        floorUnits = lib.mapAttrs (_: u: u.serviceConfig.MemoryMin or null) {
          inherit (lenovo.systemd.services) adguardhome sshd;
        };
      };
      failing = {
        lenovo = failing lenovo;
        # a floor raised past what the caps leave of the RAM must fail evaluation
        overRam = failing (
          extend "lenovo" [ ({ lib, ... }: { sam.memory.floors."adguardhome.service" = lib.mkForce "1G"; }) ]
        );
      };
    };

    delegation = {
      inherit skills;
      local = localNix;
    };

    bulk-reader = import ./bulk-reader-probe.nix hosts // {
      inherit skills;
    };

    harness-telemetry = import ./harness-telemetry-probe.nix hosts // {
      inherit skills;
    };

    # acer's OTLP fragment as deployed, with its Alloy and run flags; Loki is black-pi's version from an x86 package
    # set (lenovo's, the same nixpkgs)
    alloy-otlp = {
      alloy = lib.getExe acer.services.alloy.package;
      inherit (acer.homelab.alloy) runFlags;
      config = acer.homelab.alloy.files.otlp;
      loki = "${hosts.lenovo.pkgs.grafana-loki}/bin/loki";
      lokiUrl = acer.sam.fleet.listeners.loki.url;
      inherit (acer.sam.fleet) otlpPort;
    };

    # each host's cleanup-hm-backups script (modules/core/automation.nix): an x86 host's realised to run, a Pi's
    # (aarch64) only as text, its store paths unrealised
    hm-backups =
      let
        script = h: h.config.systemd.services.cleanup-hm-backups.script;
      in
      {
        run = lib.mapAttrs (_: script) (lib.filterAttrs (_: h: h.pkgs.stdenv.hostPlatform.isx86_64) hosts);
        text = lib.mapAttrs (_: h: builtins.unsafeDiscardStringContext (script h)) hosts;
      };

    # the work-hours power windows (modules/core/power-schedule.nix): the rendered units per host and the seeded failures
    power-schedule =
      let
        fleetModule = "${flake}/modules/core/fleet.nix";
        unitsOf =
          c:
          lib.mapAttrs (_: u: u.text) (
            lib.filterAttrs (
              n: _:
              lib.hasInfix "-wake." n
              || lib.hasInfix "-scheduled-shutdown." n
              || lib.hasPrefix "wol-" n
              || lib.hasPrefix "night-quiet" n
              || lib.hasPrefix "store-upload." n
            ) c.systemd.units
          );
        storeSlotsWith =
          power:
          let
            c = extend "msi-ms7758" [
              {
                disabledModules = [ fleetModule ];
                imports = [
                  (
                    args:
                    let
                      m = import fleetModule args;
                    in
                    m // { config = lib.recursiveUpdate m.config { sam.fleet.hosts.msi-ms7758 = { inherit power; }; }; }
                  )
                ];
              }
            ];
          in
          (builtins.tryEval (builtins.deepSeq [ c.nix.gc.dates c.nix.optimise.dates ] true)).success;
        msiPower = lenovo.sam.fleet.hosts.msi-ms7758.power;
      in
      {
        units = lib.mapAttrs (_: h: unitsOf h.config) hosts;
        storeSlots = lib.mapAttrs (_: h: {
          gc = h.config.nix.gc.dates;
          optimise = h.config.nix.optimise.dates;
        }) hosts;
        storeSlotSeeds = {
          asIs = storeSlotsWith msiPower;
          acrossMidnight = storeSlotsWith (msiPower // { off = "Mon-Fri 07:00"; });
          noDays = storeSlotsWith (msiPower // { wake = "08:30"; });
          everyDay = storeSlotsWith (msiPower // { wake = "*-*-* 08:30"; });
          seconds = storeSlotsWith (msiPower // { off = "Mon-Fri 21:00:00"; });
        };
        # each host's systemd-shutdown hooks: name -> the script's store path, which the probe realises
        shutdownHooks = lib.mapAttrs (_: h: lib.mapAttrs (_: toString) h.config.systemd.shutdown) hosts;
        fleet = lib.mapAttrs (_: h: { inherit (h) sleeps power quiet; }) lenovo.sam.fleet.hosts;
        inherit (lenovo.sam.fleet) night;
        failing = {
          lenovo = failing lenovo;
          msi = failing msi;
          asus = failing hosts.asus-b460m.config;
          sleepingWaker = failing (extend "msi-ms7758" [ { sam.powerSchedule.waker.enable = true; } ]);
          noWol = failing (
            extend "asus-b460m" [
              ({ lib, ... }: { networking.interfaces.eno1.wakeOnLan.enable = lib.mkForce false; })
            ]
          );
          # a quiet host whose kernel would not run intel_pstate
          quietNoPstate = failing (
            extend "acer-swift" [ { boot.kernelParams = [ "intel_pstate=disable" ]; } ]
          );
          # fleet.nix is read-only: these seeds swap it for a copy, msi both windowed and quiet, black-pi quiet
          quietWithWindow = failing (
            extend "lenovo" [
              {
                disabledModules = [ fleetModule ];
                imports = [
                  (
                    args:
                    let
                      m = import fleetModule args;
                    in
                    m
                    // {
                      config = lib.recursiveUpdate m.config {
                        sam.fleet.hosts.msi-ms7758.quiet = {
                          driver = "intel_pstate";
                          maxPerfPct = 60;
                        };
                      };
                    }
                  )
                ];
              }
            ]
          );
          quietPi = failing (
            extend "black-pi" [
              {
                disabledModules = [ fleetModule ];
                imports = [
                  (
                    args:
                    let
                      m = import fleetModule args;
                    in
                    m
                    // {
                      config = lib.recursiveUpdate m.config {
                        sam.fleet.hosts.black-pi.quiet = {
                          driver = "intel_pstate";
                          maxPerfPct = 60;
                        };
                      };
                    }
                  )
                ];
              }
            ]
          );
          # fleet.nix is read-only, so the seed swaps the module for a copy whose asus entry is awake
          awake = failing (
            extend "lenovo" [
              {
                disabledModules = [ fleetModule ];
                imports = [
                  (
                    args:
                    let
                      m = import fleetModule args;
                    in
                    m // { config = lib.recursiveUpdate m.config { sam.fleet.hosts.asus-b460m.sleeps = false; }; }
                  )
                ];
              }
            ]
          );
        };
      };

    # asus's rgb-off unit (hosts/asus-b460m/configuration.nix): its rendered text, and its ExecStop, which realises the
    # script the test runs (the unit's own context would fetch openrgb and systemd on every gate runner)
    rgb-off = {
      unit =
        builtins.unsafeDiscardStringContext
          hosts.asus-b460m.config.systemd.units."rgb-off.service".text;
      stop = hosts.asus-b460m.config.systemd.services.rgb-off.serviceConfig.ExecStop;
    };

    # the dual-boot towers' GRUB (modules/hardware/windows-dual-boot.nix): the Windows entry and the ESP assertion's seeds
    dual-boot = {
      grub = lib.mapAttrs (_: h: {
        inherit (h.config.boot.loader.grub)
          enable
          extraEntries
          mirroredBoots
          configurationLimit
          ;
        dualBoot = h.config.sam.hardware.windowsDualBoot.enable or false;
        systemdBoot = h.config.boot.loader.systemd-boot.enable;
      }) hosts;
      failing = {
        msi = failing msi;
        asus = failing hosts.asus-b460m.config;
        notVfat = failing (
          extend "msi-ms7758" [ ({ lib, ... }: { fileSystems."/boot".fsType = lib.mkForce "ext4"; }) ]
        );
        noMount = failing (
          extend "asus-b460m" [
            (
              { lib, ... }:
              {
                boot.loader.grub.mirroredBoots = lib.mkOverride 10 [
                  {
                    path = "/boot-nix";
                    efiSysMountPoint = "/efi";
                    devices = [ "nodev" ];
                  }
                ];
              }
            )
          ]
        );
      };
    };

    pi-sd-image = {
      hosts = lib.mapAttrs (
        _: h:
        let
          c = h.config;
          extlinux = c.boot.loader.generic-extlinux-compatible;
        in
        {
          enable = c.sam.hardware.piSdImage.enable or false;
          extlinux = extlinux.enable;
          inherit (extlinux) configurationLimit;
          systemdBootLimit = c.boot.loader.systemd-boot.configurationLimit;
          root = c.fileSystems."/".device or null;
          firmware = c.hardware.enableRedistributableFirmware;
          lock = builtins.unsafeDiscardStringContext (
            c.system.activationScripts.lockEmptyRootPassword.text or ""
          );
          gc = { inherit (c.nix.gc) dates options; };
          settings = lib.genAttrs [ "min-free" "max-free" "max-jobs" "cores" ] (
            n: c.nix.settings.${n} or null
          );
          journal = c.services.journald.settings.Journal.SystemMaxUse or null;
        }
      ) hosts;
      offOnNakedPi = failing (
        extend "naked-pi" [
          (
            { lib, ... }:
            {
              sam.hardware.piSdImage.enable = lib.mkForce false;
              nixpkgs.hostPlatform = "aarch64-linux";
            }
          )
        ]
      );
    };

    ollama-created = {
      script = msi.systemd.services.ollama-model-loader.script;
      created = msi.homelab.ollama.createdModels;
      failing = {
        msi = failing msi;
        notLoaded = failing (
          extend "msi-ms7758" [
            {
              homelab.ollama.createdModels.stray = {
                from = "llama3.1:70b";
                numCtx = 4096;
              };
            }
          ]
        );
        pinned = failing (
          extend "asus-b460m" [
            {
              homelab.ollama.createdModels.stray = {
                from = "gemma4:e2b-it-qat";
                numCtx = 4096;
              };
            }
          ]
        );
      };
    };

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

    # lenovo's AdGuard (modules/homelab/adguardhome.nix, nixos-config#503): what it answers the LAN from, and the seeds
    adguard-dns = {
      hostsfile = lenovo.services.adguardhome.settings.dns.hostsfile_enabled or null;
      rewrites = map (r: {
        inherit (r) domain answer;
      }) lenovo.services.adguardhome.settings.filtering.rewrites;
      fleet = lib.mapAttrs (_: h: h.address) lenovo.sam.fleet.hosts;
      # the inside names: each listener and ntfy, and the address of the host serving it
      inside = lib.mapAttrs (_: e: {
        inherit (e) dnsName;
        address = lenovo.sam.fleet.hosts.${e.host}.address;
      }) (lenovo.sam.fleet.listeners // { inherit (lenovo.sam.fleet) ntfy; });
      inherit (lenovo.sam.fleet) zone;
      failing = {
        lenovo = failing lenovo;
        zoneRewrite = failing (
          extend "lenovo" [
            {
              homelab.dns.rewrites = [
                {
                  domain = "*.${lenovo.sam.fleet.zone}";
                  answer = lenovo.sam.fleet.hosts.acer-swift.address;
                }
              ];
            }
          ]
        );
        edgeSite = failing (
          extend "acer-swift" [
            { services.caddy.virtualHosts."loki.${lenovo.sam.fleet.zone}".extraConfig = "respond 200"; }
          ]
        );
        hostsfileOn = failing (
          extend "lenovo" [
            ({ lib, ... }: { services.adguardhome.settings.dns.hostsfile_enabled = lib.mkForce true; })
          ]
        );
        loopbackRewrite = failing (
          extend "lenovo" [
            {
              homelab.dns.rewrites = [
                {
                  domain = "acer-swift";
                  answer = "127.0.0.2";
                }
              ];
            }
          ]
        );
      };
    };

    exec-pool-quota =
      let
        service = c: c.systemd.services.exec-pool-quota-policy;
        consumer = c: name: {
          inherit (c.systemd.services.${name}) after requires;
        };
        policy = c: builtins.fromJSON (builtins.readFile (builtins.head (service c).restartTriggers));
        fixture = extend "acer-swift" [
          {
            homelab.execPool.quota = {
              enable = true;
              accounts = {
                unknown-budget = {
                  provider = "openai";
                  budget = null;
                  maxConcurrency = 3;
                };
                operator-proxy = {
                  provider = "openai";
                  maxConcurrency = 2;
                  budget = {
                    source = "operatorBudget";
                    units = "tokenProxy";
                    provenance = "operator estimate for review fixture";
                    allowance = null;
                    resetPeriodSecs = 3600;
                    resetTimezone = "UTC";
                    validFrom = "2026-12-03T00:00:00Z";
                    resetAt = "2026-12-03T01:00:00Z";
                    observedAt = "2026-12-03T00:30:00Z";
                    usagePercent = 42;
                    exhausted = false;
                    resetConfirmed = true;
                  };
                };
                native-observation = {
                  provider = "openai";
                  maxConcurrency = 2;
                  budget = {
                    source = "observationOnly";
                    units = "unknown";
                    provenance = "native usage percentage and reset observation";
                    usagePercent = 42;
                    resetPeriodSecs = 3600;
                    resetTimezone = "UTC";
                    validFrom = "2026-12-03T00:00:00Z";
                    resetAt = "2026-12-03T01:00:00Z";
                    observedAt = "2026-12-03T00:30:00Z";
                    exhausted = false;
                    resetConfirmed = true;
                  };
                };
              };
              routes = [
                {
                  account = "operator-proxy";
                  agent = "codex";
                  model = "gpt-6-luna";
                }
              ];
            };
            homelab.execPool.shipper.enable = true;
          }
        ];
        s = service acer;
      in
      {
        default = {
          policy = policy acer;
          service = {
            inherit (s)
              after
              before
              requires
              restartTriggers
              ;
            user = s.serviceConfig.User;
            group = s.serviceConfig.Group;
            execStart = s.serviceConfig.ExecStart;
            remainAfterExit = s.serviceConfig.RemainAfterExit;
          };
          runnerRequires = (consumer acer "exec-pool-runner-pool1").requires;
        };
        configured = {
          policy = policy fixture;
          serviceBefore = (service fixture).before;
          runner = consumer fixture "exec-pool-runner-pool1";
          shipper = consumer fixture "exec-pool-shipper";
        };
        expectedConsumers = map (n: "exec-pool-runner-${n}.service") (
          map (n: "pool${toString n}") (lib.range 1 acer.homelab.execPool.slots)
        );
      };

    # acer's slots' Codex on the owner's own login (modules/workers/codex-auth.nix): the proxy's route, the helpers
    # the test runs against stubs, and every place a slot's environment could name the login
    codex-egress =
      let
        svc = acer.systemd.services;
        slots = lib.filter (lib.hasPrefix "pool") (builtins.attrNames acer.containers);
      in
      {
        caddyfile = lib.last (lib.splitString " " svc.dev-env-egress.serviceConfig.ExecStart);
        egress = { inherit (svc.dev-env-egress.serviceConfig) User LoadCredential; };
        login = {
          auth = acer.sam.workers.codexAuthFile;
          inherit (acer.sam.workers.codexEgress) tokens;
          owner = acer.services.devEnvironments.user;
          ownerHome = acer.users.users.${acer.services.devEnvironments.user}.home;
        };
        derive = svc.codex-egress-token.serviceConfig.ExecStart;
        codex = lib.getExe hosts.acer-swift.pkgs.codex;
        path = acer.systemd.paths.codex-egress-token.pathConfig;
        refresh = {
          inherit (svc.codex-egress-refresh) environment onSuccess;
          inherit (svc.codex-egress-refresh.serviceConfig) ExecStart ReadWritePaths;
          timer = acer.systemd.timers.codex-egress-refresh.timerConfig;
        };
        runner = {
          inherit (svc.exec-pool-runner-pool1.serviceConfig) ExecStart;
          inherit (svc.exec-pool-runner-pool1.environment) EXEC_POOL_SLOT;
        };
        inherit (acer.homelab.execPool) agents;
        slots = lib.genAttrs slots (
          n:
          let
            g = acer.containers.${n}.config;
          in
          {
            binds = acer.containers.${n}.bindMounts;
            unit = svc."container@${n}".environment;
            inherit (g.environment) variables sessionVariables;
            services = lib.mapAttrs (_: u: u.environment) g.systemd.services;
            codexConfig = g.environment.etc."codex/config.toml".text;
          }
        );
        exec = svc."exec-pool-exec@".environment;
        # turned on: acer serves the listener, msi's slots offer codex
        fleet =
          let
            a = extend "acer-swift" [ { sam.workers.codexEgress.serveFleet = true; } ];
            m = extend "msi-ms7758" [ { homelab.execPool.agents = [ "codex" ]; } ];
            caddy = c: lib.last (lib.splitString " " c.systemd.services.dev-env-egress.serviceConfig.ExecStart);
          in
          {
            listener = { inherit (m.sam.fleet.listeners.codex-egress) host port url; };
            acer = caddy a;
            msi = caddy m;
            msiAddress = a.sam.fleet.hosts.msi-ms7758.address;
            msiCreds = m.systemd.services.dev-env-egress.serviceConfig.LoadCredential;
            failing = {
              acer = failing a;
              msi = failing m;
            };
          };
        offCaddy = lib.last (
          lib.splitString " " msi.systemd.services.dev-env-egress.serviceConfig.ExecStart
        );
        failing = {
          acer = failing acer;
          noLogin = failing (
            extend "acer-swift" [
              (
                { lib, ... }:
                {
                  sam.workers.codexAuthFile = lib.mkForce null;
                  homelab.execPool.agents = lib.mkForce [ "codex" ];
                }
              )
            ]
          );
          serveWithout = failing (
            extend "acer-swift" [
              (
                { lib, ... }:
                {
                  sam.workers.codexAuthFile = lib.mkForce null;
                  sam.workers.codexEgress.serveFleet = true;
                }
              )
            ]
          );
        };
      };

    # acer's Caddyfile as deployed (realised, so caddy fmt has run) and the Caddy that runs it
    caddy-edge = {
      caddy = lib.getExe acer.services.caddy.package;
      inherit (acer.services.caddy) configFile enableReload;
      sites = {
        herman = "${hosts.acer-swift.pkgs.hermanWeb}";
      };
      chatStreams = acer.systemd.sockets.open-webui-proxy.listenStreams;
      fleet = lib.mapAttrs (_: h: h.address) acer.sam.fleet.hosts;
      ntfyPort = acer.sam.fleet.ntfy.port;
      edgeMetrics = {
        address = acer.sam.fleet.hosts.${acer.sam.fleet.listeners.edge-metrics.host}.address;
        inherit (acer.sam.fleet.listeners.edge-metrics) port;
      };
      # what lenovo's AdGuard answers for the names, and what black-pi's blackbox probes
      rewrites = lenovo.homelab.dns.rewrites;
      prometheusConfig = hosts.black-pi.config.services.prometheus.configText;
      cert = { inherit (acer.security.acme.certs."sammasak.dev") directory extraDomainNames; };
      failing = {
        acer = failing acer;
        noCaddy = failing (
          extend "acer-swift" [ ({ lib, ... }: { services.caddy.enable = lib.mkForce false; }) ]
        );
      };
    };

    # asus's CUDA Ollama as deployed, and the seeded cases: the same host without hardware.graphics, and with
    # graphics but no NVIDIA library in the drivers env (its gpu check as a .drv, context discarded: the seed must
    # fail in the test, not in the probe's build)
    ollama-gpu =
      let
        gpuCheck =
          c:
          builtins.unsafeDiscardStringContext (
            (lib.findFirst (d: d.name == "asus-ollama-gpu-check") null c.system.checks).drvPath or ""
          );
      in
      {
        failing = {
          asus = failing hosts.asus-b460m.config;
          powerHigh = failing (
            extend "asus-b460m" [ ({ lib, ... }: { homelab.ollama.gpuPowerLimit = lib.mkForce 271; }) ]
          );
          powerLow = failing (
            extend "asus-b460m" [ ({ lib, ... }: { homelab.ollama.gpuPowerLimit = lib.mkForce 99; }) ]
          );
          ctx2k = failing (
            extend "asus-b460m" [
              ({ lib, ... }: { services.ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH = lib.mkForce "2048"; })
            ]
          );
          ctx64k = failing (
            extend "asus-b460m" [
              ({ lib, ... }: {
                services.ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH = lib.mkForce "65536";
              })
            ]
          );
          cacheAtCap = failing (
            extend "asus-b460m" [ ({ lib, ... }: { homelab.ollama.promptCacheMiB = lib.mkForce 8192; }) ]
          );
          noGraphics = failing (
            extend "asus-b460m" [ ({ lib, ... }: { hardware.graphics.enable = lib.mkForce false; }) ]
          );
        };
        powerUnit = {
          inherit (hosts.asus-b460m.config.systemd.services.nvidia-power-limit)
            wantedBy
            before
            after
            requiredBy
            ;
          inherit (hosts.asus-b460m.config.systemd.services.nvidia-power-limit.serviceConfig) Type;
          # the path only: with its context the probe would realise asus's nvidia-x11 on every gate host (#502)
          ExecStart = builtins.unsafeDiscardStringContext hosts.asus-b460m.config.systemd.services.nvidia-power-limit.serviceConfig.ExecStart;
          timeout =
            hosts.asus-b460m.config.systemd.services.nvidia-power-limit.serviceConfig.TimeoutStartSec or null;
          persistenced = hosts.asus-b460m.config.hardware.nvidia.nvidiaPersistenced;
          remain =
            hosts.asus-b460m.config.systemd.services.nvidia-power-limit.serviceConfig.RemainAfterExit or false;
          ollamaRequires = hosts.asus-b460m.config.systemd.services.ollama.requires;
          ollamaBindsTo = hosts.asus-b460m.config.systemd.services.ollama.bindsTo;
        };
        check = {
          asus = gpuCheck hosts.asus-b460m.config;
          noNvidiaLibs = gpuCheck (
            extend "asus-b460m" [ ({ lib, ... }: { hardware.graphics.extraPackages = lib.mkForce [ ]; }) ]
          );
        };
      };

    # acer's ak wrapper and the server unit environment it copies
    authentik = {
      ak = lib.findFirst (p: (p.name or "") == "ak") null acer.environment.systemPackages;
      envKeys = builtins.attrNames acer.systemd.services.authentik.environment;
      units = lib.genAttrs [ "authentik" "authentik-worker" ] (n: {
        runtimeDirectory = acer.systemd.services.${n}.serviceConfig.RuntimeDirectory or null;
        multiprocDir = acer.systemd.services.${n}.environment.PROMETHEUS_MULTIPROC_DIR or null;
      });
    };

    tailscale = {
      enabled = lib.mapAttrs (_: h: h.config.services.tailscale.enable) hosts;
      option = lib.mapAttrs (_: h: h.config.homelab.tailscale.enable or null) hosts;
      inherit (lenovo.sam.fleet) lanCidr;
      inherit (lenovo.services.tailscale) extraSetFlags authKeyFile port;
      udpPorts = lenovo.networking.firewall.allowedUDPPorts;
      restartIfChanged = lenovo.systemd.services.tailscale-autoconnect.restartIfChanged or null;
      script = builtins.unsafeDiscardStringContext (
        lenovo.systemd.services.tailscale-autoconnect.script or ""
      );
    };

    tailscale-gro = {
      dropIn = lenovo.environment.etc."systemd/network/99-default.link.d/tailscale-gro.conf".text or null;
      links = builtins.filter (lib.hasSuffix ".link") (builtins.attrNames lenovo.systemd.network.units);
      oneshot = lenovo.systemd.services ? tailscale-gro-tune;
      systemdVersion = lenovo.systemd.package.version;
    };

    # scripts/test-shunt-metrics.py: lenovo and acer (with its guests) run it, msi imports it off; context discarded
    shunt-metrics =
      let
        facts =
          c:
          builtins.fromJSON (
            builtins.unsafeDiscardStringContext (
              builtins.toJSON {
                flags = c.services.prometheus.exporters.node.extraFlags;
                tmpfiles = c.systemd.tmpfiles.rules;
                service = c.systemd.services.shunt-metrics.serviceConfig or null;
                environment = c.systemd.services.shunt-metrics.environment or null;
                timer = c.systemd.timers.shunt-metrics.timerConfig or null;
                failing = failing c;
                stateDir = c.services.devEnvironments.stateDir;
                # per declared guest: its unit's command and timer, its declared switch and whether its Claude
                # settings register the shunt Read hook
                guests = lib.mapAttrs (n: _: {
                  exec = c.systemd.services."shunt-metrics-guest-${n}".serviceConfig.ExecStart or null;
                  timer = c.systemd.timers."shunt-metrics-guest-${n}".timerConfig or null;
                  declared = c.containers.${n}.config.sam.claude.bulkReader.enable;
                  readHook = lib.any (e: e.matcher or "" == "Read") (
                    (hm c.containers.${n}.config).programs.claude-code.settings.hooks.PreToolUse or [ ]
                  );
                }) c.services.devEnvironments.instances;
              }
            )
          );
      in
      {
        enabled = lib.mapAttrs (_: h: h.config.homelab.shuntMetrics.enable or false) hosts;
        imported = lib.mapAttrs (_: h: h.options ? homelab.shuntMetrics) hosts;
        username = lenovo.sam.profile.username;
        on = facts lenovo;
        acer = facts acer;
        off = facts msi;
        offDevTools = failing (
          # the flake's copy: black-pi imports node-exporter.nix from it, and a second path declares its options twice
          extend "black-pi" [
            "${flake}/modules/homelab/shunt-metrics.nix"
            { homelab.shuntMetrics.enable = true; }
          ]
        );
      };

    # every host, so a collector enabled anywhere else is seen; context discarded: nothing here needs a build
    journal-collector =
      let
        facts =
          c:
          builtins.fromJSON (
            builtins.unsafeDiscardStringContext (
              builtins.toJSON {
                enable = c.homelab.journalCollector.enable or false;
                hostName = c.networking.hostName;
                alloy = c.services.alloy.enable;
                config = c.homelab.alloy.fragments.journal or null;
                execStart = c.systemd.services.alloy.serviceConfig.ExecStart or null;
                checks = map (d: d.name) c.system.checks;
                flags = c.services.alloy.extraFlags;
                environmentFile = c.services.alloy.environmentFile;
                unit = lib.genAttrs [ "onFailure" "startLimitIntervalSec" "startLimitBurst" ] (
                  n: c.systemd.services.alloy.${n} or null
                );
                configPath = c.services.alloy.configPath;
                service = lib.genAttrs [
                  "ExecStartPost"
                  "TimeoutStartSec"
                  "MemoryMax"
                  "MemorySwapMax"
                  "RestartSec"
                  "LoadCredential"
                  "EnvironmentFile"
                ] (n: c.systemd.services.alloy.serviceConfig.${n} or null);
                failed = c.systemd.services.alloy-failed.script or null;
              }
            )
          );
      in
      {
        hosts = lib.mapAttrs (_: h: facts h.config) hosts;
        deployNodes = builtins.attrNames flake.deploy.nodes;
        refused = {
          noFragment = failing (
            extend "naked-pi" [
              ../modules/homelab/alloy.nix
              { services.alloy.enable = true; }
            ]
          );
          badName = failing (
            extend "naked-pi" [
              ../modules/homelab/alloy.nix
              {
                services.alloy.enable = true;
                homelab.alloy.fragments."a/b" = "";
              }
            ]
          );
          otlpOffEdge = failing (
            extend "lenovo" [
              "${flake}/modules/homelab/monitoring/alloy-otlp.nix"
              { homelab.alloyOtlp.enable = true; }
            ]
          );
        };
        merged = {
          acerLevel =
            (extend "acer-swift" [ { homelab.alloy.stabilityLevel = "public-preview"; } ])
            .homelab.alloy.stabilityLevel;
          msi =
            lib.getAttrs [ "stabilityLevel" "memoryMiB" "address" ]
              (extend "msi-ms7758" [
                {
                  homelab.alloy = {
                    stabilityLevel = "public-preview";
                    memoryMiB = 300;
                    address = "127.0.0.1";
                  };
                }
                {
                  homelab.alloy = {
                    stabilityLevel = "generally-available";
                    memoryMiB = 200;
                    address = "0.0.0.0";
                  };
                }
              ]).homelab.alloy;
          budgeted =
            let
              s =
                (extend "msi-ms7758" [
                  {
                    sam.memory.ram = "64G";
                    homelab.alloy.memoryMiB = 300;
                  }
                ]).systemd.services.alloy.serviceConfig;
            in
            lib.genAttrs [ "MemoryMax" "MemorySwapMax" ] (n: s.${n} or null);
        };
        # the negative case: the hosts check must see the module enabled on naked-pi, the one host without it
        seeded = facts (
          extend "naked-pi" [
            ../modules/homelab/journal-collector.nix
            {
              homelab.journalCollector = {
                enable = true;
                lokiUrl = "http://loki.example/loki/api/v1/push";
              };
            }
          ]
        );
      };

    # each paging unit's script and sam.workers.ntfyUrl on every host, pi-ticket's wrapper on the Pi hosts with the
    # gateway listener, and the seeded cases: acer without the runtime-host role's sam.workers.ntfyUrl, Loki and the
    # collector on naked-pi with no URL set, an empty URL, ntfy off its fleet host and a host redefining a fleet fact;
    # context discarded: nothing here needs a build
    fleet-endpoints =
      let
        pages =
          c:
          builtins.fromJSON (
            builtins.unsafeDiscardStringContext (
              builtins.toJSON (
                lib.filterAttrs (_: v: v != null) (
                  lib.genAttrs [ "caddy-failed" "alloy-failed" "loki-failed" ] (
                    n: c.systemd.services.${n}.script or null
                  )
                )
                // {
                  workers = c.sam.workers.ntfyUrl;
                }
              )
            )
          );
        evaluates = x: (builtins.tryEval (builtins.deepSeq x x)).success;
        collector = [
          ../modules/homelab/journal-collector.nix
          { homelab.journalCollector.enable = true; }
        ];
      in
      {
        inherit (acer.sam.fleet) pageUrl;
        ntfyAddress = acer.sam.fleet.hosts.${acer.sam.fleet.ntfy.host}.address;
        inherit (acer.sam.fleet.ntfy) port;
        hosts = lib.mapAttrs (_: h: pages h.config) hosts;
        # pi-ticket's wrapper text on every sam.profile.pi host, and the gateway listener it must name
        piTicket = lib.mapAttrs (
          _: h:
          builtins.unsafeDiscardStringContext (
            (lib.findFirst (p: (p.name or "") == "pi-ticket") { } (hm h.config).home.packages).text or ""
          )
        ) (lib.filterAttrs (_: h: h.config.sam.profile.pi) hosts);
        gatewayApi = {
          inherit (acer.sam.fleet.listeners.gateway-api) url host port;
          address = acer.sam.fleet.hosts.${acer.sam.fleet.listeners.gateway-api.host}.address;
        };
        gatewayAdmin = {
          inherit (acer.sam.fleet.listeners.gateway-admin)
            url
            host
            port
            from
            ;
          address = acer.sam.fleet.hosts.${acer.sam.fleet.listeners.gateway-admin.host}.address;
        };
        seeded = {
          acerWithoutWorkersUrl = pages (
            extend "acer-swift" [ ({ lib, ... }: { sam.workers.ntfyUrl = lib.mkForce null; }) ]
          );
          nakedPi = pages (
            extend "naked-pi" (
              collector
              ++ [
                ../modules/homelab/loki.nix
                { homelab.loki.enable = true; }
              ]
            )
          );
          emptyUrl = evaluates (
            (extend "naked-pi" (collector ++ [ { homelab.failurePages.alloy.url = ""; } ]))
            .systemd.services.alloy-failed.script
          );
          ntfyOffHost = failing (
            extend "acer-swift" [
              ../modules/homelab/ntfy.nix
              { homelab.ntfy.enable = true; }
            ]
          );
          fleetRedefined =
            evaluates
              (extend "naked-pi" [ { sam.fleet.ntfy.port = 2587; } ]).sam.fleet.pageUrl;
        };
      };

    # the fleet's ports (scripts/test-fleet-contract.py scans the tree for them), every host's rendered firewall
    # against the sam.fleet listeners and public entries, the port each listener's service binds, and the seeded
    # cases: a port off its fleet fact, an opening the facts do not list, lenovo's machines or jump hosts off the
    # runtime hosts of hosts.nix, a collector on a host without a fleet address
    fleet-contract =
      let
        blackPi = hosts.black-pi.config;
        withSites =
          host: sites:
          let
            fleetModule = "${flake}/modules/core/fleet.nix";
          in
          extend host [
            {
              disabledModules = [ fleetModule ];
              imports = [
                (
                  args:
                  let
                    m = import fleetModule args;
                  in
                  m // { config = lib.recursiveUpdate m.config { sam.fleet = { inherit sites; }; }; }
                )
              ];
            }
          ];
        inherit (lenovo.sam) herdr;
        inherit (lenovo.sam.fleet) listeners;
        ports = i: {
          inherit (i)
            allowedTCPPorts
            allowedUDPPorts
            allowedTCPPortRanges
            allowedUDPPortRanges
            ;
        };
      in
      {
        ports = {
          ntfy = lenovo.sam.fleet.ntfy.port;
          loki = listeners.loki.port;
        };
        windowed = lib.attrNames (lib.filterAttrs (_: h: h.power != null) lenovo.sam.fleet.hosts);
        deployNodes = lib.attrNames flake.deploy.nodes;
        # pkgs/platform-record/platform_record.py's default Loki, run without Nix, is checked against this
        lokiUrl = listeners.loki.url;
        listeners = lib.mapAttrs (_: l: {
          inherit (l)
            host
            port
            proto
            from
            ;
        }) listeners;
        inherit (lenovo.sam.fleet) public lanCidr;
        ntfy = {
          baseUrl = lenovo.services.ntfy-sh.settings.base-url;
          options = lib.attrNames hosts.lenovo.options.homelab.ntfy;
          inherit (lenovo.sam.fleet) domain;
        };
        # a listener's or ntfy's address:port, which the tree names by its inside name instead
        pairs = lib.mapAttrsToList (_: e: {
          literal = "${lenovo.sam.fleet.hosts.${e.host}.address}:${toString e.port}";
          name = "${e.dnsName}:${toString e.port}";
        }) (listeners // { inherit (lenovo.sam.fleet) ntfy; });
        firewall = lib.mapAttrs' (
          _: h:
          let
            fw = h.config.networking.firewall;
          in
          lib.nameValuePair h.config.networking.hostName (
            ports fw
            // {
              inherit (fw)
                enable
                backend
                extraCommands
                extraInputRules
                trustedInterfaces
                ;
              interfaces = lib.mapAttrs (_: ports) fw.interfaces;
            }
          )
        ) hosts;
        # what the services bind, a drift check: each takes its port from its listener, so a new listener needs no
        # entry here (scripts/test-fleet-contract.py); the gateway's toml is asserted in llm-gateway.nix
        bound = {
          alertmanager = blackPi.services.prometheus.alertmanager.port;
          # the metrics server's virtual host, http://:<port> (edge.nix)
          edge-metrics = lib.head (
            lib.concatLists (
              lib.filter (m: m != null) (
                map (builtins.match "http://:([0-9]+)") (lib.attrNames acer.services.caddy.virtualHosts)
              )
            )
          );
          prometheus = blackPi.services.prometheus.port;
          grafana = blackPi.services.grafana.settings.server.http_port;
          loki = blackPi.services.loki.configuration.server.http_listen_port;
          ollama-msi = msi.services.ollama.port;
          ollama-asus = hosts.asus-b460m.config.services.ollama.port;
          exec-pool-db = acer.services.postgresql.settings.port;
          alloy-http = acer.homelab.alloy.port;
        }
        // lib.mapAttrs' (
          _: h:
          lib.nameValuePair "node-exporter-${h.config.networking.hostName}" h.config.services.prometheus.exporters.node.port
        ) (removeAttrs hosts [ "naked-pi" ])
        # the GPU hosts' exporters (gpu-exporter.nix, on where sam.fleet says gpu)
        // lib.mapAttrs' (
          _: h:
          lib.nameValuePair "nvidia-gpu-${h.config.networking.hostName}" h.config.services.prometheus.exporters.nvidia-gpu.port
        ) (lib.filterAttrs (_: h: h.config.homelab.gpuTelemetry.enable or false) hosts)
        # harmonia's bind, [::]:<port>, on each host that serves a store cache (store-cache.nix)
        // lib.mapAttrs' (
          _: h:
          lib.nameValuePair "store-cache-${h.config.networking.hostName}" (
            lib.last (lib.splitString ":" h.config.services.harmonia.cache.settings.bind)
          )
        ) (lib.filterAttrs (_: h: h.config.sam.storeCache.enable) hosts);
        addresses = lib.mapAttrs (_: h: [ h.address ] ++ h.extraAddresses) lenovo.sam.fleet.hosts;
        sleeps = lib.mapAttrs (_: h: h.sleeps) lenovo.sam.fleet.hosts;
        ntfyEndpoint = { inherit (lenovo.sam.fleet.ntfy) host port proto; };
        insideNames = lib.concatMap (j: map (c: c.labels.name) j.static_configs) (
          lib.filter (j: j.job_name == "inside-names")
            (builtins.fromJSON (builtins.unsafeDiscardStringContext blackPi.services.prometheus.configText))
            .scrape_configs
        );
        machines = map (m: m.target) herdr.machines;
        jumpHosts = lenovo.services.devEnvironments.jumpHosts;
        failing = {
          hosts = lib.mapAttrs (_: h: failing h.config) hosts;
          lenovo = failing lenovo;
          blackPi = failing blackPi;
          openPort = failing (extend "acer-swift" [ { networking.firewall.allowedTCPPorts = [ 9999 ]; } ]);
          upstreamOpen = failing (
            extend "msi-ms7758" [ { services.prometheus.exporters.node.openFirewall = true; } ]
          );
          strayRule = failing (
            extend "lenovo" [
              {
                networking.firewall.extraCommands = "iptables -w -A nixos-fw -s 192.168.10.50 -p tcp --dport 9100 -j nixos-fw-accept";
              }
            ]
          );
          trusted = failing (extend "black-pi" [ { networking.firewall.trustedInterfaces = [ "eth0" ]; } ]);
          dnsAnySource = failing (
            extend "lenovo" [
              {
                networking.firewall = {
                  allowedUDPPorts = [ 53 ];
                  allowedTCPPorts = [ 853 ];
                };
              }
            ]
          );
          lokiAnySource = failing (
            extend "black-pi" [ { networking.firewall.allowedTCPPorts = [ listeners.loki.port ]; } ]
          );
          ntfyElsewhere = failing (
            extend "msi-ms7758" [
              ../modules/homelab/ntfy.nix
              { homelab.ntfy.enable = true; }
            ]
          );
          lanUnlisted = failing (extend "acer-swift" [ { sam.firewall.lanPorts = [ { port = 9998; } ]; } ]);
          lokiLoopback = failing (
            extend "black-pi" [ ({ lib, ... }: { homelab.loki.listenAddress = lib.mkForce "127.0.0.1"; }) ]
          );
          siteUnlisted = failing (withSites "acer-swift" (lib.remove "herman" acer.sam.fleet.sites));
          probeExceptionUnlisted = failing (withSites "black-pi" (lib.remove "ntfy" acer.sam.fleet.sites));
          machineForgotten = failing (
            extend "lenovo" [
              (
                { lib, ... }:
                {
                  sam.herdr.machines = lib.mkForce (lib.filter (m: m.target != "asus-b460m") herdr.machines);
                }
              )
            ]
          );
          jumpHostRemoved = failing (
            extend "lenovo" [ { services.devEnvironments.jumpHosts.old = "old-host"; } ]
          );
          exporterOffFleet = failing (extend "naked-pi" [ ../modules/homelab/monitoring/node-exporter.nix ]);
          collectorOffFleet = failing (
            extend "naked-pi" [
              ../modules/homelab/journal-collector.nix
              { homelab.journalCollector.enable = true; }
            ]
          );
        };
      };
  };
in
{
  inherit sections;
  json = hosts.lenovo.pkgs.writeText "gate-probe.json" (
    builtins.toJSON (if only == null then sections else lib.getAttrs only sections)
  );
}
