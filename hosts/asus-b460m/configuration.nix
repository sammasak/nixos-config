{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  ollama = config.services.ollama;
  # Ollama's callers (sam.fleet.listeners.ollama-asus), as the firewall check below reads them
  acers = lib.concatMap (
    h: [ config.sam.fleet.hosts.${h}.address ] ++ config.sam.fleet.hosts.${h}.extraAddresses
  ) config.sam.fleet.listeners.ollama-asus.from;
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
  driver = config.hardware.nvidia.package.version;
  # the CUDA runtime the ollama build links, not the default cudaPackages set
  cuda =
    (
      if config.homelab.ollama.cudaRuntime == null then
        throw "hosts/asus-b460m: homelab.ollama.cudaRuntime finds no cuda_cudart in ollama's buildInputs; fix its predicate in ollama-host.nix"
      else
        config.homelab.ollama.cudaRuntime
    ).version;
  # what activation links /run/opengl-driver to; absent without hardware.graphics, and the check then fails
  driversEnv =
    config.systemd.tmpfiles.settings.graphics-driver."/run/opengl-driver"."L+".argument
      or "/nonexistent";
  # NVIDIA's minimum Linux driver per CUDA major (CUDA Toolkit release notes, table 3)
  minDriver = {
    "12" = "525.60.13";
    "13" = "580.65.06";
  };
  # the iptables backend's script; the workers module requires iptables on asus
  firewallStart = lib.head (
    lib.splitString " " (lib.removePrefix "@" config.systemd.services.firewall.serviceConfig.ExecStart)
  );
in
{
  imports = [
    ./hardware-configuration.nix
    ../../modules/hardware/windows-dual-boot.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/ollama-host.nix
    ../../modules/homelab/paddock.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
    ./exec-pool.nix
    {
      options.homelab.ollama.toolModel.enable =
        lib.mkEnableOption "qwen3.5:4b, the model acer's gateway routes tool loops to (modules/homelab/llm-gateway-asus.toml)";
    }
  ];

  homelab.journalCollector.enable = true;

  # Picked in the boot menu for an evening of game streaming; the default boot stays the headless inference host.
  specialisation.gaming.configuration = {
    imports = [ ../../modules/specialisations/gaming.nix ];
    sam.gaming.streaming = true;
    # mkForce: games get the GPU and the 18 GiB of RAM Paddock pins
    homelab.paddock.enable = lib.mkForce false;
    homelab.execPool = {
      enable = lib.mkForce false;
      roles = lib.mkForce [ ];
    };
    networking.firewall.extraCommands =
      let
        inherit (config.sam.fleet) hosts listeners;
        refuse =
          name:
          let
            l = listeners.${name};
            rule = "OUTPUT -d ${hosts.${l.host}.address} -p ${l.proto} --dport ${toString l.port} -m owner ! --uid-owner 0 -j REJECT";
          in
          "iptables -w -D ${rule} 2>/dev/null || true\niptables -w -A ${rule}\n";
      in
      lib.concatMapStrings refuse [
        "gateway-api"
        "exec-pool-db"
        "github-egress"
      ];
  };
  # grub-reboot: the only way into that entry on a host with no keyboard
  environment.systemPackages = [ pkgs.grub2_efi ];

  # 32 GB RAM, the host's own use not yet measured (msi's 2.8G assumed); every instance is retired, and with Paddock on
  # the pool gets what its pinned experts and Ollama leave (the RAM assertion below). No ghHostsFile until lukas has a
  # gh login here.
  services.devEnvironments = {
    prefix = "asus";
    pool.memory = if config.homelab.paddock.enable then "4G" else "20G";
    # Agent work goes to acer and msi first: this host carries ollama and the heavier loads.
    retired = [
      "a624"
      "s138"
      "s130"
    ];
  };

  sam = {
    buildBudget = {
      ollamaMiB = if config.homelab.paddock.enable then 6144 else 8192;
      reservedMiB = if config.homelab.paddock.enable then 19456 else 0;
    };
    profile = {
      username = "lukas";
      hostname = "asus-b460m";
      nativeOtel = true;
    };
    hardware.windowsDualBoot.enable = true;
    workers = {
      piGatewayKey = "llm_gateway_pi_lane_key";
      piGatewayKeyFile = ../../secrets/claude/llm-gateway-pi-lane.yaml;
    };
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "nixos-config"
      ".cache/wt"
    ];
  };

  # Headless RTX 3070 (GA104, Ampere): videoDrivers only selects the driver, X stays off. The open modules are
  # NVIDIA's recommendation from Turing on; the console moves from nouveau to nvidia-drm's framebuffer.
  services.xserver.videoDrivers = [ "nvidia" ];
  # libcuda.so.1 reaches ollama-cuda only via /run/opengl-driver/lib; without it Ollama silently runs on the CPU
  hardware.graphics.enable = true;
  hardware.nvidia = {
    open = true;
    package = config.boot.kernelPackages.nvidiaPackages.stable;
    nvidiaSettings = false;
    # headless with no client between model loads: without it the driver may drop the GPU's state, power limit
    # included, until the next load
    nvidiaPersistenced = true;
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

  services.ollama = {
    enable = true;
    inherit (config.sam.fleet.listeners.ollama-asus) port;
    # GA104 is sm_86: the default ten architectures cost a far longer build for the same runner
    package = pkgs.ollama-cuda.override { cudaArches = [ "sm_86" ]; };
    loadModels = builtins.attrNames config.homelab.ollama.modelDigests;
    # what /v1 clients (pi, llm-bench capacity) get: /v1 drops a request's num_ctx. The G1 bench sets options.num_ctx
    # on every request, so this default never reaches it. At 32K each pinned tag stays fully on the GPU, also right
    # after a swap: qwen 5499 MiB, gemma4:e4b 4609, of the 7833 the driver leaves usable (8192 less 359 reserved).
    environmentVariables.OLLAMA_CONTEXT_LENGTH = "32768";
  };
  # the sweep's knee (qwen2.5-coder 7b, steady load): 75.6 tok/s at 60 C and 70 % fan, against 81.5 at 270 W, 85 C, 100 %
  homelab.ollama.gpuPowerLimit = 130;
  # registry.ollama.ai manifest sha256 per tag, as /api/tags reports it
  homelab.ollama.modelDigests = {
    "qwen2.5-coder:7b-instruct-q4_K_M" =
      "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364";
    "gemma4:e4b-it-qat" = "ee665637121887cf3befff38abbb1be4ee117c7db867d97a67e29049ecd7e15f";
    "gemma4:e2b-it-qat" = "07ea59a474013479c8b6b802bef095c40e964a1d776ba02f264c0e30e1aede0c";
  }
  # off until a deploy of asus is allowed: turning it on moves the toplevel, and a deploy kills the workers' shells
  // lib.optionalAttrs config.homelab.ollama.toolModel.enable {
    "qwen3.5:4b" = "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04";
  };
  # Qwen3.6-35B-A3B UD-Q4_K_XL, 20.8 GiB, sha256 707a55a8a4397ecde44de0c499d3e68c1ad1d240d1da65826b4949d1043f4450,
  # hardlinked to homelab.paddock.model by its pre-start; it takes the GPU, and Ollama serves on the CPU while it is on
  homelab.paddock.enable = true;
  homelab.paddock.modelSource = "/home/lukas/paddock-runs/models/Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf";
  # Host RAM only: the weights sit in VRAM, and cgroups neither cap nor reserve it. 8G holds gemma4:e4b's 6.1G
  # if it falls back to the CPU; CPUQuota keeps such a fallback off the workers' cores. With Paddock on Ollama runs
  # on the CPU: 6G holds qwen3.5:4b's 3.3G, its 32K KV cache and the runner.
  systemd.services.ollama.serviceConfig = {
    MemoryMax = if config.homelab.paddock.enable then "6G" else "8G";
    CPUQuota = "800%";
  };
  assertions = [
    {
      assertion = !config.homelab.execPool.enable || config.homelab.execPool.agents == [ "pi" ];
      message = "hosts/asus-b460m: its full pool slots offer only pi, the lane Paddock serves (#1210); they offer ${builtins.toJSON config.homelab.execPool.agents}.";
    }
    {
      assertion =
        !config.homelab.execPool.enable
        || (
          config.homelab.execPool.light.slots == 1
          && config.homelab.execPool.light.reservedFor == "paddock"
          && config.homelab.execPool.light.agents != null
          && !lib.elem "pi" config.homelab.execPool.light.agents
        );
      message = "hosts/asus-b460m: its pool keeps one light slot reserved for sammasak/paddock work (#1215), offering hosted agents only, so Paddock never queues behind Pi and Pi never takes that slot.";
    }
    {
      assertion = !config.homelab.execPool.enable || !config.homelab.execPool.modelless;
      message = "hosts/asus-b460m: its pool slots claim no model-less task (homelab.execPool.modelless): builds and checks go to msi (#1215), and the Pi lane's one slot stays the lane's.";
    }
    {
      assertion =
        !config.homelab.paddock.enable
        ||
          lib.all
            (l: lib.elem "asus-b460m" config.sam.fleet.listeners.${l}.from == config.homelab.execPool.enable)
            [
              "github-egress"
              "exec-pool-db"
              "gateway-api"
            ];
      message = "hosts/asus-b460m: acer admits asus to github-egress, exec-pool-db and gateway-api (modules/core/fleet.nix, read from exec-pool.nix) exactly while its pool is on; set homelab.execPool.enable only in hosts/asus-b460m/exec-pool.nix.";
    }
    {
      assertion = !config.homelab.execPool.enable || config.homelab.paddock.enable;
      message = "hosts/asus-b460m: the pool runner is on while Paddock is off (the gaming boot); turn it off with Paddock.";
    }
    {
      assertion =
        !config.homelab.execPool.enable
        ||
          config.homelab.execPool.slots - config.homelab.execPool.light.slots
          <= config.homelab.paddock.maxBatch or 1;
      message = "hosts/asus-b460m: ${
        toString (config.homelab.execPool.slots - config.homelab.execPool.light.slots)
      } Pi slots exceed Paddock's batch of ${
        toString (config.homelab.paddock.maxBatch or 1)
      }; each slot's Pi needs a sequence of its own.";
    }
    {
      # Paddock's 18.7 GiB pinned and anonymous cannot be reclaimed or swapped (its cap above that is GGUF page
      # cache); 3G is the host's own and the on-host deploy builds
      assertion =
        !config.homelab.paddock.enable
        ||
          19
          + lib.toInt (lib.removeSuffix "G" config.systemd.services.ollama.serviceConfig.MemoryMax)
          + 3
          + config.services.devEnvironments.pool.memory / 1073741824 <= 32;
      message = "hosts/asus-b460m: with homelab.paddock on, its 19G pinned, Ollama's MemoryMax, the workers' pool.memory and 3G for the host exceed the 32 GiB of RAM; an OOM would take Paddock.";
    }
    {
      # the RTX 3070's power.min_limit and power.max_limit; nvidia-smi -pl refuses anything outside them
      assertion =
        config.homelab.ollama.gpuPowerLimit == null
        || (config.homelab.ollama.gpuPowerLimit >= 100 && config.homelab.ollama.gpuPowerLimit <= 270);
      message = "hosts/asus-b460m: homelab.ollama.gpuPowerLimit is ${toString config.homelab.ollama.gpuPowerLimit} W; the RTX 3070 takes 100 to 270 W.";
    }
    {
      assertion =
        minDriver ? ${lib.versions.major cuda}
        && lib.versionAtLeast driver minDriver.${lib.versions.major cuda};
      message = "hosts/asus-b460m: CUDA ${cuda} needs NVIDIA driver ${
        minDriver.${lib.versions.major cuda} or "(unlisted major)"
      } or later, the package is ${driver}.";
    }
    {
      assertion =
        ollama.environmentVariables.OLLAMA_MAX_LOADED_MODELS == "1"
        &&
          ollama.environmentVariables.OLLAMA_NUM_PARALLEL == toString config.homelab.ollama.parallelRequests;
      message = "hosts/asus-b460m: keep one resident model and set request slots through homelab.ollama.parallelRequests (default 1; opt-in trial 2). VRAM is not reserved or limited by cgroups.";
    }
    {
      # qwen2.5-coder's trained context: above it Ollama clamps to 32768 and silently drops the prompt's head; below
      # 4096 pi's own system prompt and tools (about 2.5K tokens) leave no room for a session
      assertion =
        lib.toInt ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH <= 32768
        && lib.toInt ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH >= 4096;
      message = "hosts/asus-b460m: OLLAMA_CONTEXT_LENGTH is ${ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH}; keep it from 4096 (pi's own prompt is about 2.5K tokens) to 32768 (qwen2.5-coder:7b's trained context, above which Ollama silently truncates).";
    }
  ];
  # The rendered firewall admits the Ollama port from acer and nothing else; the package carries the CUDA runner (a
  # CUDA build missing its toolkit silently ships the CPU runner only), whose RUNPATH holds /run/opengl-driver/lib,
  # and the env activation links there holds libcuda.so.1. It does not prove the sandboxed unit loads it and sees the
  # card: only "library=CUDA" in Ollama's journal after a switch and a restart does.
  system.checks = [
    (pkgs.runCommand "asus-ollama-gpu-check" { nativeBuildInputs = [ pkgs.binutils ]; } ''
      echo "proves: firewall rule, CUDA runner, its RUNPATH, libcuda in the drivers env; not proven: GPU discovery at runtime (journal library=CUDA)"
      rules=$(grep -- '--dport ${toString ollama.port} ' ${firewallStart})
      echo "$rules"
      [ "$(echo "$rules" | wc -l)" = ${toString (lib.length acers)} ]
      ${lib.concatMapStrings (a: ''
        echo "$rules" | grep -q -- '-s ${a} -p tcp --dport ${toString ollama.port} -j nixos-fw-accept'
      '') acers}
      ls ${ollama.package}/lib/ollama/*/libggml-cuda.so
      for so in ${ollama.package}/lib/ollama/*/libggml-cuda.so; do
        readelf -d "$so" | grep -E 'R(UN)?PATH' | grep -q '/run/opengl-driver/lib' \
          || { echo "$so: /run/opengl-driver/lib not in its RUNPATH"; exit 1; }
      done
      [ -e ${driversEnv}/lib/libcuda.so.1 ] \
        || { echo "${driversEnv}: no lib/libcuda.so.1, Ollama would run on the CPU"; exit 1; }
      touch $out
    '')
  ];
}
