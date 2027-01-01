{
  config,
  lib,
  self,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  lenovo = hosts.lenovo.config;
  acer = hosts.acer-swift.config;
  msi = hosts.msi-ms7758.config;
  hm = c: c.home-manager.users.lukas;
  claudeOf = c: {
    inherit (hm c) home-files;
    settings = (hm c).programs.claude-code.settings;
    fish = (hm c).programs.fish.functions;
    package = (hm c).programs.claude-code.package;
    finalPackage = (hm c).programs.claude-code.finalPackage;
    activation = (hm c).home.activation.acceptClaudeStartupDialogs.data or null;
    services = builtins.attrNames (hm c).systemd.user.services;
  };
  failing = c: map (a: a.message) (builtins.filter (a: !a.assertion) c.assertions);
  extend = host: modules: (hosts.${host}.extendModules { inherit modules; }).config;
  noSuspendOf =
    host: seeds:
    let
      c = hosts.${host}.config;
      modulesPath = "${self.inputs.nixpkgs}/nixos/modules";
      inherit (lib) mkOption types;
      kinds = [
        "service"
        "socket"
        "timer"
        "path"
        "target"
        "slice"
      ];
      unit = types.submodule {
        freeformType = types.lazyAttrsOf types.anything;
        options = {
          enable = mkOption {
            type = types.bool;
            default = true;
          };
          where = mkOption {
            type = types.str;
            default = "";
          };
        }
        // lib.genAttrs [ "wantedBy" "requiredBy" "upheldBy" "wants" "requires" "upholds" ] (
          _:
          mkOption {
            type = types.listOf types.str;
            default = [ ];
          }
        );
      };
      etc = types.submodule (
        { name, ... }:
        {
          freeformType = types.lazyAttrsOf types.anything;
          options = {
            enable = mkOption {
              type = types.bool;
              default = true;
            };
            target = mkOption {
              type = types.str;
              default = name;
            };
          };
        }
      );
      lines = mkOption {
        type = types.lines;
        default = "";
      };
    in
    (lib.evalModules {
      specialArgs = { inherit modulesPath; };
      modules = [
        ../modules/core/no-suspend.nix
        ../modules/hardware/thermal.nix
        {
          options = {
            assertions = mkOption { type = types.listOf types.unspecified; };
            boot = mkOption { type = types.anything; };
            services = mkOption {
              type = types.attrsOf types.anything;
              default = { };
            };
            environment.etc = mkOption {
              type = types.attrsOf etc;
              default = { };
            };
            powerManagement = {
              resumeCommands = lines;
              powerDownCommands = lines;
            };
            systemd = {
              sleep = mkOption { type = types.anything; };
              units = mkOption {
                type = types.attrsOf unit;
                default = { };
              };
              mounts = mkOption {
                type = types.listOf unit;
                default = [ ];
              };
              automounts = mkOption {
                type = types.listOf unit;
                default = [ ];
              };
            }
            // lib.genAttrs (map (kind: "${kind}s") kinds) (
              _:
              mkOption {
                type = types.attrsOf unit;
                default = { };
              }
            );
          };
          config = {
            sam.noSuspend.enable = c.sam.noSuspend.enable;
            sam.thermal = { inherit (c.sam.thermal) enable platform energyPerformancePreference; };
          };
        }
        (
          { config, ... }:
          {
            _file = "${modulesPath}/system/boot/systemd.nix";
            config.systemd.units = lib.mkMerge (
              map (
                kind:
                lib.mapAttrs' (
                  name: u: lib.nameValuePair "${name}.${kind}" { inherit (u) enable; }
                ) config.systemd."${kind}s"
              ) kinds
            );
          }
        )
        (
          { config, ... }:
          {
            _file = "${modulesPath}/services/hardware/thinkfan.nix";
            config.systemd.services = lib.mkIf (config.services.thinkfan.enable or false) {
              thinkfan-wakeup.wantedBy = [ "sleep.target" ];
              thinkfan-sleep.wantedBy = [ "sleep.target" ];
            };
          }
        )
      ]
      ++ seeds;
    }).config;
  sections = {
    caddy-edge = {
      caddy = lib.getExe acer.services.caddy.package;
      inherit (acer.services.caddy) configFile enableReload;
      sites = {
        herman = "${hosts.acer-swift.pkgs.hermanWeb}";
        apex = (lib.findFirst (d: d.name == "caddy-edge-check") { } acer.system.checks).facts.apexRoot;
      };
      fleet = lib.mapAttrs (_: h: h.address) acer.sam.fleet.hosts;
      ntfyPort = acer.sam.fleet.ntfy.port;
      assistantPort = acer.homelab.assistant.port;
      inherit (acer.sam.fleet) lanCidr;
      artexUi =
        let
          l = acer.sam.fleet.listeners.artex-ui;
        in
        "${acer.sam.fleet.hosts.${l.host}.address}:${toString l.port}";
      edgeMetrics = {
        address = acer.sam.fleet.hosts.${acer.sam.fleet.listeners.edge-metrics.host}.address;
        inherit (acer.sam.fleet.listeners.edge-metrics) port;
      };
      rewrites = lenovo.homelab.dns.rewrites;
      prometheusConfig = hosts.black-pi.config.services.prometheus.configText;
      cert = { inherit (acer.security.acme.certs."sammasak.dev") directory extraDomainNames; };
      failing.acer = failing acer;
    };
    journal-collector =
      let
        facts =
          c:
          builtins.fromJSON (
            builtins.unsafeDiscardStringContext (
              builtins.toJSON {
                enable = c.homelab.journalCollector.enable or false;
                hostName = c.networking.hostName;
                memoryBudget = (c.sam.memory.ram or null) != null;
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
        deployNodes = builtins.attrNames config.flake.deploy.nodes;
        refused = {
          noFragment = failing (
            extend "black-pi" [ ({ lib, ... }: { homelab.alloy.fragments = lib.mkForce { }; }) ]
          );
          badName = failing (extend "black-pi" [ { homelab.alloy.fragments."a/b" = ""; } ]);
          otlpOffEdge = failing (
            extend "lenovo" [
              "${self}/modules/homelab/monitoring/alloy-otlp.nix"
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
        seeded = facts (
          extend "msi-ms7758" [
            (
              { lib, ... }:
              {
                homelab.journalCollector.enable = lib.mkForce false;
                services.alloy.enable = lib.mkForce false;
              }
            )
          ]
        );
      };
    known-hosts = {
      pinned = {
        lenovo = lenovo.programs.ssh.knownHosts;
        acer-swift = acer.programs.ssh.knownHosts;
      };
      knownHostsFile = lenovo.environment.etc."ssh/ssh_known_hosts".text;
      sshConfig = lib.mapAttrs (_: c: c.environment.etc."ssh/ssh_config".text) {
        inherit lenovo;
        acer-swift = acer;
      };
      sshOpts = lib.mapAttrs (_: n: n.sshOpts) (
        lib.getAttrs [ "lenovo" "acer-swift" "black-pi" ] config.flake.deploy.nodes
      );
      sops =
        let
          files = c: lib.mapAttrs (_: s: lib.removePrefix "${self}/" (toString s.sopsFile)) c.sops.secrets;
        in
        {
          hosts = builtins.mapAttrs (_: h: {
            inherit (h.config.networking) hostName;
            files = files h.config;
            keys = lib.mapAttrs (_: s: { inherit (s) key format; }) h.config.sops.secrets;
            age = { inherit (h.config.sops.age) sshKeyPaths keyFile generateKey; };
            gnupg = { inherit (h.config.sops.gnupg) home sshKeyPaths; };
          }) hosts;
          seeded = files (
            extend "black-pi" [ ({ lib, ... }: { sam.profile.nativeOtel = lib.mkForce true; }) ]
          );
        };
      deployNodes = builtins.attrNames config.flake.deploy.nodes;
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
    power-schedule =
      let
        fleetModule = "${self}/modules/core/fleet.nix";
        unitsOf =
          c:
          lib.mapAttrs (_: u: u.text) (
            lib.filterAttrs (
              n: _:
              lib.hasInfix "-wake." n
              || lib.hasInfix "-scheduled-shutdown." n
              || lib.hasPrefix "wol-" n
              || lib.hasPrefix "night-quiet" n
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
        hosts = {
          units = lib.mapAttrs (_: h: unitsOf h.config) hosts;
          links = lib.mapAttrs (
            _: h:
            lib.mapAttrs' (n: e: lib.nameValuePair (lib.removePrefix "systemd/network/" n) (toString e.source))
              (
                lib.filterAttrs (
                  n: _: lib.hasPrefix "systemd/network/" n && lib.hasSuffix ".link" n
                ) h.config.environment.etc
              )
          ) hosts;
          storeSlots = lib.mapAttrs (_: h: {
            gc = h.config.nix.gc.dates;
            optimise = h.config.nix.optimise.dates;
          }) hosts;
          shutdownHooks = lib.mapAttrs (_: h: lib.mapAttrs (_: toString) h.config.systemd.shutdown) hosts;
          fleet = lib.mapAttrs (_: h: {
            inherit (h)
              sleeps
              power
              quiet
              alwaysOnUntilOwnerSays
              ;
          }) lenovo.sam.fleet.hosts;
          inherit (lenovo.sam.fleet) night;
          failing = {
            lenovo = failing lenovo;
            msi = failing msi;
            asus = failing hosts.asus-b460m.config;
          };
        };
        seeded = {
          asIs = storeSlotsWith msiPower;
          acrossMidnight = storeSlotsWith (msiPower // { off = "Mon-Fri 07:00"; });
          noDays = storeSlotsWith (msiPower // { wake = "08:30"; });
          everyDay = storeSlotsWith (msiPower // { wake = "*-*-* 08:30"; });
          seconds = storeSlotsWith (msiPower // { off = "Mon-Fri 21:00:00"; });
          sleepingWaker = failing (extend "msi-ms7758" [ { sam.powerSchedule.waker.enable = true; } ]);
          noWol = failing (
            extend "asus-b460m" [
              { sam.fleet.hosts.asus-b460m.alwaysOnUntilOwnerSays = lib.mkForce "2026-12-21"; }
              ({ lib, ... }: { networking.interfaces.eno1.wakeOnLan.enable = lib.mkForce false; })
            ]
          );
          quietNoPstate = failing (
            extend "acer-swift" [ { boot.kernelParams = [ "intel_pstate=disable" ]; } ]
          );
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

    tailscale-gro = {
      dropIn = lenovo.environment.etc."systemd/network/99-default.link.d/tailscale-gro.conf".text or null;
      links = builtins.filter (lib.hasSuffix ".link") (builtins.attrNames lenovo.systemd.network.units);
      oneshot = lenovo.systemd.services ? tailscale-gro-tune;
      systemdVersion = lenovo.systemd.package.version;
    };
    worker-permissions = {
      "acer-swift/probe" =
        let
          guest =
            (extend "acer-swift" [
              ({ lib, ... }: { services.devEnvironments.instances = lib.mkForce { probe = { }; }; })
            ]).containers.probe.config;
        in
        claudeOf guest
        // {
          workerStart = lib.getExe (
            lib.findFirst (
              p: (p.pname or p.name or "") == "worker-start"
            ) (throw "worker-permissions: the guest has no worker-start") guest.environment.systemPackages
          );
        };
      lenovo = claudeOf lenovo // {
        inherit (lenovo.sam.herdr) trustedDirs;
      };
      msi-ms7758.fish.claude = (hm msi).programs.fish.functions.claude or null;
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
          noSuspendOf "acer-swift" [
            {
              systemd.services.resume-hook = {
                wantedBy = [ "suspend.target" ];
                script = "true";
              };
            }
          ]
        );
        wrappedTimer = failing (
          noSuspendOf "acer-swift" [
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
          noSuspendOf "msi-ms7758" [ { systemd.targets.suspend.wants = [ "resume-want.service" ]; } ]
        );
        resumeCommands = failing (noSuspendOf "black-pi" [ { powerManagement.resumeCommands = "true"; } ]);
        upstreamHookTouched = failing (
          noSuspendOf "lenovo" [ { systemd.services.thinkfan-sleep.serviceConfig.Nice = 1; } ]
        );
        upstreamResume = failing (
          noSuspendOf "black-pi" [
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
          noSuspendOf "acer-swift" [
            {
              systemd.units."resume-unit.service" = {
                text = "";
                wantedBy = [ "suspend-then-hibernate.target" ];
              };
            }
          ]
        );
        targetHook = failing (
          noSuspendOf "asus-b460m" [ { systemd.targets.resume-sync.wantedBy = [ "sleep.target" ]; } ]
        );
        mountHook = failing (
          noSuspendOf "black-pi" [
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
          noSuspendOf "black-pi" [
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
          noSuspendOf "black-pi" [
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
          noSuspendOf "msi-ms7758" [
            {
              environment.etc.resume-renamed = {
                target = "systemd/system-sleep/resume-renamed";
                text = "true";
              };
            }
          ]
        );
        disabledUnit = failing (
          noSuspendOf "acer-swift" [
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
          noSuspendOf "msi-ms7758" [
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
          noSuspendOf "msi-ms7758" [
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
        sleepDir = failing (
          noSuspendOf "msi-ms7758" [ { environment.etc."systemd/system-sleep".text = ""; } ]
        );
        sleepScript = failing (
          noSuspendOf "msi-ms7758" [ { environment.etc."systemd/system-sleep/resume-script".text = "true"; } ]
        );
        shutdownHook = failing (noSuspendOf "black-pi" [ { powerManagement.powerDownCommands = "true"; } ]);
        thermalSleeps = failing (
          noSuspendOf "acer-swift" [ ({ lib, ... }: { sam.noSuspend.enable = lib.mkForce false; }) ]
        );
      };
    };
  };
  roleSeeds = builtins.attrNames sections.power-roles.seeded;
  roleChunks = lib.genList (i: lib.sublist (i * 4) 4 roleSeeds) ((builtins.length roleSeeds + 3) / 4);
  scheduleSeeds = builtins.attrNames sections.power-schedule.seeded;
  scheduleChunks = lib.genList (i: lib.sublist (i * 4) 4 scheduleSeeds) (
    (builtins.length scheduleSeeds + 3) / 4
  );
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      run = name: runAs name name;
      runAs =
        name: script: inputs': facts:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.python3 ] ++ inputs';
            facts = builtins.toJSON facts;
            passAsFile = [ "facts" ];
          }
          ''
            python3 ${self}/scripts/test-${script}.py "$factsPath"
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (
        {
          caddy-edge = run "caddy-edge" [ pkgs.openssl ] sections.caddy-edge;
          journal-collector = run "journal-collector" [ ] sections.journal-collector;
          power-schedule-hosts = runAs "power-schedule-hosts" "power-schedule" [ pkgs.systemd ] (
            sections.power-schedule.hosts
            // {
              allSeeds = scheduleSeeds;
              chunks = scheduleChunks;
              seeded = { };
              seedNames = [ ];
            }
          );
          tailscale-gro = run "tailscale-gro" [ ] sections.tailscale-gro;
          worker-permissions =
            pkgs.runCommand "worker-permissions"
              {
                nativeBuildInputs = [
                  pkgs.python3
                  pkgs.coreutils
                  pkgs.util-linux
                  pkgs.bash
                  pkgs.git
                ];
                facts = builtins.toJSON sections.worker-permissions;
                passAsFile = [ "facts" ];
              }
              ''
                cp -r ${self} repo
                chmod -R u+w repo
                patchShebangs --build repo/scripts repo/modules >/dev/null
                (cd repo && SHELL=${pkgs.bash}/bin/bash python3 scripts/test-worker-permissions.py "$factsPath")
                touch $out
              '';
          ssh-known-hosts =
            pkgs.runCommand "ssh-known-hosts"
              {
                nativeBuildInputs = with pkgs; [
                  (python3.withPackages (ps: [ ps.pyyaml ]))
                  openssh
                  ssh-to-age
                  just
                  gawk
                  bash
                  jq
                ];
                facts = builtins.toJSON sections.known-hosts;
                passAsFile = [ "facts" ];
              }
              ''
                cp -r ${self} repo
                chmod -R u+w repo
                patchShebangs --build repo/scripts >/dev/null
                (cd repo && python3 scripts/test-ssh-known-hosts.py "$factsPath")
                touch $out
              '';
          deploy-units-lenovo =
            let
              conds =
                h:
                map builtins.unsafeDiscardStringContext
                  lenovo.systemd.services."deploy-${h}".serviceConfig.ExecCondition;
              reach =
                h:
                map (c: lib.last (lib.splitString " " c)) (
                  lib.filter (lib.hasInfix "/bin/deploy-due --reachable ") (conds h)
                );
              index = f: lib.lists.findFirstIndex f null (conds "black-pi");
              due = index (lib.hasInfix "/bin/deploy-due --repo ");
              pi = index (lib.hasSuffix "/bin/deploy-due --reachable black-pi");
              needs = index (lib.hasInfix "/bin/deploy-due --needs black-pi ");
              step = if needs == null then "" else lib.elemAt (conds "black-pi") needs;
              gates = lib.concatMap (
                u:
                lib.filter (lib.hasInfix "nix-builder-window") (lib.toList (u.serviceConfig.ExecCondition or [ ]))
              ) (lib.attrValues (lib.filterAttrs (n: _: lib.hasPrefix "deploy-" n) lenovo.systemd.services));
            in
            assert lib.assertMsg (lib.length gates == 1)
              "deploy-units-lenovo: exactly one of lenovo's deploy units must carry the nix-builder-window gate, deploy-black-pi's; ${toString (lib.length gates)} do";
            assert lib.assertMsg
              (needs == due + 1 && lib.hasInfix " --unit nix-builder-window.service --node msi-ms7758 -- " step)
              "deploy-units-lenovo: lenovo's deploy-black-pi.service must run deploy-due --needs right after the due check, asking nix-builder-window.service active before it reaches msi-ms7758: lenovo builds black-pi's aarch64 derivations only through msi, which it offers as a builder only inside msi's window; --needs is at ${toString needs}, the due check at ${toString due}";
            assert lib.assertMsg (reach "black-pi" == [ "black-pi" ] && pi != null && due == pi + 1)
              "deploy-units-lenovo: lenovo's deploy-black-pi.service must check only black-pi reachable, right before the due check, and reach msi-ms7758 only through deploy-due --needs (homelab.deployUnits.hosts.black-pi.needsOnlyToBuild); it checks ${builtins.toJSON (reach "black-pi")}, the due check at ${toString due}";
            assert lib.assertMsg (reach "msi-ms7758" == [ "msi-ms7758" ])
              "deploy-units-lenovo: lenovo's deploy-msi-ms7758.service must check only msi-ms7758 reachable; it checks ${builtins.toJSON (reach "msi-ms7758")}";
            pkgs.writeText "deploy-units-lenovo" "ok";
          power-roles-hosts =
            let
              baseline = lib.filterAttrs (_: m: m != [ ]) (
                lib.mapAttrs (host: _: failing (noSuspendOf host [ ])) hosts
              );
            in
            assert lib.assertMsg (baseline == { })
              "power-roles-hosts: no-suspend.nix and thermal.nix evaluated alone with each host's facts and no seed must fail no assertion; ${builtins.toJSON baseline}";
            runAs "power-roles-hosts" "power-roles" [ ] {
              inherit (sections.power-roles) hosts;
              allSeeds = roleSeeds;
              chunks = roleChunks;
              seeded = { };
              seedNames = [ ];
            };
        }
        // lib.listToAttrs (
          lib.imap0 (
            i: names:
            lib.nameValuePair "power-roles-seeds-${toString i}" (
              runAs "power-roles-seeds-${toString i}" "power-roles" [ ] {
                seeded = lib.getAttrs names sections.power-roles.seeded;
                seedNames = names;
              }
            )
          ) roleChunks
        )
        // lib.listToAttrs (
          lib.imap0 (
            i: names:
            lib.nameValuePair "power-schedule-seeds-${toString i}" (
              runAs "power-schedule-seeds-${toString i}" "power-schedule" [ ] {
                seeded = lib.getAttrs names sections.power-schedule.seeded;
                seedNames = names;
              }
            )
          ) scheduleChunks
        )
      );
    };
}
