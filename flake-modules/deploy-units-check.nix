{
  config,
  inputs,
  lib,
  ...
}:
let
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  caught = marker: lib.any (lib.hasInfix marker);
  expect = name: ok: lib.assertMsg ok "deploy-units: ${name}";
  bare =
    extra:
    (inputs.nixpkgs.lib.nixosSystem {
      modules = [
        inputs.sops-nix.nixosModules.sops
        ../modules/core/fleet.nix
        ../modules/homelab/failure-pages.nix
        ../modules/homelab/deploy-units.nix
        (
          { lib, ... }:
          {
            options.sam.profile.username = lib.mkOption {
              type = lib.types.str;
              default = "lukas";
            };
            config = {
              networking.hostName = "lenovo-21CB001PMX";
              sops.age.keyFile = "/var/lib/sops-nix/key.txt";
              users.users.lukas.isNormalUser = true;
              nixpkgs.hostPlatform = "x86_64-linux";
              system.stateVersion = "25.11";
              boot.loader.grub.enable = false;
              fileSystems."/" = {
                device = "none";
                fsType = "tmpfs";
              };
              homelab.deployUnits = {
                enable = true;
                hosts = {
                  acer-swift.calendar = "*-*-* 08..19:50";
                  msi-ms7758.calendar = "Mon-Fri 09..16:10";
                  asus-b460m.calendar = "Mon-Fri 09..16:50";
                  black-pi = {
                    calendar = "Mon-Fri 09..16:30";
                    needs = [ "msi-ms7758" ];
                  };
                };
              };
            };
          }
        )
      ]
      ++ extra;
    }).config;
  c = bare [ ];
  acer = c.systemd.services.deploy-acer-swift;
  late = bare [ { homelab.deployUnits.hosts.msi-ms7758.calendar = lib.mkForce "Mon-Fri 20:30"; } ];
  lateHourly = bare [
    { homelab.deployUnits.hosts.msi-ms7758.calendar = lib.mkForce "Mon-Fri 09..19:10"; }
  ];
  lateStep = bare [
    { homelab.deployUnits.hosts.msi-ms7758.calendar = lib.mkForce "Mon-Fri 09..19:00/15"; }
  ];
  weekendEarly = bare [
    {
      homelab.deployUnits.hosts.msi-ms7758.calendar = lib.mkForce [
        "Mon-Fri 09..16:10"
        "Sat,Sun 09..16:10"
      ];
    }
  ];
  asusWeekend = bare [
    {
      homelab.deployUnits.hosts.asus-b460m.calendar = lib.mkForce [
        "Mon-Fri 09..16:50"
        "Sat,Sun 12..16:10"
      ];
    }
  ];
  piEarly = bare [ { homelab.deployUnits.hosts.black-pi.calendar = lib.mkForce "Mon-Fri 07:00"; } ];
  lenovo = config.flake.nixosConfigurations.lenovo;
  duty = since: [
    {
      sam.fleet.hosts.msi-ms7758.alwaysOnUntilOwnerSays = lib.mkForce since;
    }
  ];
  offDuty = duty null;
  dutyAt =
    since: calendar: extra:
    (lenovo.extendModules {
      modules = [
        {
          homelab.deployUnits.hosts.black-pi = {
            calendar = lib.mkForce calendar;
            needsOnlyToBuild = lib.mkForce false;
          };
        }
      ]
      ++ duty since
      ++ extra;
    }).config;
  onDutyAt = dutyAt "2026-12-21";
  piAt = dutyAt null;
  opensAt = calendar: [
    { systemd.timers.nix-builder-window.timerConfig.OnCalendar = lib.mkForce calendar; }
  ];
  reordered = opensAt (
    lib.reverseList
      (lenovo.extendModules { modules = offDuty; })
      .config.systemd.timers.nix-builder-window.timerConfig.OnCalendar
  );
  noTime = "nix-builder-window's OnCalendar";
  listed = bare [ { homelab.deployUnits.hosts.lenovo.calendar = "*-*-* 08:00"; } ];
  refusing = bare [ { homelab.deployUnits.refuseHeavyBuilds = true; } ];
  healthy =
    conds:
    let
      host = lib.last (lib.splitString " " (lib.head conds));
      at = lib.lists.findFirstIndex (lib.hasSuffix "/bin/deploy-due --healthy ${host}") null conds;
      due = lib.lists.findFirstIndex (lib.hasInfix "/bin/deploy-due --repo ") null conds;
    in
    lib.hasInfix "/bin/deploy-due --reachable " (lib.head conds)
    && at != null
    && due != null
    && at > due;
  hosts = lib.attrNames c.homelab.deployUnits.hosts;
  liveFirst =
    h: steps:
    let
      at = lib.lists.findFirstIndex (lib.hasInfix "/bin/deploy-due --live ${h} ") null steps;
      recorded = lib.lists.findFirstIndex (lib.hasSuffix "--record ${h}") null steps;
      step = lib.elemAt steps at;
    in
    at != null
    && recorded != null
    && at < recorded
    &&
      builtins.match "-/nix/store/[^ ]+/bin/timeout 15m /nix/store/[^ ]+/bin/deploy-due --live .*" step
      != null
    && lib.hasInfix " --github sammasak/nixos-config -- " step
    && lib.hasSuffix "/bin/nix" step
    && !lib.hasInfix "flock" step;
  post = h: c.systemd.services."deploy-${h}".serviceConfig.ExecStartPost;
  conds = h: c.systemd.services."deploy-${h}".serviceConfig.ExecCondition;
  piConds = lenovo.config.systemd.services.deploy-black-pi.serviceConfig.ExecCondition;
  piNeeds = lib.lists.findFirstIndex (lib.hasInfix "/bin/deploy-due --needs black-pi ") null piConds;
  piGated = dutyAt null "*-*-* 09..19:02/15" [ ];
  msiMoved = piAt "Tue,Thu 11..14:02/15" [
    {
      sam.fleet.hosts.msi-ms7758.power = {
        wake = lib.mkOverride 10 "Tue,Thu 10:30";
        off = lib.mkOverride 10 "Tue,Thu 18:00";
      };
    }
  ];
  alone =
    h: u:
    u.unitConfig.ConditionDirectoryNotEmpty or null == "!/run/deploy-active"
    && u.serviceConfig.RuntimeDirectory or null == "deploy-active/${h}";
  unit = h: c.systemd.services."deploy-${h}";
  after = h: lenovo.config.systemd.services."deploy-${h}".after;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        deploy-units =
          assert expect "the four hosts fail no assertion (${toString (failing c)})" (failing c == [ ]);
          assert expect
            "lenovo, the deployer, has a timer-less deploy-lenovo (just deploy lenovo): due, healthy, run on localhost in the lane and the 6G cap, then the deploy record; no switch restarts a deploy unit mid-run"
            (
              let
                u = c.systemd.services.deploy-lenovo;
              in
              !(c.systemd.timers ? deploy-lenovo)
              && healthy (conds "lenovo")
              && lib.hasInfix "/bin/deploy-due --run lenovo " u.serviceConfig.ExecStart
              && lib.hasInfix " --target localhost --build-on local -- " u.serviceConfig.ExecStart
              && lib.hasInfix "/bin/flock -w 3600 /run/deploy/lane.lock " u.serviceConfig.ExecStart
              && lib.hasSuffix "--record lenovo" (lib.last u.serviceConfig.ExecStartPost)
              && u.serviceConfig.MemoryMax == "6G"
              && u.serviceConfig.Slice == "system-nixwork.slice"
              && c.homelab.failurePages ? deploy-lenovo
              && lib.all (h: !c.systemd.services."deploy-${h}".restartIfChanged) (hosts ++ [ "lenovo" ])
            );
          assert expect
            "acer's conditions: reachable (ssh failure is a skip), due, then healthy; no canary on the canary"
            (
              lib.length acer.serviceConfig.ExecCondition == 3
              && lib.hasSuffix "/bin/deploy-due --reachable acer-swift" (
                lib.elemAt acer.serviceConfig.ExecCondition 0
              )
              && lib.hasSuffix "/bin/deploy-due --repo git@github.com:sammasak/nixos-config.git acer-swift" (
                lib.elemAt acer.serviceConfig.ExecCondition 1
              )
            );
          assert expect
            "every due deploy is skipped while its target is not running or has a unit s-t-c counts as failed (deploy-due --healthy, after the due check so a skip is recorded only when a deploy was due): s-t-c exits 4 on it and deploy-rs rolls back (17 Dec 13:09)"
            (lib.all (h: healthy (conds h)) hosts);
          assert expect "seeded: a deploy without the health condition is caught" (
            !healthy (lib.filter (x: !lib.hasInfix "--healthy" x) (conds "acer-swift"))
          );
          assert expect "seeded: the health condition before the due check is caught" (
            !healthy (lib.reverseList (conds "acer-swift"))
          );
          assert expect "seeded: the health condition on another host than the target is caught" (
            !healthy (
              map (builtins.replaceStrings [ "--healthy acer-swift" ] [ "--healthy msi-ms7758" ]) (
                conds "acer-swift"
              )
            )
          );
          assert expect "no builder-window gate where nix-builder-window does not exist" (
            lib.all (h: !(lib.any (lib.hasInfix "nix-builder-window") (conds h))) (hosts ++ [ "lenovo" ])
          );
          assert expect "black-pi needs its builder msi reachable, msi only itself" (
            let
              reach = h: lib.filter (lib.hasInfix "/bin/deploy-due --reachable ") (conds h);
              msiIndex = lib.lists.findFirstIndex (lib.hasSuffix "/bin/deploy-due --reachable msi-ms7758") null (
                conds "black-pi"
              );
            in
            msiIndex == 1 && lib.length (reach "black-pi") == 2 && lib.length (reach "msi-ms7758") == 1
          );
          assert expect
            "acer first: every other host, lenovo too, deploys acer's last good sha (--follow acer-swift), acer main's head (#2320)"
            (
              lib.all (
                h:
                lib.any (lib.hasSuffix "/bin/deploy-due --repo git@github.com:sammasak/nixos-config.git --follow acer-swift --github sammasak/nixos-config ${h}") (
                  conds h
                )
              ) (lib.remove "acer-swift" hosts ++ [ "lenovo" ])
              && !lib.any (lib.hasInfix "--follow") (conds "acer-swift")
            );
          assert expect "msi, asus and black-pi wait for the canary" (
            lib.all
              (
                h:
                lib.hasSuffix "/bin/deploy-due --canary deploy-acer-swift.service" (
                  lib.last c.systemd.services."deploy-${h}".serviceConfig.ExecCondition
                )
              )
              [
                "msi-ms7758"
                "asus-b460m"
                "black-pi"
              ]
          );
          assert expect
            "acer's deploy resolves main's head itself and deploys that rev (deploy-due --run), never ?ref=main, in the lane (#1633)"
            (
              lib.hasInfix "/bin/deploy-due --run acer-swift --flake git+ssh://git@github.com/sammasak/nixos-config --target acer-swift --build-on target -- " acer.serviceConfig.ExecStart
              && lib.hasInfix "/bin/flock -w 3600 /run/deploy/lane.lock " acer.serviceConfig.ExecStart
              && lib.hasSuffix "/bin/nix" acer.serviceConfig.ExecStart
              && !lib.hasInfix "?ref=" acer.serviceConfig.ExecStart
            );
          assert expect
            "every deploy pages reboot pending on success only when deploy-due staged it as the next boot, never rebooting"
            (
              lib.all (
                h:
                let
                  pending = c.systemd.services."deploy-${h}-reboot-pending";
                  unit = c.systemd.services."deploy-${h}";
                in
                unit.onSuccess == [ "deploy-${h}-reboot-pending.service" ]
                && pending.unitConfig.ConditionPathExists == "/var/lib/deploy/${h}.boot"
                && lib.hasInfix "reboot pending ${h}" pending.script
                && lib.hasInfix c.sam.fleet.pageUrl pending.script
                && !lib.any (lib.hasInfix "reboot") (lib.toList unit.serviceConfig.ExecStartPost)
              ) (lib.attrNames c.homelab.deployUnits.hosts)
            );
          assert expect
            "acer and black-pi, always on, reboot into a staged deploy by day once reachable, still pending and idle with their deploy not running, paging first and on failure, through sudo -n; msi and asus boot it at their wake; none reboots otherwise"
            (
              let
                reboots = lib.filter (lib.hasSuffix "-reboot") (lib.attrNames c.systemd.services);
                ok =
                  h:
                  let
                    unit = c.systemd.services."deploy-${h}-reboot";
                  in
                  unit.unitConfig.ConditionPathExists == "/var/lib/deploy/${h}.boot"
                  &&
                    map (lib.removePrefix "${lib.head (lib.splitString " --" (lib.head unit.serviceConfig.ExecCondition))} ") unit.serviceConfig.ExecCondition
                    == [
                      "--reachable ${h}"
                      "--pending ${h} --target ${h}"
                      "--idle ${h} --unit deploy-${h}.service"
                    ]
                  && unit.after == [ "deploy-${h}.service" ]
                  && lib.hasInfix "rebooting ${h} into its staged deploy" unit.script
                  && lib.hasInfix c.sam.fleet.pageUrl unit.script
                  && lib.hasInfix "deploy@${h} sudo -n systemd-run --on-active=5 systemctl reboot" unit.script
                  &&
                    lib.length (
                      lib.splitString "rebooting ${h}" (lib.head (lib.splitString "systemctl reboot" unit.script))
                    ) == 2
                  && c.homelab.failurePages ? "deploy-${h}-reboot"
                  && unit.serviceConfig.User == "lukas"
                  &&
                    c.systemd.timers."deploy-${h}-reboot".timerConfig == {
                      OnCalendar = "*-*-* 08..20:20";
                      Persistent = false;
                    }
                  &&
                    lib.hasInfix "deploy-${h}-reboot reboots it"
                      c.systemd.services."deploy-${h}-reboot-pending".script;
              in
              reboots == [
                "deploy-acer-swift-reboot"
                "deploy-black-pi-reboot"
              ]
              && ok "acer-swift"
              && ok "black-pi"
              &&
                lib.all
                  (
                    h:
                    lib.hasInfix "it boots it at its next wake" c.systemd.services."deploy-${h}-reboot-pending".script
                  )
                  [
                    "msi-ms7758"
                    "asus-b460m"
                  ]
            );
          assert expect
            "deploy-units-lenovo: no reboot unit or timer for lenovo, the deployer; its reboot-pending page says to reboot it by hand"
            (
              !(c.systemd.services ? deploy-lenovo-reboot)
              && !(c.systemd.timers ? deploy-lenovo-reboot)
              && !(c.homelab.failurePages ? deploy-lenovo-reboot)
              && lib.hasInfix "never reboots itself" c.systemd.services.deploy-lenovo-reboot-pending.script
            );
          assert expect "heavy builds are counted and recorded, refused only with refuseHeavyBuilds" (
            !lib.hasInfix "--refuse-heavy" acer.serviceConfig.ExecStart
            && lib.hasInfix " --target acer-swift --build-on target --refuse-heavy -- " refusing.systemd.services.deploy-acer-swift.serviceConfig.ExecStart
            && lib.hasInfix " --build-on local " c.systemd.services.deploy-black-pi.serviceConfig.ExecStart
          );
          assert expect "acer's deploy checks the host, then records" (
            lib.hasSuffix "deploy@acer-swift systemctl is-system-running --wait" (
              lib.head acer.serviceConfig.ExecStartPost
            )
            && lib.hasSuffix "--record acer-swift" (lib.last acer.serviceConfig.ExecStartPost)
          );
          assert expect
            "every deploy runs the live checks of the PRs it first deployed after the host settles and before the record moves rev to sha, ignoring their exit, with gh and nix outside the lane (#1972)"
            (
              lib.all (
                h:
                liveFirst h (post h)
                && lib.any (p: lib.getName p == "gh") c.systemd.services."deploy-${h}".path
                && c.systemd.services."deploy-${h}".environment.GH_PROMPT_DISABLED == "1"
              ) (hosts ++ [ "lenovo" ])
            );
          assert expect "seeded: the live step after the record is caught" (
            !liveFirst "acer-swift" (lib.reverseList (post "acer-swift"))
          );
          assert expect "seeded: a deploy without the live step is caught" (
            !liveFirst "acer-swift" (lib.filter (x: !lib.hasInfix "--live" x) (post "acer-swift"))
          );
          assert expect "seeded: a live step whose exit fails the deploy is caught" (
            !liveFirst "acer-swift" (map (lib.removePrefix "-") (post "acer-swift"))
          );
          assert expect "seeded: a live step with no time bound is caught" (
            !liveFirst "acer-swift" (
              map (builtins.replaceStrings [ "/bin/timeout 15m " ] [ "/bin/env " ]) (post "acer-swift")
            )
          );
          assert expect
            "acer's unit: /var/lib/deploy as its state directory, in the nixwork slice, 6G, 2 h, as the owner, paging on failure"
            (
              acer.serviceConfig.Slice == "system-nixwork.slice"
              && acer.serviceConfig.StateDirectory == "deploy"
              && acer.serviceConfig.MemoryMax == "6G"
              && acer.serviceConfig.TimeoutStartSec == "2h"
              && acer.serviceConfig.User == "lukas"
              && acer.onFailure == [ "deploy-acer-swift-failed.service" ]
            );
          assert expect
            "lenovo's acer, black-pi and its own deploy every 15 min around the clock, night included (#2672); msi and asus every 15 min on their power window's wake days, from its wake to a last run whose 2 h bound ends by power-off (#1926, #2672), msi's Saturday and Sunday 11:00 wake included (#2676)"
            (
              lenovo.config.systemd.timers.deploy-acer-swift.timerConfig == {
                OnCalendar = "*-*-* *:00/15";
                Persistent = false;
              }
              &&
                lenovo.config.systemd.timers.deploy-lenovo.timerConfig == {
                  OnCalendar = "*-*-* *:07/15";
                  Persistent = false;
                }
              && !(c.systemd.timers ? deploy-lenovo)
              && lenovo.config.systemd.timers.deploy-black-pi.timerConfig.OnCalendar == "*-*-* *:02/15"
              &&
                lenovo.config.systemd.timers.deploy-msi-ms7758.timerConfig.OnCalendar == [
                  "Mon-Fri 09..18:10/15"
                  "Sat,Sun 11..18:10/15"
                ]
              && lenovo.config.systemd.timers.deploy-asus-b460m.timerConfig.OnCalendar == "Mon-Fri 09..18:05/15"
            );
          assert expect
            "msi's deploy window follows its fleet power window: a Tue,Thu wake at 10:30 and power-off at 18:00 run it Tue,Thu from 11:10 to 15:55 (#2672) (${toString (failing msiMoved)})"
            (
              msiMoved.systemd.timers.deploy-msi-ms7758.timerConfig.OnCalendar == "Tue,Thu 11..15:10/15"
              && !caught "homelab.deployUnits" (failing msiMoved)
            );
          assert expect
            "one deploy at a time: every deploy unit holds /run/deploy-active/<h> while it runs, its live reading included, and skips its run while that directory is not empty (#2672)"
            (lib.all (h: alone h (unit h)) (hosts ++ [ "lenovo" ]));
          assert expect "seeded: a deploy unit without the condition is caught" (
            !alone "black-pi" (unit "black-pi" // { unitConfig = { }; })
          );
          assert expect
            "seeded: a deploy unit whose runtime directory is outside /run/deploy-active is caught"
            (
              !alone "lenovo" (
                unit "lenovo"
                // {
                  serviceConfig = (unit "lenovo").serviceConfig // {
                    RuntimeDirectory = "deploy";
                  };
                }
              )
            );
          assert expect "seeded: a deploy unit holding another host's directory is caught" (
            !alone "acer-swift" (unit "black-pi")
          );
          assert expect
            "ordering: every deploy unit starts after acer's, lenovo's after every other's, acer's after none (#2672)"
            (
              after "acer-swift" == [ ]
              && lib.all (h: after h == [ "deploy-acer-swift.service" ]) [
                "black-pi"
                "msi-ms7758"
                "asus-b460m"
              ]
              &&
                lib.sort lib.lessThan (after "lenovo") == [
                  "deploy-acer-swift.service"
                  "deploy-asus-b460m.service"
                  "deploy-black-pi.service"
                  "deploy-msi-ms7758.service"
                ]
            );
          assert expect
            "every deploy's failure pager pages once per failure streak: deploy-due --first-failure as its ExecCondition (#1876)"
            (
              lib.all (
                h:
                lib.hasSuffix "/bin/deploy-due --first-failure ${h}" (
                  c.systemd.services."deploy-${h}-failed".serviceConfig.ExecCondition or ""
                )
              ) (hosts ++ [ "lenovo" ])
            );
          pkgs.runCommand "deploy-units" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            mkdir bin state
            cat > bin/systemctl <<EOF
            #!${pkgs.python3.interpreter}
            import pathlib
            p = pathlib.Path("$PWD/ended")
            print(p.read_text().strip() if p.exists() else 0)
            EOF
            chmod +x bin/systemctl
            export PATH=$PWD/bin:$PATH
            pages=0
            failed() {
              if ${c.systemd.services.deploy-acer-swift-failed.serviceConfig.ExecCondition} --state state; then
                pages=$((pages + 1))
              fi
              python3 -c 'import time; print(int(time.monotonic() * 1e6))' > ended
            }
            touch state/acer-swift.sha
            failed
            failed
            [ "$pages" = 1 ] || { echo "deploy-units: two failed acer deploys in a row paged $pages times, not once"; exit 1; }
            sleep 0.1
            touch state/acer-swift.sha
            failed
            [ "$pages" = 2 ] || { echo "deploy-units: a failure after a good deploy did not page"; exit 1; }
            mkdir stub
            cat > stub/date <<EOF
            #!${pkgs.runtimeShell}
            echo "\$NOW"
            EOF
            cat > stub/curl <<EOF
            #!${pkgs.runtimeShell}
            for a; do last=\$a; done
            echo "\$last" > $PWD/posted
            EOF
            chmod +x stub/date stub/curl
            posts() {
              sed -E 's,/nix/store/[^ ]+/bin/(date|curl) ,\1 ,g' "$1" > page.sh
              NOW=$2 PATH=$PWD/stub:$PATH bash page.sh
              [ "$(cat posted)" = "$3" ] || { echo "deploy-units: $1 at $2 posted to $(cat posted), not $3"; exit 1; }
            }
            for page in ${pkgs.writeText "deploy-failed" c.systemd.services.deploy-acer-swift-failed.script} ${pkgs.writeText "reboot-pending" c.systemd.services.deploy-black-pi-reboot-pending.script}; do
              for t in 02:00 ${c.sam.fleet.night.start} 08:29; do posts "$page" "$t" ${c.sam.fleet.improvementsUrl}; done
              for t in 12:00 ${c.sam.fleet.night.end} 20:59; do posts "$page" "$t" ${c.sam.fleet.pageUrl}; done
            done
            echo ok > $out
          '';
        deploy-units-seed-pi-before-builder =
          assert expect "seeded: black-pi at Mon-Fri 07:00, before its builder msi wakes, passes" (
            caught "black-pi at Mon-Fri 07:00 is not inside the window of msi-ms7758" (failing piEarly)
          );
          pkgs.writeText "deploy-units-seed-pi-before-builder" "ok";
        deploy-units-seed-pi-before-builder-opens =
          assert expect "seeded: black-pi at Mon-Fri 08:40, the minute nix-builder-window opens, passes" (
            caught "black-pi at Mon-Fri 08:40 is not inside the window of msi-ms7758" (
              failing (piAt "Mon-Fri 08:40" [ ])
            )
          );
          assert expect
            "seeded: black-pi at Mon-Fri 08:40 with nix-builder-window's OnCalendar reordered passes, or fails as having no time"
            (
              let
                failed = failing (piAt "Mon-Fri 08:40" reordered);
              in
              caught "black-pi at Mon-Fri 08:40 is not inside the window of msi-ms7758" failed
              && !(caught noTime failed)
            );
          assert expect
            "seeded: nix-builder-window with no HH:MM in its OnCalendar passes, or lets black-pi at Mon-Fri 10:30 through"
            (
              let
                failed = failing (piAt "Mon-Fri 10:30" (opensAt [ "hourly" ]));
              in
              caught noTime failed
              && caught "black-pi at Mon-Fri 10:30 is not inside the window of msi-ms7758" failed
            );
          assert expect
            "seeded: nix-builder-window opening at Mon-Fri 07:00 lets black-pi at Mon-Fri 07:30 through, before msi wakes"
            (
              caught "black-pi at Mon-Fri 07:30 is not inside the window of msi-ms7758" (
                failing (piAt "Mon-Fri 07:30" (opensAt "Mon-Fri 07:00"))
              )
            );
          assert expect
            "on duty: msi's hourly nix-builder-window bounds no deploy, so black-pi at Mon-Fri 08:40 is placed, still gated on it, and still not before msi wakes"
            (
              let
                at = onDutyAt "Mon-Fri 08:40" [ ];
              in
              at.systemd.timers.nix-builder-window.timerConfig.OnCalendar == [ "*-*-* *:00:00" ]
              && failing at == [ ]
              && lib.any (lib.hasSuffix "is-active --quiet nix-builder-window.service") at.systemd.services.deploy-black-pi.serviceConfig.ExecCondition
              && caught "black-pi at Mon-Fri 07:00 is not inside the window of msi-ms7758" (
                failing (onDutyAt "Mon-Fri 07:00" [ ])
              )
            );
          pkgs.writeText "deploy-units-seed-pi-before-builder-opens" "ok";
        deploy-units-seed-pi-hourly-late =
          assert expect
            "seeded: black-pi hourly to Mon-Fri 19:30, its last run's 2 h bound past msi's power-off, passes"
            (
              caught "black-pi at Mon-Fri 09..19:30 is not inside the window of msi-ms7758" (
                failing (piAt "Mon-Fri 09..19:30" [ ])
              )
            );
          assert expect "seeded: black-pi hourly from Mon-Fri 07:30, before msi wakes, passes" (
            caught "black-pi at Mon-Fri 07..12:30 is not inside the window of msi-ms7758" (
              failing (piAt "Mon-Fri 07..12:30" [ ])
            )
          );
          pkgs.writeText "deploy-units-seed-pi-hourly-late" "ok";
        deploy-units-seed-pi-off-duty =
          let
            real = piAt "Mon-Fri 09..16:02/15" [ ];
            justOpen = piAt "Mon-Fri 08:41" [ ];
            asusOnDuty = piAt "Mon-Fri 09..16:02/15" [
              { sam.fleet.hosts.asus-b460m.alwaysOnUntilOwnerSays = lib.mkForce "2026-12-21"; }
            ];
            conds = real.systemd.services.deploy-black-pi.serviceConfig.ExecCondition;
            gate =
              lib.lists.findFirstIndex
                (lib.hasSuffix "/bin/systemctl is-active --quiet nix-builder-window.service")
                null
                conds;
            msi = lib.lists.findFirstIndex (lib.hasSuffix "/bin/deploy-due --reachable msi-ms7758") null conds;
          in
          assert expect
            "off duty: black-pi at its real Mon-Fri 09..16:02/15 fails no assertion (${toString (failing real)})"
            (failing real == [ ]);
          assert expect
            "off duty: black-pi at Mon-Fri 08:41, the minute after nix-builder-window opens, fails no assertion (${toString (failing justOpen)})"
            (failing justOpen == [ ]);
          assert expect
            "off duty: deploy-black-pi requires nix-builder-window.service active right before it reaches msi-ms7758 (gate at ${toString gate}, msi at ${toString msi})"
            (gate != null && msi == gate + 1);
          assert expect
            "off duty: msi's and black-pi's timers keep msi's weekdays and weekend, asus, still on duty, runs every day, and a single HH:MM keeps its time on duty"
            (
              real.systemd.timers.deploy-msi-ms7758.timerConfig.OnCalendar == [
                "Mon-Fri 09..18:10/15"
                "Sat,Sun 11..18:10/15"
              ]
              && real.systemd.timers.deploy-black-pi.timerConfig.OnCalendar == "Mon-Fri 09..16:02/15"
              && asusOnDuty.systemd.timers.deploy-asus-b460m.timerConfig.OnCalendar == "*-*-* 09..18:05/15"
              && justOpen.systemd.timers.deploy-black-pi.timerConfig.OnCalendar == "Mon-Fri 08:41"
              &&
                (onDutyAt "Mon-Fri 08:41" [ ]).systemd.timers.deploy-black-pi.timerConfig.OnCalendar
                == "*-*-* 08:41"
            );
          pkgs.writeText "deploy-units-seed-pi-off-duty" "ok";
        deploy-units-pi-needs-only-to-build =
          assert expect
            "black-pi asks msi only to build: no msi reach or window gate among its conditions, but deploy-due --needs after the due check and before the health check, with the window unit, msi and nix in the deploy lane (#1594) (${toString piConds})"
            (
              let
                step = lib.elemAt piConds piNeeds;
                due = lib.lists.findFirstIndex (lib.hasInfix "/bin/deploy-due --repo ") null piConds;
                health = lib.lists.findFirstIndex (lib.hasInfix "/bin/deploy-due --healthy ") null piConds;
              in
              failing lenovo.config == [ ]
              && healthy piConds
              && !lib.any (lib.hasInfix "--reachable msi-ms7758") piConds
              && !lib.any (lib.hasInfix "is-active --quiet nix-builder-window") piConds
              && piNeeds != null
              && due < piNeeds
              && piNeeds < health
              && lib.hasInfix " --target black-pi --build-on local " step
              && lib.hasInfix " --unit nix-builder-window.service --node msi-ms7758 -- " step
              && lib.hasInfix "/bin/flock -w 3600 /run/deploy/lane.lock " step
              && lib.hasSuffix "/bin/nix" step
            );
          assert expect "acer, msi, asus and lenovo ask nothing of --needs" (
            lib.all
              (
                h:
                !lib.any (lib.hasInfix "--needs")
                  lenovo.config.systemd.services."deploy-${h}".serviceConfig.ExecCondition
              )
              [
                "acer-swift"
                "msi-ms7758"
                "asus-b460m"
                "lenovo"
              ]
          );
          assert expect
            "seeded: black-pi at its real *-*-* 09..19:02/15 but gated on msi for every deploy passes the window check"
            (caught "black-pi at *-*-* 09..19:02/15 is not inside the window of msi-ms7758" (failing piGated));
          pkgs.writeText "deploy-units-pi-needs-only-to-build" "ok";
        deploy-units-seed-msi-late =
          assert expect "seeded: msi at Mon-Fri 20:30 passes" (
            caught "msi-ms7758 at Mon-Fri 20:30 is not inside the window of msi-ms7758" (failing late)
          );
          assert expect "seeded: msi hourly to Mon-Fri 19:10, its last run's 2 h bound past power-off, passes"
            (
              caught "msi-ms7758 at Mon-Fri 09..19:10 is not inside the window of msi-ms7758" (failing lateHourly)
            );
          assert expect
            "seeded: msi every 15 min to Mon-Fri 19:00, its last run at 19:45 plus 2 h past power-off where 19:00 alone fits, passes"
            (
              caught "msi-ms7758 at Mon-Fri 09..19:00/15 is not inside the window of msi-ms7758" (
                failing lateStep
              )
            );
          assert expect "seeded: msi at Sat,Sun 09..16:10, before its 11:00 weekend wake, passes" (
            caught "msi-ms7758 at Mon-Fri 09..16:10, Sat,Sun 09..16:10 is not inside the window of msi-ms7758" (
              failing weekendEarly
            )
          );
          assert expect "seeded: asus at Sat,Sun 12..16:10, with no weekend wake, passes" (
            caught "asus-b460m at Mon-Fri 09..16:50, Sat,Sun 12..16:10 is not inside the window of asus-b460m" (
              failing asusWeekend
            )
          );
          pkgs.writeText "deploy-units-seed-msi-late" "ok";
        deploy-units-seed-deployer-listed =
          assert expect "seeded: lenovo among the hosts passes" (
            caught "names lenovo, the deployer itself" (failing listed)
          );
          pkgs.writeText "deploy-units-seed-deployer-listed" "ok";
      };
    };
}
