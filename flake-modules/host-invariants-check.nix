{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  pagesOf =
    c: seed:
    (lib.evalModules {
      specialArgs = { inherit (hosts.black-pi) pkgs; };
      modules = [
        ../modules/homelab/failure-pages.nix
        {
          options = {
            assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
            sam.fleet.pageUrl = lib.mkOption { type = lib.types.str; };
            sops = lib.mkOption { type = lib.types.anything; };
            systemd = lib.mkOption { type = lib.types.anything; };
          };
          config = {
            sam.fleet.pageUrl = c.sam.fleet.pageUrl;
            homelab.failurePages = lib.mapAttrs (_: p: { inherit (p) unit message; }) c.homelab.failurePages;
            systemd.services = lib.mapAttrs' (
              _: p: lib.nameValuePair p.unit { serviceConfig.ExecStart = "stub"; }
            ) c.homelab.failurePages;
          };
        }
        seed
      ];
    }).config;
  evaluates = x: (builtins.tryEval (builtins.deepSeq x x)).success;
  fails = msg: c: lib.any (lib.hasInfix msg) (failing c);
  expect =
    check: name: ok:
    lib.assertMsg ok "${check}: ${name}";
  bytes =
    v:
    let
      m = builtins.match "([0-9]+)([KMG]?)" (toString v);
    in
    if m == null then
      null
    else
      lib.toInt (lib.elemAt m 0)
      * {
        "" = 1;
        K = 1024;
        M = 1048576;
        G = 1073741824;
      }
      .${lib.elemAt m 1};
  GiB = 1073741824;

  piTicket =
    host:
    let
      c = hosts.${host}.config;
      admin = c.sam.fleet.listeners.gateway-admin;
      text =
        (lib.findFirst (p: (p.name or "") == "pi-ticket") { } c.home-manager.users.lukas.home.packages).text
          or "";
      line = ''export PI_TICKET_GATEWAY_URL="''${PI_TICKET_GATEWAY_URL:-${admin.url}}"'';
      names =
        t:
        let
          lines = map lib.trim (lib.splitString "\n" t);
          run = lib.lists.findFirstIndex (
            l: lib.hasPrefix "exec bash " l && lib.hasSuffix ''/pi-ticket "$@"'' l
          ) null lines;
        in
        run != null && lib.elem line (lib.take run lines);
      withoutExport = lib.concatStringsSep "\n" (
        lib.filter (l: !lib.hasInfix "PI_TICKET_GATEWAY_URL" l) (lib.splitString "\n" text)
      );
      x = expect "fleet-endpoints-${host}";
    in
    assert x "pi-ticket's wrapper runs `${line}` before its exec" (names text);
    assert x "seeded: a wrapper without the export is caught" (!names withoutExport);
    assert x "seeded: a wrapper naming another address is caught" (
      !names (builtins.replaceStrings [ admin.url ] [ "http://10.43.0.80:8080" ] text)
    );
    assert x "seeded: a wrapper naming the API listener, where /status is 404, is caught" (
      !names (builtins.replaceStrings [ admin.url ] [ c.sam.fleet.listeners.gateway-api.url ] text)
    );
    true;

  fleetFacts =
    c:
    let
      f = c.sam.fleet;
      api = f.listeners.gateway-api;
      admin = f.listeners.gateway-admin;
      x = expect "fleet-endpoints";
    in
    assert x
      "sam.fleet.pageUrl is the ntfy host's homelab-alerts topic on its LAN address and fleet port (${f.pageUrl})"
      (f.pageUrl == "http://${f.hosts.${f.ntfy.host}.address}:${toString f.ntfy.port}/homelab-alerts");
    assert x "the llm-gateway API listener is acer's 8081, its URL derived from acer's address" (
      api.host == "acer-swift"
      && api.port == 8081
      && api.url == "http://${f.hosts.acer-swift.address}:8081"
    );
    assert x "the llm-gateway admin listener is acer's 9091, its URL derived from acer's address" (
      admin.host == "acer-swift"
      && admin.port == 9091
      && admin.url == "http://${f.hosts.acer-swift.address}:9091"
    );
    assert x
      "the admin listener admits black-pi's scrape and lenovo's pi-ticket, no other source (${toString admin.from})"
      (
        lib.sort lib.lessThan admin.from == [
          "black-pi"
          "lenovo-21CB001PMX"
        ]
      );
    true;

  hostFacts =
    host:
    let
      c = hosts.${host}.config;
      x = expect "fleet-endpoints-${host}";
      pages = lib.sort lib.lessThan (
        {
          acer-swift = [
            "alloy"
            "caddy"
          ];
          black-pi = [
            "alloy"
            "loki"
          ];
        }
        .${host} or [ "alloy" ]
        ++ lib.optionals (c.homelab.deployUnits.enable or false) (
          map (h: "deploy-${h}") (lib.attrNames c.homelab.deployUnits.hosts ++ [ "lenovo" ])
          ++ [
            "deploy-acer-swift-reboot"
            "deploy-black-pi-reboot"
          ]
        )
        ++ lib.optionals (c.homelab.nixpkgsWeeklyLane.enable or false) (
          [ "nixpkgs-weekly-lane" ]
          ++ lib.optional (c.homelab.nixpkgsWeeklyLane.inputs != [ ]) "input-bump-lane"
        )
        ++ lib.optionals (c.homelab.acme.enable or false) (
          map (cert: "acme-order-renew-${cert}") (lib.attrNames c.security.acme.certs)
        )
      );
      runtime = lib.elem host [
        "acer-swift"
        "asus-b460m"
        "lenovo"
        "msi-ms7758"
      ];
      piTicketHost = lib.elem host [
        "acer-swift"
        "lenovo"
      ];
      ntfyUrl = c.sam.workers.ntfyUrl or null;
      hasPiTicket = lib.any (p: (p.name or "") == "pi-ticket") (
        c.home-manager.users.lukas.home.packages or [ ]
      );
    in
    assert x
      "${host}'s paging units are ${toString pages}, each paging sam.fleet.pageUrl (${toString (lib.attrNames c.homelab.failurePages)})"
      (lib.attrNames c.homelab.failurePages == pages && !fails "not sam.fleet.pageUrl" c);
    assert x
      "sam.workers.ntfyUrl is set by the runtime-host role alone, as sam.fleet.pageUrl (${toString ntfyUrl})"
      (if runtime then ntfyUrl == c.sam.fleet.pageUrl else ntfyUrl == null);
    assert x "pi-ticket's wrapper is on acer and lenovo alone" (hasPiTicket == piTicketHost);
    assert x
      "${host} fails no sam.hardware.piSdImage assertion, imported on every host by the base role"
      (!fails "sam.hardware.piSdImage" c);
    assert x "the SD-image boot is black-pi's alone: elsewhere no extlinux and no root lock" (
      (host == "black-pi") == (
        c.boot.loader.generic-extlinux-compatible.enable
        && c.system.activationScripts ? lockEmptyRootPassword
      )
    );
    true;

  daemonBound =
    host: bound:
    let
      c = hosts.${host}.config;
      d = c.systemd.services.nix-daemon.serviceConfig;
      inherit (c.nix.settings) max-jobs cores;
      x = expect "build-bounds-${host}";
    in
    assert x
      "${host}, whose environments build in its daemon, bounds it at most ${bound} (${toString d.MemoryHigh}, ${toString d.MemoryMax})"
      (
        bytes d.MemoryHigh != null
        && bytes d.MemoryMax != null
        && bytes d.MemoryHigh < bytes d.MemoryMax
        && bytes d.MemoryMax <= bytes bound
      );
    assert x
      "${host} caps the daemon's CPU at the ${toString max-jobs} jobs x ${toString cores} cores a guest's -j and --cores cannot lift (${toString d.CPUQuota})"
      (d.CPUQuota == "${toString (max-jobs * cores * 100)}%");
    true;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pi-sd-image-black-pi =
          let
            pi = hosts.black-pi.config;
            x = expect "pi-sd-image-black-pi";
            lock = pi.system.activationScripts.lockEmptyRootPassword.text or "";
            bare = lib.any (l: builtins.match ".*(^|[ (|])(getent|cut|usermod) .*" l != null) (
              lib.splitString "\n" lock
            );
            sd =
              seed:
              (lib.evalModules {
                specialArgs = { inherit (hosts.black-pi) pkgs; };
                modules = [
                  ../modules/hardware/pi-sd-image.nix
                  {
                    options = {
                      assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
                      networking.hostName = lib.mkOption { type = lib.types.str; };
                    }
                    // lib.genAttrs [ "boot" "fileSystems" "hardware" "nix" "services" "system" ] (
                      _: lib.mkOption { type = lib.types.anything; }
                    );
                    config = {
                      networking.hostName = pi.networking.hostName;
                      sam.hardware.piSdImage.enable = pi.sam.hardware.piSdImage.enable;
                    };
                  }
                  seed
                ];
              }).config;
          in
          assert x "black-pi as committed fails no sam.hardware.piSdImage assertion" (
            !fails "sam.hardware.piSdImage" pi
          );
          assert x "root is locked while empty, every command a store path" (
            lib.hasInfix "/bin/usermod -p '!' root" lock && !bare
          );
          assert x "the SD-image module alone, as black-pi sets it, fails no assertion" (
            !fails "sam.hardware.piSdImage" (sd { })
          );
          assert x "seeded: a module raising the Pi's max-jobs fails the limits assertion" (
            fails "the SD card's limits" (sd {
              nix.settings.max-jobs = 4;
            })
          );
          assert x "seeded: the aarch64 host without the SD-image boot fails" (
            fails "the SD-image boot is the aarch64 hosts' and only theirs" (sd {
              sam.hardware.piSdImage.enable = lib.mkForce false;
            })
          );
          pkgs.writeText "pi-sd-image-black-pi" "";

        fleet-endpoints-black-pi =
          let
            x = expect "fleet-endpoints-black-pi";
            pi = hosts.black-pi.config;
            fleet =
              seed:
              (lib.evalModules {
                modules = [
                  ../modules/core/fleet.nix
                  { options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; }; }
                  seed
                ];
              }).config;
          in
          assert fleetFacts pi;
          assert hostFacts "black-pi";
          assert x "black-pi as committed pages only sam.fleet.pageUrl" (!fails "not sam.fleet.pageUrl" pi);
          assert x "black-pi's pages alone page only sam.fleet.pageUrl and evaluate" (
            !fails "not sam.fleet.pageUrl" (pagesOf pi { })
            && evaluates (pagesOf pi { }).systemd.services.alloy-failed.script
          );
          assert x "the fleet module alone evaluates sam.fleet.pageUrl" (
            evaluates (fleet { }).sam.fleet.pageUrl
          );
          assert x "seeded: a pager posting elsewhere fails" (
            fails "not sam.fleet.pageUrl" (
              pagesOf pi {
                homelab.failurePages.alloy.url = "${pi.sam.fleet.ntfy.url}/elsewhere";
              }
            )
          );
          assert x "seeded: an empty homelab.failurePages URL does not evaluate" (
            !evaluates
              (pagesOf pi { homelab.failurePages.alloy.url = ""; }).systemd.services.alloy-failed.script
          );
          assert x "seeded: a host setting sam.fleet.ntfy.port does not evaluate (read-only)" (
            !evaluates (fleet { sam.fleet.ntfy.port = 2587; }).sam.fleet.pageUrl
          );
          pkgs.writeText "fleet-endpoints-black-pi" "";

        fleet-endpoints-lenovo =
          assert piTicket "lenovo";
          assert hostFacts "lenovo";
          pkgs.writeText "fleet-endpoints-lenovo" "";

        fleet-endpoints-acer-swift =
          let
            acer = hosts.acer-swift.config;
            x = expect "fleet-endpoints-acer-swift";
            ntfyOn =
              hostName:
              (lib.evalModules {
                modules = [
                  ../modules/homelab/ntfy.nix
                  {
                    options = {
                      assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
                      networking.hostName = lib.mkOption { type = lib.types.str; };
                    }
                    // lib.genAttrs [ "sam" "services" "sops" "systemd" ] (
                      _: lib.mkOption { type = lib.types.anything; }
                    );
                    config = {
                      networking.hostName = hostName;
                      sam.fleet = { inherit (acer.sam.fleet) ntfy domain; };
                      homelab.ntfy.enable = true;
                    };
                  }
                ];
              }).config;
          in
          assert piTicket "acer-swift";
          assert hostFacts "acer-swift";
          assert x
            "the runtime-host role's sam.workers.ntfyUrl is sam.fleet.pageUrl (${toString acer.sam.workers.ntfyUrl})"
            (acer.sam.workers.ntfyUrl == acer.sam.fleet.pageUrl);
          assert x "ntfy on sam.fleet.ntfy.host fails no fleet-host assertion" (
            !fails "sam.fleet.ntfy.host is" (ntfyOn acer.sam.fleet.ntfy.host)
          );
          assert x "seeded: ntfy enabled on acer fails the fleet-host assertion" (
            fails "sam.fleet.ntfy.host is lenovo-21CB001PMX" (ntfyOn acer.networking.hostName)
          );
          pkgs.writeText "fleet-endpoints-acer-swift" "";

        acme-switch-acer-swift =
          let
            acer = hosts.acer-swift.config;
            certs = lib.attrNames acer.security.acme.certs;
            pinned =
              c:
              lib.all (
                cert: lib.hasInfix "X-RestartIfChanged=false" c.systemd.units."acme-${cert}.service".text
              ) certs;
            x = expect "acme-switch-acer-swift";
          in
          assert x "acer declares ACME certificates (${toString certs})" (certs != [ ]);
          assert x
            "no acme-<cert> unit restarts on a switch, so a renewal never runs inside deploy-rs's activation (17 Dec rollback)"
            (pinned acer);
          assert x "seeded: acme-sammasak.dev restarting on a switch is caught" (
            !pinned (
              lib.updateManyAttrsByPath [
                {
                  path = [
                    "systemd"
                    "units"
                    "acme-sammasak.dev.service"
                  ];
                  update =
                    _:
                    hosts.acer-swift._module.args.utils.systemdUtils.lib.serviceToUnit (
                      acer.systemd.services."acme-sammasak.dev" // { restartIfChanged = true; }
                    );
                }
              ] acer
            )
          );
          assert x
            "every acme-order-renew-<cert> pages each failed attempt (RestartMode=normal), its retries backing off from 15 min to daily: about 6 pages on a dying renewal's first day, then one a day"
            (
              lib.all (
                cert:
                let
                  s = acer.systemd.services."acme-order-renew-${cert}";
                in
                lib.elem "acme-order-renew-${cert}-failed.service" s.onFailure
                && s.serviceConfig.RestartMode or "normal" == "normal"
                && s.serviceConfig.RestartSteps == 5
                && s.serviceConfig.RestartMaxDelaySec == "1d"
              ) certs
            );
          pkgs.writeText "acme-switch-acer-swift" "";

        fleet-endpoints-msi-ms7758 =
          assert hostFacts "msi-ms7758";
          pkgs.writeText "fleet-endpoints-msi-ms7758" "";

        fleet-endpoints-asus-b460m =
          assert hostFacts "asus-b460m";
          pkgs.writeText "fleet-endpoints-asus-b460m" "";

        ram-budget-asus =
          let
            c = hosts.asus-b460m.config;
            user = c.systemd.slices.user.sliceConfig;
            pool = c.systemd.slices.environments.sliceConfig;
            msg = "hosts/asus-b460m: with homelab.paddock on";
            x = expect "ram-budget-asus";
            gpuPaths =
              c:
              lib.concatMap (
                n:
                let
                  ct = c.containers.${n};
                  sc = c.systemd.services."container@${n}".serviceConfig;
                in
                map (d: d.node) ct.allowedDevices
                ++ lib.concatLists (
                  lib.mapAttrsToList (k: b: [
                    k
                    (toString (b.hostPath or ""))
                    (toString (b.mountPoint or ""))
                  ]) ct.bindMounts
                )
                ++ ct.extraFlags
                ++ lib.concatMap (k: lib.toList (sc.${k} or [ ])) [
                  "DeviceAllow"
                  "BindPaths"
                  "BindReadOnlyPaths"
                ]
              ) (lib.attrNames c.services.devEnvironments.instances);
            gpuFree = c: !lib.any (p: builtins.match ".*(nvidia|/dri|opengl-driver).*" p != null) (gpuPaths c);
            units = lib.mapAttrs (
              n: _: c.systemd.services."container@${n}".serviceConfig
            ) c.services.devEnvironments.instances;
            reserves = lib.foldl' (s: u: s + bytes u.MemoryMin) 0 (lib.attrValues units);
            sized =
              units:
              lib.all (
                u:
                bytes (u.MemoryMax or null) != null
                && bytes u.MemoryMin <= bytes u.MemoryMax
                && bytes u.MemoryMax + reserves - bytes u.MemoryMin <= pool.MemoryMax
                && bytes u.MemorySwapMax * 4 <= bytes u.MemoryMax
                && !(u ? MemoryHigh)
              ) (lib.attrValues units);
            picked = builtins.fromJSON (builtins.readFile hosts.lenovo.config.homelab.factoryPick.slotsFile);
            routed =
              picked: units:
              lib.all (
                s:
                s.host != "asus-b460m"
                || units ? ${s.slot} && bytes units.${s.slot}.MemoryMax >= 6 * GiB
                || s.kinds == [ "light-review" ]
              ) picked;
            covered = picked: lib.any (s: s.host == "asus-b460m") picked && routed picked units;
          in
          assert x "asus's RAM assertion holds" (!fails msg c);
          assert x
            "every asus slot (${toString (lib.attrNames units)}) is killed at its own MemoryMax, which with every other instance's reserve fits in the pool, as acer's are (#2522)"
            (
              units ? dev1 && lib.all (u: u.Slice == "environments.slice") (lib.attrValues units) && sized units
            );
          assert x "seeded: a 3G dev1 cap beside dev2's 2G reserve overfills the 4G pool" (
            !sized (
              units
              // {
                dev1 = units.dev1 // {
                  MemoryMax = 3 * GiB;
                };
              }
            )
          );
          assert x
            "an asus slot the picker serves (${
              builtins.toJSON (lib.filter (s: s.host == "asus-b460m") picked)
            }) capped under the 6G one host evaluation needs (#2522) takes light-review alone, a review whose proof evaluates no host (#2624)"
            (covered picked);
          assert x "seeded: a slots file with no asus slot is caught" (
            !covered (lib.filter (s: s.host != "asus-b460m") picked)
          );
          assert x "seeded: a review kind on asus's 2G dev1 is caught" (
            !routed (map (s: s // { kinds = [ "review" ]; }) picked) units
          );
          assert x "user.slice is throttled before its 2G cap" (
            user.MemoryHigh < user.MemoryMax && user.MemoryMax == 2 * GiB
          );
          assert x "user.slice's swap is at most a quarter of its cap" (
            user.MemorySwapMax * 4 <= user.MemoryMax
          );
          assert x "Paddock is the kernel OOM killer's last victim" (
            c.systemd.services.paddock.serviceConfig.OOMScoreAdjust <= -900
          );
          assert x "seeded: a 3G user.slice exceeds the RAM assertion" (
            fails msg (
              import ../hosts/asus-b460m/configuration.nix {
                inherit lib;
                inherit (hosts.asus-b460m._module.args) pkgs utils;
                config = lib.recursiveUpdate c { systemd.slices.user.sliceConfig.MemoryMax = 3 * GiB; };
              }
            )
          );
          assert x "the dev guests' pool is capped at 4G, with at most a quarter of it as swap" (
            pool.MemoryMax == 4 * GiB
            && pool.MemoryMax == c.services.devEnvironments.pool.memory
            && pool.MemorySwapMax * 4 <= pool.MemoryMax
            && lib.all (n: c.systemd.services."container@${n}".serviceConfig.Slice == "environments.slice") (
              lib.attrNames c.services.devEnvironments.instances
            )
          );
          assert x "no dev guest is allowed or bound an nvidia, dri or driver-library path" (gpuFree c);
          assert x "seeded: an nvidia node allowed to dev1 is caught" (
            !gpuFree (
              lib.recursiveUpdate c {
                containers.dev1.allowedDevices = c.containers.dev1.allowedDevices ++ [
                  {
                    node = "/dev/nvidia0";
                    modifier = "rw";
                  }
                ];
              }
            )
          );
          assert x "seeded: /dev/dri bound into dev1 is caught" (
            !gpuFree (
              lib.recursiveUpdate c {
                containers.dev1.bindMounts."/dev/dri" = {
                  hostPath = "/dev/dri";
                  mountPoint = "/dev/dri";
                  isReadOnly = false;
                };
              }
            )
          );
          assert x "the gaming boot leaves user.slice uncapped" (
            !(c.specialisation.gaming.configuration.systemd.slices.user.sliceConfig ? MemoryMax)
          );
          pkgs.writeText "ram-budget-asus" "";

        build-bounds-lenovo =
          let
            c = hosts.lenovo.config;
            d = c.systemd.services.nix-daemon.serviceConfig;
            work = c.systemd.slices.system-nixwork.sliceConfig;
            user = c.systemd.slices.user.sliceConfig;
            mem = c.sam.memory;
            ram = 15.3 * GiB;
            cap = bytes d.MemoryMax;
            ucap = bytes user.MemoryMax;
            deploys = lib.filterAttrs (
              n: _: lib.hasPrefix "deploy-" n && hosts ? ${lib.removePrefix "deploy-" n}
            ) c.systemd.services;
            budgetWith =
              floor:
              failing
                (lib.evalModules {
                  modules = [
                    ../modules/core/memory-budget.nix
                    {
                      options = {
                        assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
                        networking.hostName = lib.mkOption { type = lib.types.str; };
                        systemd = lib.mkOption { type = lib.types.anything; };
                      };
                      config = {
                        networking.hostName = c.networking.hostName;
                        sam.memory = {
                          inherit (mem)
                            ram
                            caps
                            expendable
                            transient
                            ;
                          floors = mem.floors // floor;
                        };
                        systemd = {
                          services = lib.mapAttrs (_: s: {
                            serviceConfig = lib.filterAttrs (
                              n: _:
                              lib.elem n [
                                "MemoryMax"
                                "Slice"
                                "Type"
                                "OOMScoreAdjust"
                              ]
                            ) s.serviceConfig;
                          }) c.systemd.services;
                          slices = lib.mapAttrs (_: s: {
                            sliceConfig = lib.filterAttrs (n: _: n == "MemoryMax") s.sliceConfig;
                          }) c.systemd.slices;
                          oomd.enable = c.systemd.oomd.enable;
                        };
                      };
                    }
                  ];
                }).config;
            overRam = budgetWith { "adguardhome.service" = "1G"; };
            x = expect "build-bounds-lenovo";
          in
          assert x "lenovo builds at most 2 derivations at once, 2 cores each" (
            c.nix.settings.max-jobs == 2 && c.nix.settings.cores == 2
          );
          assert x
            "lenovo's nix-daemon is throttled before it is capped (${toString d.MemoryHigh} < ${toString d.MemoryMax})"
            (bytes d.MemoryHigh < cap);
          assert x
            "the measured cores-2 build peak (6118 MiB, acer 2026-11-04, cargo-semver-checks) fits under MemoryMax"
            (6118 * 1048576 < cap);
          assert x
            "lenovo's nix-daemon swap is at most a quarter of its MemoryMax: zram is charged to no cgroup"
            (bytes d.MemorySwapMax * 4 <= cap);
          assert x
            "MemoryMax leaves at least half of lenovo's 15.3 GiB to its services, the agents and the desktop"
            (cap <= ram / 2);
          assert x "lenovo's nix-daemon runs in system-nixwork.slice, capped as the daemon" (
            d.Slice == "system-nixwork.slice"
            && work.MemoryMax == d.MemoryMax
            && work.MemorySwapMax == d.MemorySwapMax
          );
          assert x "the deploy units are in that slice, each under a cap below the slice's" (
            deploys != { }
            && lib.all (
              u:
              u.serviceConfig.Slice == "system-nixwork.slice"
              && bytes u.serviceConfig.MemoryMax < bytes work.MemoryMax
            ) (lib.attrValues deploys)
          );
          assert x
            "the budget counts the slice's cap and not the daemon's inside it, so the 6400M is counted once"
            (
              lib.any (lib.hasInfix "system-nixwork.slice 6400M") overRam
              && !lib.any (lib.hasInfix "nix-daemon.service") overRam
            );
          assert x
            "the user ceiling plus the measured control plane (6.7 GiB at its peaks, with k3s; now an upper bound) fits in 15.3 GiB"
            (ucap + (3.1 + 1.7 + 0.9 + 0.6 + 0.44) * GiB <= ram);
          assert x
            "the idle sessions (4.6 GiB not reclaimable) plus the largest measured unit (3.0 GiB) fit under the user ceiling"
            ((4.6 + 3.0) * GiB < ucap);
          assert x "the user slice's swap is at most a quarter of its ceiling" (
            bytes user.MemorySwapMax * 4 <= ucap
          );
          assert x
            "the user slice has no MemoryHigh: a runaway reaches the limit and is killed instead of stalling every session"
            (!(user ? MemoryHigh));
          assert x "lenovo declares its RAM and floors for its DNS and sshd" (
            mem.ram == "15667M" && mem.floors ? "adguardhome.service" && mem.floors ? "sshd.service"
          );
          assert x "the floors reach the units as MemoryMin" (
            c.systemd.services.adguardhome.serviceConfig.MemoryMin == mem.floors."adguardhome.service"
            && c.systemd.services.sshd.serviceConfig.MemoryMin == mem.floors."sshd.service"
          );
          assert x
            "system.slice's MemoryMin is the floors' sum: a child's floor holds only under its parent's"
            (
              bytes c.systemd.slices.system.sliceConfig.MemoryMin
              == lib.foldl' (s: v: s + bytes v) 0 (lib.attrValues mem.floors)
            );
          assert x
            "lenovo's dev1 and dev2 run at MemoryMax 3G and CPUQuota 400% with no swap, in a slice at CPU and IO weight 20, resolving through 1.1.1.1"
            (
              lib.all
                (
                  n:
                  let
                    sc = c.systemd.services."container@${n}".serviceConfig;
                  in
                  bytes sc.MemoryMax == 3221225472
                  && sc.CPUQuota == "400%"
                  && sc.MemorySwapMax == 0
                  && c.containers.${n}.config.networking.nameservers == [ "1.1.1.1" ]
                )
                [
                  "dev1"
                  "dev2"
                ]
              && c.systemd.slices.environments.sliceConfig.CPUWeight == 20
              && c.systemd.slices.environments.sliceConfig.IOWeight == 20
            );
          assert x "lenovo fails no assertion (${toString (failing c)})" (failing c == [ ]);
          assert x
            "the memory budget alone, as lenovo sets it, fails no assertion (${toString (budgetWith { })})"
            (budgetWith { } == [ ]);
          assert x "seeded: a floor raised past what the caps leave of the RAM fails evaluation" (
            lib.any (lib.hasInfix "exceed the RAM") overRam
          );
          pkgs.writeText "build-bounds-lenovo" "";

        build-bounds-acer-swift =
          let
            c = hosts.acer-swift.config;
            d = c.systemd.services.nix-daemon.serviceConfig;
            x = expect "build-bounds-acer-swift";
            pool = bytes c.systemd.slices.environments.sliceConfig.MemoryMax;
            units = lib.mapAttrs (
              n: _: c.systemd.services."container@${n}".serviceConfig
            ) c.services.devEnvironments.instances;
            slots = lib.filterAttrs (_: u: u.Slice == "environments.slice") units;
            reserves = lib.foldl' (s: u: s + bytes u.MemoryMin) 0 (lib.attrValues units);
            stub = lib.mkOption { type = lib.types.anything; };
            capped =
              dev1:
              (lib.evalModules {
                modules = [
                  ../modules/workers/core.nix
                  {
                    disabledModules = [
                      ../modules/workers/core/firewall.nix
                      ../modules/workers/core/snapshot.nix
                      ../modules/workers/core/metrics.nix
                      ../modules/workers/core/cadvisor.nix
                    ];
                    options = {
                      assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
                      containers = stub;
                      networking = lib.genAttrs [ "hostName" "hosts" "interfaces" ] (_: stub);
                      users = lib.genAttrs [ "users" "groups" ] (_: stub);
                      nix.settings.allowed-users = lib.mkOption { type = lib.types.listOf lib.types.str; };
                    };
                    config = {
                      _module = {
                        check = false;
                        args = { inherit (hosts.acer-swift._module.args) pkgs; };
                      };
                      networking = { inherit (c.networking) hostName hosts interfaces; };
                      users = { inherit (c.users) users groups; };
                      nix.settings = { inherit (c.nix.settings) allowed-users; };
                      services.devEnvironments = {
                        inherit (c.services.devEnvironments) user uid prefix;
                        pool.memory = c.services.devEnvironments.pool.memory;
                        instances = lib.mapAttrs (n: i: {
                          memory = i.memory // lib.optionalAttrs (n == "dev1") dev1;
                        }) c.services.devEnvironments.instances;
                      };
                    };
                  }
                ];
              }).config;
            over = capped { max = "8G"; };
          in
          assert daemonBound "acer-swift" "10G";
          assert x
            "acer-swift's daemon high mark is at least the 9G an Open WebUI frontend build peaked at (#2415) and below its max, in a slice capped as the daemon (${toString d.MemoryHigh}, ${toString d.MemoryMax}, ${toString c.systemd.slices.system-nixwork.sliceConfig.MemoryMax})"
            (
              bytes d.MemoryHigh >= 9 * GiB
              && bytes d.MemoryHigh < bytes d.MemoryMax
              && c.systemd.slices.system-nixwork.sliceConfig.MemoryMax == d.MemoryMax
            );
          assert x
            "every slot directly in environments.slice (${toString (lib.attrNames slots)}) is killed at its own MemoryMax, which with every other instance's reserve fits in the pool, so one slot's evaluation cannot bring the slice to its ceiling while its neighbours hold their reserves"
            (
              slots ? dev1
              && slots ? pi1
              && lib.all (
                u:
                bytes (u.MemoryMax or null) != null
                && bytes u.MemoryMin <= bytes u.MemoryMax
                && bytes u.MemoryMax + reserves - bytes u.MemoryMin <= pool
                && bytes u.MemorySwapMax * 4 <= bytes u.MemoryMax
                && !(u ? MemoryHigh)
              ) (lib.attrValues slots)
            );
          assert x "acer-swift fails no assertion (${toString (failing c)})" (failing c == [ ]);
          assert x "the workers core alone, as acer sets it, fails no assertion (${
            toString (failing (capped { }))
          })" (failing (capped { }) == [ ]);
          assert x "seeded: a slot capped above what its neighbours' reserves leave of the pool fails" (
            fails "at its cap it would take a neighbour's reserve" over
          );
          pkgs.writeText "build-bounds-acer-swift" "";

        build-bounds-msi-ms7758 =
          let
            c = hosts.msi-ms7758.config;
            x = expect "build-bounds-msi-ms7758";
            caps = "the memory caps that can all be full at once";
            threads = "take more than 6 of its 8 threads";
            bounds =
              daemon: heavy: pool:
              failing
                (lib.evalModules {
                  modules = [
                    ../hosts/msi-ms7758/build-bounds.nix
                    {
                      options = {
                        assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
                        systemd = lib.mkOption { type = lib.types.anything; };
                      };
                      config.systemd = {
                        services.nix-daemon.serviceConfig = c.systemd.services.nix-daemon.serviceConfig // daemon;
                        slices = {
                          heavy.sliceConfig = c.systemd.slices.heavy.sliceConfig // heavy;
                          environments.sliceConfig = c.systemd.slices.environments.sliceConfig // pool;
                        };
                      };
                    }
                  ];
                }).config;
          in
          assert daemonBound "msi-ms7758" "5G";
          assert x "msi-ms7758 imports build-bounds.nix" (
            lib.any (
              f: lib.hasSuffix "hosts/msi-ms7758/build-bounds.nix" (toString f)
            ) hosts.msi-ms7758.options.assertions.files
          );
          assert x "msi-ms7758 fails no assertion (${toString (failing c)})" (failing c == [ ]);
          assert x "the bounds alone, as msi sets them, fail no assertion" (bounds { } { } { } == [ ]);
          assert x "seeded: heavy.slice at the morning gate's 9G fails" (
            lib.any (lib.hasInfix caps) (bounds { } { MemoryMax = "9G"; } { })
          );
          assert x "seeded: nix-daemon outside heavy.slice fails" (
            lib.any (lib.hasInfix caps) (bounds { Slice = "system.slice"; } { } { })
          );
          assert x "seeded: the pool back at 6G with its 1.5G swap fails" (
            lib.any (lib.hasInfix caps) (
              bounds { } { } {
                MemoryMax = "6G";
                MemorySwapMax = "1536M";
              }
            )
          );
          assert x "seeded: 2 jobs x 4 cores (all 8 threads to nix-daemon) fails" (
            lib.any (lib.hasInfix threads) (bounds { CPUQuota = "800%"; } { } { })
          );
          pkgs.writeText "build-bounds-msi-ms7758" "";

        login-shell =
          let
            x = expect "login-shell";
            bashLogin =
              c:
              lib.getName c.users.users.${c.sam.profile.username}.shell == "bash-interactive"
              && lib.hasInfix "shopt -q login_shell" c.environment.etc.bashrc.text
              && lib.hasInfix "/bin/fish --login" c.environment.etc.bashrc.text;
            fishOnPath = c: lib.any (p: lib.getName p == "fish") c.environment.systemPackages;
            acer = hosts.acer-swift.config;
          in
          assert lib.all (
            h:
            x "${h}: the profile user logs in to bash, whose interactive init execs fish" (
              bashLogin hosts.${h}.config
            )
          ) (lib.attrNames hosts);
          assert lib.all (
            h:
            x "${h}: fish stays in /run/current-system/sw/bin, so a stale SHELL or an sshd master still starts"
              (fishOnPath hosts.${h}.config)
          ) (lib.attrNames hosts);
          assert x "seeded: fish dropped from the system path is caught" (
            !fishOnPath (
              lib.updateManyAttrsByPath [
                {
                  path = [
                    "environment"
                    "systemPackages"
                  ];
                  update = lib.filter (p: lib.getName p != "fish");
                }
              ] acer
            )
          );
          assert x "seeded: a fish login shell is caught" (
            !bashLogin (
              lib.updateManyAttrsByPath [
                {
                  path = [
                    "users"
                    "users"
                    acer.sam.profile.username
                    "shell"
                  ];
                  update = _: pkgs.fish;
                }
              ] acer
            )
          );
          pkgs.writeText "login-shell" "";

        system-checks-local =
          let
            exempt = [
              "adguardhome-config-check"
              "adguardhome-fleet-names"
              "alloy-config-checked"
              "authentik-backup-script-check"
              "authentik-blueprints-check"
              "authentik-offhost-script-check"
              "caddy-edge-check"
              "check-sshd-config"
              "firewall-scripts-syntax-check"
              "host-negatives-check"
              "journal-collector-check"
              "native-otel-relay-nginx-check"
              "postgresql-configfile-check"
              "postgresql-user-clauses-check"
              "ssh-pins-check"
              "store-cache-check"
              "store-cache-scrape-check"
              "switch-safety-check"
              "tailscale-check"
            ];
            remote = lib.unique (
              lib.concatMap (
                h: map (d: d.name) (lib.filter (d: !(d.preferLocalBuild or false)) h.config.system.checks)
              ) (lib.attrValues hosts)
            );
            x = expect "system-checks-local";
          in
          assert x "every system.checks derivation is local (${toString (lib.subtractLists exempt remote)})" (
            lib.subtractLists exempt remote == [ ]
          );
          assert x "every exempt check is still remote (${toString (lib.subtractLists remote exempt)})" (
            lib.subtractLists remote exempt == [ ]
          );
          pkgs.writeText "system-checks-local" "";
      };
    };
}
