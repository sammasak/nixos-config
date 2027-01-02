{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.deployUnits;
  fleet = config.sam.fleet;
  user = config.sam.profile.username;
  table = (import ../../flake-modules/hosts.nix).configurations.nixos;
  deployerAttr = lib.findFirst (n: (table.${n}.hostDir or n) == fleet.deployer) null (
    lib.attrNames table
  );
  due = lib.getExe (pkgs.callPackage ../../pkgs/deploy-due/package.nix { });
  ssh = "${pkgs.openssh}/bin/ssh -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes";
  flake = "git+ssh://git@github.com/${cfg.repo}";
  remote = "git@github.com:${cfg.repo}.git";
  timeout = 2;
  units = cfg.hosts // {
    ${deployerAttr} = {
      calendar = null;
      needs = [ ];
      needsOnlyToBuild = false;
    };
  };
  target = h: table.${h}.deploy.hostname or h;
  fleetName = h: table.${h}.hostDir or h;
  windowed = h: (fleet.hosts.${fleetName h}.power or null) != null;
  gating = hc: lib.optionals (!hc.needsOnlyToBuild) hc.needs;
  rebooting = lib.filterAttrs (h: _: !windowed h) cfg.hosts;
  times =
    spec:
    let
      m = builtins.match "(.* )?([0-9]{2})(\\.\\.([0-9]{2}))?:([0-9]{2})(/([0-9]+))?" spec;
      minute = lib.toIntBase10 (lib.elemAt m 4);
      step = if lib.elemAt m 6 == null then 60 else lib.max 1 (lib.toIntBase10 (lib.elemAt m 6));
      at = hour: lib.toIntBase10 hour * 60 + minute;
    in
    if m == null then
      null
    else
      {
        first = at (lib.elemAt m 1);
        last =
          at (if lib.elemAt m 3 == null then lib.elemAt m 1 else lib.elemAt m 3)
          + (59 - minute) / step * step;
      };
  minutes = spec: (times spec).first or null;
  days =
    spec:
    let
      m = builtins.match "(.*) [0-9]{2}(\\.\\.[0-9]{2})?:[0-9]{2}(/[0-9]+)?" spec;
    in
    if m == null then null else lib.head m;
  builderWindow = config.systemd.timers.nix-builder-window.timerConfig.OnCalendar or null;
  builderOnDuty = fleet.hosts.${fleet.builder}.alwaysOnUntilOwnerSays != null;
  builderOpensLate = builderWindow != null && !builderOnDuty;
  builderOpens =
    let
      starts = lib.filter (m: m != null) (map minutes (lib.toList builderWindow));
    in
    if starts == [ ] then null else lib.foldl' lib.min (lib.head starts) (lib.tail starts);
  early =
    h: n: wake: at:
    at < minutes wake
    || (
      n != h
      && fleetName n == fleet.builder
      && builderOpensLate
      && (builderOpens == null || at <= builderOpens)
    );
  outside =
    h: hc:
    lib.filter (
      n:
      let
        power = fleet.hosts.${fleetName n}.power or null;
      in
      power != null
      && lib.any (
        calendar:
        let
          at = times calendar;
          wake = lib.findFirst (w: days w == days calendar) null (lib.toList power.wake);
        in
        at == null || wake == null || early h n wake at.first || at.last + timeout * 60 > minutes power.off
      ) (lib.toList hc.calendar)
    ) ([ h ] ++ gating hc);
  outsideWindow = lib.filterAttrs (h: hc: outside h hc != [ ]) cfg.hosts;
  onDuty = n: (fleet.hosts.${fleetName n}.alwaysOnUntilOwnerSays or null) != null;
  everyDay =
    h: hc:
    let
      nodes = lib.filter windowed ([ h ] ++ gating hc);
    in
    lib.all (c: days c != null) (lib.toList hc.calendar) && nodes != [ ] && lib.all onDuty nodes;
  daily = c: "*-*-* ${lib.removePrefix "${days c} " c}";
  onCalendar =
    h: hc:
    if !everyDay h hc then
      hc.calendar
    else if lib.isList hc.calendar then
      lib.unique (map daily hc.calendar)
    else
      daily hc.calendar;
