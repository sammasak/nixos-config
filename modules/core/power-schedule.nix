{
  config,
  lib,
  pkgs,
  ...
}:

let
  inherit (lib) mkEnableOption mkIf mkMerge;
  cfg = config.sam.powerSchedule;
  hosts = config.sam.fleet.hosts;
  host = config.networking.hostName;
  windowed = lib.filterAttrs (_: h: h.power != null) hosts;
  prefix = name: lib.head (lib.splitString "-" name);
  entry =
    hosts.${host} or {
      power = null;
      quiet = null;
      alwaysOnUntilOwnerSays = null;
    };
  own = entry.power;
  inherit (entry) quiet;
  inherit (config.sam.fleet) night;
  both = lib.attrNames (lib.filterAttrs (_: h: h.power != null && h.quiet != null) hosts);
  nightQuiet = "${pkgs.python3}/bin/python3 -I ${../../scripts/night-quiet.py} ${night.start} ${night.end} ${
    toString (if quiet == null then 100 else quiet.maxPerfPct)
  }";
  awake = lib.filter (n: !hosts.${n}.sleeps) (lib.attrNames windowed);
  prefixes = map prefix (lib.attrNames windowed);
in
{
  options.sam.powerSchedule = {
    waker.enable = mkEnableOption "sending every host with a fleet power window its Wake-on-LAN packet (enable on an always-on host)";
    poweroff.enable = lib.mkOption {
      type = lib.types.bool;
      default = own != null && entry.alwaysOnUntilOwnerSays == null;
      description = "This host's scheduled poweroff from its fleet power window. Wake-on-LAN (upstream's networking.interfaces.<nic>.wakeOnLan) is armed whenever the host has a window, this off included, so the NIC stays armed across a poweroff after this is turned back on by a live switch (#2316).";
    };
    quiet.enable = lib.mkOption {
      type = lib.types.bool;
      default = quiet != null;
      description = "This host's night throttle (scripts/night-quiet.py) from its fleet quiet entry.";
    };
  };

  config = mkMerge [
    {
      warnings =
        lib.optional (own != null && entry.alwaysOnUntilOwnerSays == null && !cfg.poweroff.enable)
          "${host} has a fleet power window (modules/core/fleet.nix) but sam.powerSchedule.poweroff.enable is off: it will not power itself off at ${own.off}. Only a VM test that borrows its name should do that.";
      assertions = [
        {
          assertion = awake == [ ];
          message = "modules/core/fleet.nix: ${toString awake} has a power window, so it is off by plan: set sleeps = true on its entry.";
        }
        {
          assertion = !cfg.waker.enable || !(hosts.${host} or { sleeps = false; }).sleeps;
          message = "sam.powerSchedule.waker runs only on an always-on host; ${host} sleeps (modules/core/fleet.nix), so it would miss the wakes.";
        }
        {
          assertion = both == [ ];
          message = "modules/core/fleet.nix: ${toString both} has both a power window and a quiet night; a host is either off or throttled through the night.";
        }
        {
          assertion = !pkgs.stdenv.hostPlatform.isAarch || (own == null && quiet == null);
          message = "modules/core/fleet.nix: ${host} is an ARM board, fanless, with no Wake-on-LAN NIC or intel_pstate: it declares neither a power window nor a quiet night.";
        }
        {
          assertion =
            quiet == null
            || (
              quiet.driver == "intel_pstate"
              && pkgs.stdenv.hostPlatform.isx86_64
              && !lib.elem "intel_pstate=disable" config.boot.kernelParams
            );
          message = "${host} is quiet through the night with driver intel_pstate (modules/core/fleet.nix), so it must be an x86_64 Intel host that keeps intel_pstate (no intel_pstate=disable in boot.kernelParams); scripts/night-quiet.py writes its no_turbo and max_perf_pct.";
        }
        {
          assertion = lib.length prefixes == lib.length (lib.unique prefixes);
          message = "modules/core/power-schedule.nix: two power-window hosts share the unit prefix of their names (${toString prefixes}).";
        }
      ]
      ++ lib.optional (own != null) {
        assertion =
          (config.systemd.network.links."40-${own.interface}".linkConfig.WakeOnLan or null) == "magic";
        message = "${host} has a power window on ${own.interface} (modules/core/fleet.nix), so it needs networking.interfaces.${own.interface}.wakeOnLan.enable (WakeOnLan=magic in its 40-${own.interface}.link, which udev applies), or no wake reaches it.";
      };
    }

    (mkIf cfg.waker.enable {
      systemd.services = lib.mapAttrs' (
        name: h:
        lib.nameValuePair "${prefix name}-wake" {
          description = "Wake ${name} via Wake-on-LAN";
          serviceConfig = {
            Type = "oneshot";
            ExecStart = "${pkgs.wakeonlan}/bin/wakeonlan ${h.power.mac}";
          };
        }
      ) windowed;
      systemd.timers = lib.mapAttrs' (
        name: h:
        lib.nameValuePair "${prefix name}-wake" {
          description = "Wake ${name} on the work-hours schedule";
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = h.power.wake;
            Persistent = false;
          };
        }
      ) windowed;
    })

    (mkIf (quiet != null && cfg.quiet.enable) {
      systemd = {
        services = {
          night-quiet = {
            description = "CPU for the time of day: throttled through the fleet's night";
            wantedBy = [ "multi-user.target" ];
            serviceConfig = {
              Type = "oneshot";
              RemainAfterExit = true;
              ExecStart = nightQuiet;
            };
          };
          night-quiet-edge = {
            description = "CPU for the time of day, at the night's start and end";
            serviceConfig = {
              Type = "oneshot";
              ExecStart = nightQuiet;
            };
          };
        };
        timers.night-quiet-edge = {
          description = "The fleet's night starting and ending";
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = [
              "*-*-* ${night.start}:00"
              "*-*-* ${night.end}:00"
            ];
            Persistent = false;
          };
        };
      };
    })

    (mkIf (own != null) {
      networking.interfaces.${own.interface}.wakeOnLan.enable = true;
    })

    (mkIf (own != null && cfg.poweroff.enable) {
      systemd = {
        services = {
          "${prefix host}-scheduled-shutdown" = {
            description = "Scheduled poweroff of ${prefix host}";
            serviceConfig = {
              Type = "oneshot";
              ExecStart = "${pkgs.systemd}/bin/systemctl poweroff";
            };
          };
        };
        timers."${prefix host}-scheduled-shutdown" = {
          description = "Scheduled work-hours shutdown of ${prefix host}";
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = own.offCalendar;
            Persistent = false;
          };
        };
      };
    })
  ];
}
