# services.ollama for the llm-gateway, bound to the node address. The port is opened to no source, so the LAN is
# dropped unless sam.fleet has a listener for it (modules/core/fleet.nix). The host sets the models, the context and
# the MemoryMax that fits one loaded model.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.ollama;
  fw = config.networking.firewall;
  pins = config.homelab.ollama.modelDigests;
  # systemd's size syntax as MiB: bytes, or a K, M, G or T suffix
  mib =
    v:
    let
      s = toString v;
      n = suffix: lib.toInt (lib.removeSuffix suffix s);
    in
    if lib.hasSuffix "T" s then
      n "T" * 1048576
    else if lib.hasSuffix "G" s then
      n "G" * 1024
    else if lib.hasSuffix "M" s then
      n "M"
    else if lib.hasSuffix "K" s then
      n "K" / 1024
    else
      lib.toInt s / 1048576;
  pullPinned = pkgs.writeShellApplication {
    name = "ollama-pull-pinned";
    runtimeInputs = [
      cfg.package
      pkgs.curl
      pkgs.jq
    ];
    text = builtins.readFile ./ollama-pull-pinned.sh;
  };
in
{
  options = {
    homelab = {
      ollama = {
        cudaRuntime = lib.mkOption {
          type = lib.types.nullOr lib.types.package;
          readOnly = true;
          default = lib.findFirst (p: lib.getName p == "cuda_cudart") null cfg.package.buildInputs;
          description = "The cuda_cudart services.ollama.package links, null for a build without CUDA. A host that installs a CUDA build should fail when this is null: nixpkgs renaming the package would otherwise make the graphics assertion vacuous.";
        };
        gpuPowerLimit = lib.mkOption {
          type = lib.types.nullOr lib.types.ints.positive;
          default = null;
          description = "Board power cap in watts that nvidia-smi -pl sets before every Ollama start; null leaves the driver default. The host asserts its card's range (nvidia-smi --query-gpu=power.min_limit,power.max_limit).";
        };
        parallelRequests = lib.mkOption {
          type = lib.types.enum [
            1
            2
          ];
          default = 1;
          description = "Parallel requests for a single resident model. Two is an opt-in capacity experiment, not a fit or quality claim; verify actual context, VRAM headroom and latency before retaining it.";
        };
        promptCacheMiB = lib.mkOption {
          type = lib.types.ints.positive;
          default = 1024;
          description = "MiB of host RAM the runner (llama-server) may keep for finished prompts, its prompt cache (LLAMA_ARG_CACHE_RAM). Unset it is 8192, the whole MemoryMax on msi and asus and twice acer's, so about 100 distinct 4K prompts get the runner OOM-killed. At most half of ollama.service's MemoryMax.";
        };
        modelDigests = lib.mkOption {
          type = lib.types.attrsOf (lib.types.strMatching "[0-9a-f]{64}");
          default = { };
          description = "Pins each services.ollama.loadModels tag to its registry manifest sha256 (the digest /api/tags reports). With any pin set, the loader leaves a tag already at its pin unpulled, and when the registry serves another digest it removes the tag and fails.";
        };
      };
    };
  };

  config = lib.mkIf cfg.enable {
    services.ollama = {
      host = config.sam.fleet.hosts.${config.sam.profile.hostname}.address;
      environmentVariables = {
        # One resident model; parallel requests default to one until an explicit capacity trial.
        OLLAMA_MAX_LOADED_MODELS = "1";
        OLLAMA_NUM_PARALLEL = toString config.homelab.ollama.parallelRequests;
        OLLAMA_FLASH_ATTENTION = "1";
        OLLAMA_KV_CACHE_TYPE = "q8_0";
        OLLAMA_KEEP_ALIVE = "5m";
        # read by the runner Ollama spawns (llama-server --cache-ram), which inherits this environment
        LLAMA_ARG_CACHE_RAM = toString config.homelab.ollama.promptCacheMiB;
      };
    };
    systemd = {
      services = {
        # The bind needs the node address: wait for it at boot, then keep retrying if it comes later
        # (acer's is on Wi-Fi). No start limit: the model loader's restarts start this unit at once,
        # past RestartSec, so three failed binds would otherwise leave it failed for good.
        ollama = {
          wants = [ "network-online.target" ];
          after = [ "network-online.target" ];
          unitConfig.StartLimitIntervalSec = 0;
          # an OOM takes Ollama before any worker
          serviceConfig = {
            Restart = "on-failure";
            RestartSec = 5;
            MemorySwapMax = 0;
            OOMScoreAdjust = 1000;
          };
        };
        # Wanted, not required, and ordered before Ollama: a failed cap leaves the host degraded but Ollama starts at
        # the driver default. No RemainAfterExit, so each Ollama (re)start applies it again; multi-user.target makes a
        # switch that adds it run it at once, without restarting Ollama.
        nvidia-power-limit = lib.mkIf (config.homelab.ollama.gpuPowerLimit != null) {
          description = "Cap the GPU's board power before Ollama starts";
          wantedBy = [
            "ollama.service"
            "multi-user.target"
          ];
          before = [ "ollama.service" ];
          after = [
            "systemd-modules-load.service"
          ]
          ++ lib.optional config.hardware.nvidia.nvidiaPersistenced "nvidia-persistenced.service";
          serviceConfig = {
            Type = "oneshot";
            # a oneshot has no start timeout by default: nvidia-smi hanging on a wedged GPU would hold Ollama's start,
            # and a switch, forever; this turns the hang into the failed-unit case above
            TimeoutStartSec = "30s";
            ExecStart = "${lib.getBin config.hardware.nvidia.package}/bin/nvidia-smi -pl ${toString config.homelab.ollama.gpuPowerLimit}";
          };
        };
        # A tag already at its pin is never pulled again, so a moved upstream tag cannot replace it. Exit 3 is a moved
        # tag, removed again: no restart, the unit stays failed and the host degraded until the pin is reviewed.
        ollama-model-loader = lib.mkIf (pins != { }) {
          script = lib.mkForce "exec ${lib.getExe pullPinned} ${
            lib.escapeShellArgs (lib.mapAttrsToList (name: digest: "${name} ${digest}") pins)
          }";
          serviceConfig.RestartPreventExitStatus = 3;
        };
      };
    };

    assertions = [
      {
        assertion = pins == { } || lib.sort lib.lessThan cfg.loadModels == lib.attrNames pins;
        message = "modules/homelab/ollama-host.nix: with homelab.ollama.modelDigests set, pin every services.ollama.loadModels tag and nothing else; unpinned: ${toString (lib.subtractLists (lib.attrNames pins) cfg.loadModels)}, not loaded: ${toString (lib.subtractLists cfg.loadModels (lib.attrNames pins))}.";
      }
      {
        assertion = lib.all (i: i == "lo") fw.trustedInterfaces;
        message = "modules/homelab/ollama-host.nix: a trusted interface bypasses the firewall and reaches Ollama; trust only loopback, not ${toString (lib.remove "lo" fw.trustedInterfaces)}.";
      }
      {
        # libggml-cuda.so loads libcuda.so.1 from /run/opengl-driver/lib alone; without it Ollama serves on the CPU
        assertion = config.homelab.ollama.cudaRuntime == null || config.hardware.graphics.enable;
        message = "modules/homelab/ollama-host.nix: ${cfg.package.name} is a CUDA build; set hardware.graphics.enable = true, or Ollama finds no libcuda.so.1 and silently runs on the CPU.";
      }
      {
        assertion = config.systemd.services.ollama.serviceConfig ? MemoryMax;
        message = "modules/homelab/ollama-host.nix: set systemd.services.ollama.serviceConfig.MemoryMax to what one loaded model needs.";
      }
      {
        # the other half is the model's host memory and the runner's own (about 0.5 GiB anonymous on asus)
        assertion =
          !(config.systemd.services.ollama.serviceConfig ? MemoryMax)
          ||
            config.homelab.ollama.promptCacheMiB * 2
            <= mib config.systemd.services.ollama.serviceConfig.MemoryMax;
        message = "modules/homelab/ollama-host.nix: homelab.ollama.promptCacheMiB ${toString config.homelab.ollama.promptCacheMiB} is above half of ollama.service's MemoryMax ${
          toString (config.systemd.services.ollama.serviceConfig.MemoryMax or "")
        }; the runner's prompt cache would reach the cap and get it OOM-killed.";
      }
    ];
  };
}