in
{
  options.homelab.deployUnits = {
    enable = lib.mkEnableOption "one deploy-<host> timer and oneshot per deployed host, on the deployer, and the deployer's own deploy-<deployer> oneshot, timed only by deployerCalendar";
    repo = lib.mkOption {
      type = lib.types.strMatching "[A-Za-z0-9-]+/[A-Za-z0-9._-]+";
      default = "sammasak/nixos-config";
      description = "The GitHub owner/name whose main the units deploy, over git+ssh with the deployer's key.";
    };
    deployerCalendar = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The OnCalendar of a timer for the deployer's own deploy-<deployer> unit, which deploys acer's last good sha over loopback; null, no timer, and only just deploy runs it.";
    };
    refuseHeavyBuilds = lib.mkEnableOption "refusing a deploy whose host would build a derivation that is not preferLocalBuild, neither on the target nor in its substituters, or whose count is unknown (deploy-due --refuse-heavy); off, the count is only recorded as the deploy record's heavy_builds";
    hosts = lib.mkOption {
      default = { };
      description = "The deployed hosts by flake attribute, each with its timer's OnCalendar, one HH:MM, an hourly HH..HH:MM or HH..HH:MM/N every N minutes; a windowed host's inside its power window, its last run's ${toString timeout} h bound, the lane's wait and the deploy, ending by power-off. One host is deployed and read at a time, its live reading included: each deploy unit holds RuntimeDirectory /run/deploy-active/<h> and starts only while /run/deploy-active is empty (ConditionDirectoryNotEmpty=!/run/deploy-active), and every one is ordered after acer-swift's and the deployer's after every other's, so a deploy fired while one it is ordered after runs waits for it to end and then checks the condition, and one fired while any other runs skips its run, which its timer's next run retries. While the host and every windowed node it needs are on duty (sam.fleet.hosts.<h>.alwaysOnUntilOwnerSays), its timer keeps these hours and runs every day.";
      type = lib.types.attrsOf (
        lib.types.submodule {
          options = {
            calendar = lib.mkOption {
              type = lib.types.either lib.types.str (lib.types.listOf lib.types.str);
              description = "The deploy timer's OnCalendar; its days become every day while the host and every windowed node it needs are on duty.";
            };
            needs = lib.mkOption {
              type = lib.types.listOf lib.types.str;
              default = [ ];
              description = "Deploy nodes besides the target that the deploy needs up, such as its builder: each unreachable one skips the run, as the target does.";
            };
            needsOnlyToBuild = lib.mkOption {
              type = lib.types.bool;
              default = false;
              description = "Ask the needs only when the deploy would build: deploy-due --needs runs with none of them when the building store already holds the deploy profile at the due rev, else needs nix-builder-window active (for the fleet builder) and each one reachable; the timer need not sit inside their windows.";
            };
          };
        }
      );
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.deployUnits deploys with the deployer's key and lane: only on sam.fleet.deployer (${fleet.deployer}), not ${config.networking.hostName}.";
      }
      {
        assertion = lib.all (h: table ? ${h}) (lib.attrNames cfg.hosts);
        message = "homelab.deployUnits.hosts names ${
          toString (lib.filter (h: !(table ? ${h})) (lib.attrNames cfg.hosts))
        }, not a deploy node of flake-modules/hosts.nix.";
      }
      {
        assertion = lib.all (h: table ? ${h}) (lib.concatMap (hc: hc.needs) (lib.attrValues cfg.hosts));
        message = "homelab.deployUnits.hosts.<h>.needs names ${
          toString (lib.filter (h: !(table ? ${h})) (lib.concatMap (hc: hc.needs) (lib.attrValues cfg.hosts)))
        }, not a deploy node of flake-modules/hosts.nix.";
      }
      {
        assertion = !(cfg.hosts ? ${toString deployerAttr});
        message = "homelab.deployUnits.hosts names ${toString deployerAttr}, the deployer itself: its own unit's timer is homelab.deployUnits.deployerCalendar (and just deploy ${toString deployerAttr}).";
      }
      {
        assertion = !builderOpensLate || builderOpens != null;
        message = "homelab.deployUnits: nix-builder-window's OnCalendar (${toString (lib.toList builderWindow)}) has no HH:MM time, so no deploy that needs the fleet builder can be placed after it opens.";
      }
      {
        assertion = outsideWindow == { };
        message = "homelab.deployUnits: ${
          lib.concatStringsSep ", " (
            lib.mapAttrsToList (
              h: hc:
              "${h} at ${lib.concatStringsSep ", " (lib.toList hc.calendar)} is not inside the window of ${lib.concatStringsSep " and " (outside h hc)}"
            ) outsideWindow
          )
        }: a deploy runs inside its host's power window and each needed node's, after the fleet builder's nix-builder-window opens (its earliest OnCalendar time; a window that opens late, at an hourly retry, skips that day's run; a builder on duty, sam.fleet.hosts.<builder>.alwaysOnUntilOwnerSays, keeps it open around the clock, so no opening bounds the deploy), its last run's ${toString timeout} h bound, the lane's wait and the deploy, ending by power-off (sam.fleet.hosts.<h>.power).";
      }
    ];

    systemd.services =
      lib.concatMapAttrs (h: hc: {
        "deploy-${h}" = {
          description = "Deploy ${
            if h == "acer-swift" then "origin/main" else "acer's last good sha"
          } to ${h}; TimeoutStartSec bounds its conditions (the gate's ssh included), the lane wait and the deploy";
          restartIfChanged = false;
          unitConfig.ConditionDirectoryNotEmpty = "!/run/deploy-active";
          after = map (n: "deploy-${n}.service") (
            if h == deployerAttr then lib.attrNames cfg.hosts else lib.optional (h != "acer-swift") "acer-swift"
          );
          environment = {
            GH_NO_UPDATE_NOTIFIER = "1";
            GH_PROMPT_DISABLED = "1";
          };
          path = [
            config.nix.package
            pkgs.git
            pkgs.gh
            pkgs.openssh
            pkgs.iputils
            (pkgs.callPackage ../../pkgs/platform-record/package.nix { })
          ];
          serviceConfig = {
            Type = "oneshot";
            User = user;
            StateDirectory = "deploy";
            RuntimeDirectory = "deploy-active/${h}";
            Slice = "system-nixwork.slice";
            MemoryMax = "6G";
            MemorySwapMax = 0;
            OOMScoreAdjust = -500;
            TimeoutStartSec = "${toString timeout}h";
            ExecCondition = [
              "${due} --reachable ${target h}"
            ]
            ++ lib.concatMap (
              n:
              lib.optional (
                fleetName n == fleet.builder && builderWindow != null
              ) "${lib.getExe' config.systemd.package "systemctl"} is-active --quiet nix-builder-window.service"
              ++ [ "${due} --reachable ${target n}" ]
            ) (gating hc)
            ++ [
              "${due} --repo ${remote}${
                lib.optionalString (h != "acer-swift") " --follow acer-swift --github ${cfg.repo}"
              } ${h}"
            ]
            ++ lib.optional (hc.needsOnlyToBuild && hc.needs != [ ]) (
              lib.escapeShellArgs (
                [
                  due
                  "--needs"
                  h
                  "--flake"
                  flake
                  "--target"
                  (target h)
                  "--build-on"
                  (if table.${h}.deploy.remoteBuild then "target" else "local")
                ]
                ++ lib.optionals (lib.any (n: fleetName n == fleet.builder) hc.needs && builderWindow != null) [
                  "--unit"
                  "nix-builder-window.service"
                ]
                ++ lib.concatMap (n: [
                  "--node"
                  (target n)
                ]) hc.needs
                ++ [
                  "--"
                  "${pkgs.util-linux}/bin/flock"
                  "-w"
                  "3600"
                  "/run/deploy/lane.lock"
                  "${config.nix.package}/bin/nix"
                ]
              )
            )
            ++ [ "${due} --healthy ${target h}" ]
            ++ lib.optional (h != "acer-swift") "${due} --canary deploy-acer-swift.service";
            ExecStart = "${due} --run ${h} --flake ${flake} --target ${target h} --build-on ${
              if table.${h}.deploy.remoteBuild then "target" else "local"
            }${lib.optionalString cfg.refuseHeavyBuilds " --refuse-heavy"} -- ${pkgs.util-linux}/bin/flock -w 3600 /run/deploy/lane.lock ${config.nix.package}/bin/nix";
            ExecStartPost = [
              "${ssh} deploy@${target h} systemctl is-system-running --wait"
              "-${pkgs.coreutils}/bin/timeout 15m ${due} --live ${h} --flake ${flake} --target ${target h} --github ${cfg.repo} -- ${config.nix.package}/bin/nix"
              "${due} --repo ${remote} --record ${h}"
            ];
            ExecStopPost = "${due} --record-failure ${h}";
          };
          onSuccess = [ "deploy-${h}-reboot-pending.service" ];
        };
        "deploy-${h}-failed".serviceConfig.ExecCondition = "${due} --first-failure ${h}";
        "deploy-${h}-reboot-pending" = {
          description = "Page that a deploy of ${h} is staged as its next boot (deploy-due --run, a systemd or kernel change)";
          unitConfig.ConditionPathExists = "/var/lib/deploy/${h}.boot";
          serviceConfig = {
            Type = "oneshot";
            DynamicUser = true;
            LoadCredential = [ "ntfy-auth:${config.sops.templates."ntfy-publish.header".path}" ];
          };
          script = ''
            url=${lib.escapeShellArg fleet.pageUrl}
            now=$(${pkgs.coreutils}/bin/date +%H:%M)
            if [[ ! "$now" < ${fleet.night.start} ${
              if fleet.night.start > fleet.night.end then "||" else "&&"
            } "$now" < ${fleet.night.end} ]]; then url=${lib.escapeShellArg fleet.improvementsUrl}; fi
            ${pkgs.curl}/bin/curl -fsS -m 10 --retry 3 --retry-connrefused --retry-all-errors -H "Priority: high" -H @"$CREDENTIALS_DIRECTORY/ntfy-auth" -d "reboot pending ${h}: deployed as its next boot, systemd or kernel changed; ${
              if windowed h then
                "it boots it at its next wake"
              else if !(rebooting ? ${h}) then
                "it is the deployer and never reboots itself: reboot it by hand when its sessions allow"
              else
                "deploy-${h}-reboot reboots it, paging, once no guest runs (stop them first), no claude or pi runs and no heavy-work lock is held"
            }. Detail: /var/lib/deploy/${h}.boot on ${fleet.deployer}" "$url"
          '';
        };
      }) units
      // lib.mapAttrs' (
        h: _:
        lib.nameValuePair "deploy-${h}-reboot" {
          description = "Reboot ${h} into its staged deploy once it is idle: no guest running, no claude or pi process, no heavy-work lock holder, deploy-${h} not running; pages first";
          path = [ pkgs.openssh ];
          after = [ "deploy-${h}.service" ];
          unitConfig.ConditionPathExists = "/var/lib/deploy/${h}.boot";
          serviceConfig = {
            Type = "oneshot";
            User = user;
            StateDirectory = "deploy";
            TimeoutStartSec = "2min";
            LoadCredential = [ "ntfy-auth:${config.sops.templates."ntfy-publish.header".path}" ];
            ExecCondition = [
              "${due} --reachable ${target h}"
              "${due} --pending ${h} --target ${target h}"
              "${due} --idle ${target h} --unit deploy-${h}.service"
            ];
          };
          script = ''
            ${pkgs.curl}/bin/curl -fsS -m 10 --retry 3 --retry-connrefused --retry-all-errors -H @"$CREDENTIALS_DIRECTORY/ntfy-auth" --data-binary "rebooting ${h} into its staged deploy, idle: $(cat /var/lib/deploy/${h}.boot)" ${lib.escapeShellArg fleet.pageUrl}
            ${ssh} deploy@${target h} sudo -n systemd-run --on-active=5 systemctl reboot
          '';
        }
      ) rebooting;

    systemd.timers =
      lib.mapAttrs' (
        h: hc:
        lib.nameValuePair "deploy-${h}" {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = onCalendar h hc;
            Persistent = false;
          };
        }
      ) cfg.hosts
      // lib.optionalAttrs (cfg.deployerCalendar != null) {
        "deploy-${deployerAttr}" = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = cfg.deployerCalendar;
            Persistent = false;
          };
        };
      }
      // lib.mapAttrs' (
        h: _:
        lib.nameValuePair "deploy-${h}-reboot" {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "*-*-* 08..20:20";
            Persistent = false;
          };
        }
      ) rebooting;

    homelab.failurePages =
      lib.mapAttrs' (
        h: _:
        lib.nameValuePair "deploy-${h}" {
          unit = "deploy-${h}";
          nightUrl = fleet.improvementsUrl;
          message = "deploy of ${h} failed: journalctl -u deploy-${h} on ${fleet.deployer}";
        }
      ) units
      // lib.mapAttrs' (
        h: _:
        lib.nameValuePair "deploy-${h}-reboot" {
          unit = "deploy-${h}-reboot";
          message = "reboot of ${h} into its staged deploy failed: journalctl -u deploy-${h}-reboot on ${fleet.deployer}";
        }
      ) rebooting;
  };
}
