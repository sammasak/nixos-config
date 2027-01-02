{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  # each device OpenRGB 1.0 detects on asus, by a part of its name (-d takes every device whose name contains it, so
  # one entry covers both DIMMs; indices move between boots) and a mode of its controller's that takes a fixed colour
  rgbDevices = [
    {
      device = "ASUS TUF GAMING B460M-PLUS";
      mode = "Static";
    }
    # Custom, not Direct: Direct exists only from DIMM protocol 4; Custom is saved in the DIMM, so it boots dark too
    {
      device = "Corsair Vengeance RGB Pro DDR4";
      mode = "Custom";
    }
    {
      device = "Gigabyte GeForce RTX 3070 Gaming OC LHR V3";
      mode = "Direct";
    }
    # Direct is its only mode; OpenRGB's exit returns it to its stored hardware effect, which only its own power-off ends
    {
      device = "Corsair Commander Core";
      mode = "Direct";
      note = ", until openrgb exits: back to its hardware effect then";
    }
  ];
  # One openrgb run for every device. A name it cannot find aborts the run before anything is set, so that device is
  # dropped and the rest run again: one more detection per absent device, never one per device. Any other failure
  # is not retried. Each device gets a line saying what was set, or the error, and any failure exits 1.
  rgbOff = pkgs.writeShellScript "rgb-off" ''
    declare -A note=(${
      lib.concatMapStrings (
        d: lib.optionalString (d ? note) " [${lib.escapeShellArg d.device}]=${lib.escapeShellArg d.note}"
      ) rgbDevices
    } )
    log=$STATE_DIRECTORY/openrgb.log
    for ((i = 1; i <= $#; i += 6)); do
      g=("''${@:i:6}")
      if [ "''${#g[@]}" -ne 6 ] || [ "''${g[0]}" != -d ] || [ "''${g[2]}" != --mode ] || [ "''${g[4]}" != --color ]; then
        echo "rgb-off: arguments are not -d NAME --mode MODE --color RRGGBB groups: $*"
        exit 2
      fi
    done
    status=0
    while [ $# -gt 0 ]; do
      openrgb --noautoconnect "$@" 2>&1 | tee "$log"
      rc=''${PIPESTATUS[0]}
      [ "$rc" -eq 0 ] && break
      missing=$(sed -n 's/^Error: Cannot find device "\(.*\)"$/\1/p' "$log")
      rest=()
      for ((i = 1; i <= $#; i += 6)); do
        g=("''${@:i:6}")
        if [ -n "$missing" ] && [ "''${g[1]}" = "$missing" ]; then
          echo "rgb-off: ''${g[1]}: not found, openrgb exited $rc; setting the other devices again"
          status=1
        else
          rest+=("''${g[@]}")
        fi
      done
      if [ "''${#rest[@]}" -eq $# ]; then
        for ((i = 2; i <= $#; i += 6)); do echo "rgb-off: ''${!i}: not set, openrgb exited $rc"; done
        exit 1
      fi
      set -- "''${rest[@]}"
    done
    while [ $# -gt 0 ]; do
      if err=$(grep '^Error:' "$log" | grep -iF -- "$2"); then
        echo "rgb-off: $2: mode $4 refused: $err"
        status=1
      else
        echo "rgb-off: $2: set mode $4, color $6''${note[$2]-}"
      fi
      shift 6
    done
    exit "$status"
  '';
in
{
  imports = [
    ./hardware-configuration.nix
    ../../modules/hardware/windows-dual-boot.nix
    ../../modules/homelab/fleet-status.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/artex-scope.nix
    ../../modules/homelab/artex-eligible.nix
    ../../modules/homelab/paddock.nix
    ../../modules/homelab/artex.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/herdr-metrics.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
  ];

  homelab.journalCollector.enable = true;

  # Picked in the boot menu for an evening of game streaming; the default boot stays the headless inference host.
  specialisation.gaming.configuration = {
    imports = [ ../../modules/specialisations/gaming.nix ];
    sam.gaming.streaming = true;
    # mkForce: games get the GPU and the 18 GiB of RAM Paddock pins
    homelab.paddock.enable = lib.mkForce false;
    homelab.artex.enable = lib.mkForce false;
    systemd.services.nvidia-power-limit.wantedBy = lib.mkForce [ ];
  };
  # grub-reboot: the only way into that entry on a host with no keyboard
  environment.systemPackages = [ pkgs.grub2_efi ];

  # 32 GB RAM, the host's own use not yet measured (msi's 2.8G assumed); two slots, and with Paddock on
  # the pool gets what its pinned experts leave (the RAM assertion below).
  services.devEnvironments = {
    prefix = "asus";
    pool.memory = if config.homelab.paddock.enable then "4G" else "20G";
    instances = lib.genAttrs (map (n: "dev${toString n}") (lib.range 1 config.sam.workers.slots)) (_: {
      memory.max = if config.homelab.paddock.enable then "2G" else "16G";
    });
    hostEgress = [ "anthropic" ];
    # Agent work goes to acer and msi first: this host carries Paddock and the heavier loads.
  };

  sam = {
    profile = {
      username = "lukas";
      hostname = "asus-b460m";
      nativeOtel = true;
    };
    hardware.windowsDualBoot.enable = true;
    workers.slots = 2;
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "nixos-config"
      ".cache/wt"
    ];
  };

  # Headless RTX 3070 (GA104, Ampere): videoDrivers only selects the driver, X stays off. The open modules are
  # NVIDIA's recommendation from Turing on; the console moves from nouveau to nvidia-drm's framebuffer.
  services.xserver.videoDrivers = [ "nvidia" ];
  # libcuda.so.1 reaches Paddock only via /run/opengl-driver/lib (modules/homelab/paddock.nix)
  hardware.graphics.enable = true;
  hardware.nvidia = {
    open = true;
    package = config.boot.kernelPackages.nvidiaPackages.stable;
    nvidiaSettings = false;
    # headless with no client between model loads: without it the driver may drop the GPU's state, power limit
    # included, until the next load
    nvidiaPersistenced = true;
    moduleParams.nvidia.NVreg_RestrictProfilingToAdminUsers = 0;
  };
  # mkForce: nixpkgs' unit names /var/run, which systemd-verify (modules/core/systemd-verify.nix) rejects as legacy;
  # /var/run links to /run, so the daemon still writes the same file
  systemd.services.nvidia-persistenced.serviceConfig.PIDFile =
    lib.mkForce "/run/nvidia-persistenced/nvidia-persistenced.pid";

  # The B460 xHCI controller (00:14.0) boots the board again about 5 s after a poweroff unless xhci_hcd is unbound
  # first: unbound, it stayed off 90 s until Wake-on-LAN woke it; ACPI/USB wakeups off or e1000e or snd_hda_intel
  # unbound still bounced (BIOS 1601, kernel 7.2.10). Revisit if a BIOS or kernel update stops the bounce.
  # systemd-shutdown runs this last, after the unmounts, with "poweroff", "reboot", "halt" or "kexec".
  systemd.shutdown.asus-xhci-unbind = pkgs.writeShellScript "asus-xhci-unbind" ''
    [ "$1" = poweroff ] || exit 0
    if [ -e /sys/bus/pci/drivers/xhci_hcd/0000:00:14.0 ]; then
      echo 0000:00:14.0 > /sys/bus/pci/drivers/xhci_hcd/unbind 2>/dev/null
    fi
    exit 0
  '';

  # In S5 the board's Aura controller keeps +5VSB and its last colour, so the lights stay on once asus stays off
  # (the xhci unbind above is what lets it). Ordered After nvidia-persistenced, so the stop runs while the GPU's I2C
  # bus is still up; bounded and non-fatal so it never holds the poweroff. Revisit if the lights still stay on: set
  # the BIOS "LED lighting" soft-off option to off instead.
  # A mode a device lacks is not skipped: OpenRGB 1.0 prints an error and applies the device's first mode instead.
  hardware.i2c.enable = true;
  services.udev.packages = [ pkgs.openrgb ];
  systemd.services.rgb-off = {
    description = "Lights off before poweroff";
    wantedBy = [ "multi-user.target" ];
    after = [ "nvidia-persistenced.service" ];
    path = [ pkgs.openrgb ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${pkgs.coreutils}/bin/true";
      ExecStop = "-${rgbOff} ${
        utils.escapeSystemdExecArgs (
          lib.concatMap (d: [
            "-d"
            d.device
            "--mode"
            d.mode
            "--color"
            "000000"
          ]) rgbDevices
        )
      }";
      TimeoutStopSec = 20;
      StateDirectory = "rgb-off";
      Environment = "HOME=/var/lib/rgb-off";
    };
  };

  # the sweep's knee (qwen2.5-coder 7b, steady load): 75.6 tok/s at 60 C and 70 % fan, against 81.5 at 270 W, 85 C, 100 %
  systemd.services.nvidia-power-limit = {
    description = "Cap the GPU's board power before Paddock starts";
    wantedBy = [
      "paddock.service"
      "multi-user.target"
    ];
    before = [ "paddock.service" ];
    after = [
      "systemd-modules-load.service"
      "nvidia-persistenced.service"
    ];
    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "30s";
      ExecStart = "${lib.getBin config.hardware.nvidia.package}/bin/nvidia-smi -pl 130";
    };
  };
  homelab.paddock.enable = true;
  homelab.artex.enable = true;
  systemd.slices.user.sliceConfig = lib.mkIf config.homelab.paddock.enable {
    MemoryHigh = 1879048192;
    MemoryMax = 2147483648;
    MemorySwapMax = 536870912;
  };
  assertions = [
    {
      # Paddock's 19.8 GiB of experts and up to 2.5 GiB of K/V pinned cannot be reclaimed or swapped; 3G is the
      # host's own and the on-host deploy builds, 2G of it user.slice's cap. MemTotal is 31.26 GiB, and the workers' slice exists only with an instance
      assertion =
        !config.homelab.paddock.enable
        ||
          23
          + 1
          + config.systemd.slices.user.sliceConfig.MemoryMax / 1073741824
          + (if config.homelab.artex.enable then 1 else 0)
          + (
            if config.services.devEnvironments.instances == { } then
              0
            else
              config.services.devEnvironments.pool.memory / 1073741824
          ) <= 31;
      message = "hosts/asus-b460m: with homelab.paddock on, its 23G pinned, ARTEX's 1G (homelab.artex), the workers' pool.memory while it has instances, user.slice's MemoryMax and 1G for the host exceed the 31 GiB of RAM; an OOM would take Paddock.";
    }
  ];
}
