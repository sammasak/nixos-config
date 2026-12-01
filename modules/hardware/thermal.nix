# Lives under `sam.thermal`, not `hardware.thermal`: `hardware.*` is upstream
# NixOS territory, and squatting in it makes a local option indistinguishable
# from a nixpkgs one, and collides outright the day upstream adds that name.
{
  config,
  lib,
  ...
}:

let
  cfg = config.sam.thermal;
  fanOffUntil = 60;
  stepDegrees = 5;
  bandDegrees = 8;
  noUpperBound = 32767;
  fullSpeedFrom = 93;
in
{
  options.sam.thermal = {
    enable = lib.mkEnableOption "laptop fan and CPU power control: thinkfan or thermald by `platform`, and `energyPerformancePreference`";

    platform = lib.mkOption {
      type = lib.types.enum [
        "thinkpad"
        "generic"
      ];
      default = "generic";
      description = "Fan control: `thinkpad` runs thinkfan over thinkpad_acpi with fan_control=1, `generic` runs thermald.";
    };

    energyPerformancePreference = lib.mkOption {
      type = lib.types.enum [
        "default"
        "performance"
        "balance_performance"
        "balance_power"
        "power"
      ];
      default = "default";
      description = ''
        Intel HWP Energy Performance Preference (EPP). Controls the bias between
        performance and power savings within the current governor constraints.
        "balance_power" reduces idle frequency further without impacting throughput. Applied once at boot by
        cpu-power-tuning; a desktop that activates power-profiles-daemon over D-Bus writes its profile's EPP instead.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    # thermald is useful on generic Intel laptops, but on ThinkPad platforms
    # it often exits early due to platform checks and provides no control.
    services.thermald.enable = lib.mkIf (cfg.platform == "generic") true;

    assertions = [
      {
        assertion = cfg.energyPerformancePreference == "default" || config.sam.noSuspend.enable;
        message = "sam.thermal.energyPerformancePreference is applied once at boot and nothing applies it again after a resume: set sam.noSuspend.enable, or re-apply it after resume.";
      }
    ];

    systemd.services.cpu-power-tuning = lib.mkIf (cfg.energyPerformancePreference != "default") {
      description = "Apply CPU turbo/EPP power tuning";
      wantedBy = [ "multi-user.target" ];
      serviceConfig.Type = "oneshot";

      enableStrictShellChecks = true;
      script = ''
        applied=0
        for f in /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do
          [ -w "$f" ] || continue
          echo ${cfg.energyPerformancePreference} > "$f"
          applied=$((applied + 1))
        done
        echo "cpu-power-tuning: EPP ${cfg.energyPerformancePreference} applied to $applied CPU(s)"
      '';
    };

    boot.extraModprobeConfig = lib.mkIf (cfg.platform == "thinkpad") ''
      options thinkpad_acpi fan_control=1
    '';

    services.thinkfan = lib.mkIf (cfg.platform == "thinkpad") {
      enable = true;

      sensors = [
        {
          type = "hwmon";
          query = "/sys/devices/platform/coretemp.0/hwmon";
          indices = [ 1 ]; # temp1 is the package sensor, not a core
        }
      ];

      # One tpacpi interface drives both fans.
      fans = [
        {
          type = "tpacpi";
          query = "/proc/acpi/ibm/fan";
        }
      ];

      # https://github.com/vmatare/thinkfan/blob/master/examples/thinkfan.yaml
      # [ level low high ]: level 0 = fan off, 7 = max, then "level full-speed", the unregulated maximum.
      levels =
        lib.genList (level: [
          level
          (if level == 0 then 0 else fanOffUntil - bandDegrees + stepDegrees * level)
          (fanOffUntil + stepDegrees * level)
        ]) 8
        ++ [
          [
            "level full-speed"
            fullSpeedFrom
            noUpperBound
          ]
        ];
    };

    boot.kernelModules = lib.mkIf (cfg.platform == "thinkpad") [ "thinkpad_acpi" ];
  };
}
