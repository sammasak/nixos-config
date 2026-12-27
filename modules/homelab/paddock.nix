# Paddock (sammasak/paddock, the asus/ssd-expert-backing serving branch) as a system service: one GGUF on the GPU
# with its MoE experts pinned in host RAM, an OpenAI-style API on the node address. No API key: the bind is
# non-loopback, so Paddock would mint one, and the firewall admits only sam.fleet.listeners.paddock-asus's callers
# (acer's gateway). The serving recipe: docs/ssd-expert-backing-progress.md on that branch.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.paddock;
  arms = import ./paddock-arms.nix;
  stable = {
    name = "stable";
    inherit (cfg)
      model
      modelSource
      sha256
      contextLength
      ;
  };
  served = if cfg.experiment == null then stable else cfg.experiment;
  servedStem = arms.stem served;
  listener = config.sam.fleet.listeners.paddock-asus;
  host = config.networking.hostName;
  # power-schedule.nix's unit: the scheduled poweroff starts it, and Paddock stops first
  shutdown = "${lib.head (lib.splitString "-" host)}-scheduled-shutdown.service";
  inherit (config.sam.profile) username;
  shards =
    path:
    let
      split = builtins.match "(.*)-00001-of-([0-9]{5})\\.gguf" path;
    in
    if split == null then
      [ path ]
    else
      lib.genList (i: "${lib.head split}-${lib.fixedWidthNumber 5 (i + 1)}-of-${lib.last split}.gguf") (
        lib.toIntBase10 (lib.last split)
      );
  models = shards served.model;
  sources = if served.modelSource == null then map (_: "") models else shards served.modelSource;
  # paddock-verify runs it as root: a hardlink, never a copy, so a source on another filesystem fails here instead
  # of filling the disk; each shard's sha256 is read once per verify run, never on a Paddock restart.
  stage = pkgs.writeShellScript "paddock-stage" ''
    set -eu
    PATH=${lib.makeBinPath [ pkgs.coreutils ]}
    verify() {
      got=$(sha256sum "$1" | cut -d' ' -f1)
      if [ "$got" != "$2" ]; then
        echo "paddock: $1 has sha256 $got, not $2 (modules/homelab/paddock-arms.nix); not serving it" >&2
        exit 1
      fi
    }
    stage() {
      model=$1 source=$2 sum=$3
      if [ -e "$model" ]; then
        verify "$model" "$sum"
      else
        if [ -z "$source" ] || [ ! -f "$source" ]; then
          echo "paddock: $model is missing and its modelSource ('$source') is not a file; stage the GGUF" >&2
          exit 1
        fi
        verify "$source" "$sum"
        ln "$source" "$model" || {
          echo "paddock: cannot hardlink $source to $model (another filesystem?); not copying it" >&2
          exit 1
        }
      fi
      chmod a+r "$model"
    }
    ${lib.concatStrings (
      lib.imap0 (i: model: ''
        stage ${lib.escapeShellArg model} ${lib.escapeShellArg (lib.elemAt sources i)} ${lib.escapeShellArg (lib.elemAt served.sha256 i)}
      '') models
    )}
  '';
  settings = (pkgs.formats.toml { }).generate "paddock.toml" {
    host = config.sam.fleet.hosts.${host}.address;
    inherit (listener) port;
    inherit (served) model;
    max_ctx = served.contextLength;
    max_batch = cfg.maxBatch;
    no_auth = true;
    vram_budget = 7500;
    prefill_chunk_rows = 1024;
    spec = "off";
    moe_offload = {
      enabled = true;
      slot_cache = true;
      vram_gb = 0.85;
    };
    # K/V pool in pinned host RAM, 2.18 GiB at max_ctx 131072; the runner refuses it past MemoryMax less 3 GiB
    kv_offload = {
      enabled = true;
      ram_gb = 2.5;
    };
  };
in
{
  options.homelab.paddock = {
    enable = lib.mkEnableOption "Paddock serving one model to acer's gateway (sam.fleet.listeners.paddock-asus)";
    model = lib.mkOption {
      type = lib.types.str;
      default = arms.stable.model;
      description = "The stable GGUF Paddock serves while `experiment` is null, a split one by its first shard; its file stem is the model id /v1/models reports.";
    };
    modelSource = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = arms.stable.modelSource;
      description = "A GGUF on the same filesystem that the service's pre-start hardlinks to `model` while `model` is missing (nothing downloads it); split as `model` is, each shard to its own.";
    };
    sha256 = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[0-9a-f]{64}");
      default = arms.stable.sha256;
      description = "The sha256 of each shard of `model`, in shard order; the pre-start verifies each before it hardlinks or serves it and fails on a mismatch.";
    };
    experiment = lib.mkOption {
      type = lib.types.nullOr (
        lib.types.submodule {
          options = {
            name = lib.mkOption {
              type = lib.types.str;
              description = "The experiment arm's name.";
            };
            model = lib.mkOption {
              type = lib.types.str;
              description = "The experiment's GGUF, as `model`; its file stem becomes the gateway's model id, pi-nix's MODEL and an llm-bench model label.";
            };
            modelSource = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
              description = "As `modelSource`, for the experiment's GGUF.";
            };
            sha256 = lib.mkOption {
              type = lib.types.listOf (lib.types.strMatching "[0-9a-f]{64}");
              description = "As `sha256`, one per shard of the experiment's GGUF.";
            };
            contextLength = lib.mkOption {
              type = lib.types.ints.positive;
              default = cfg.contextLength;
              description = "The experiment's max_ctx; the stable `contextLength` when unset.";
            };
          };
        }
      );
      default = arms.experiment;
      description = "The A/B arm Paddock serves instead of the stable model (nixos-config#1483), or null for the stable one. Set it in modules/homelab/paddock-arms.nix, which acer's gateway, lenovo's pi-nix and llm-bench read too; asus asserts that its served stem is that file's.";
    };
    contextLength = lib.mkOption {
      type = lib.types.ints.positive;
      default = 131072;
      description = "max_ctx. 131072 with K/V in host RAM (kv_offload): recall 5/5, decode 9.7 to 12.75 tok/s, cold full prefill 806 s on asus; llm-gateway-asus.nix's context_window and Pi's `local` contextWindow (modules/programs/cli/pi/homelab-provider.nix) must equal it: this module asserts it on asus while homelab.paddock.enable is set, and checks.x86_64-linux.llm-gateway-asus proves seeded mismatches fail.";
    };
    maxBatch = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "max_batch: the sequences the runner decodes at once. llm-gateway-asus.nix's max_concurrency for asus-paddock must equal it: this module asserts it on asus while homelab.paddock.enable is set, and checks.x86_64-linux.llm-gateway-asus proves seeded mismatches fail.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd = {
      tmpfiles.rules = [ "d ${dirOf served.model} 0755 root root -" ];
      services = {
        paddock-verify = {
          description = "Stage Paddock's GGUF shards and verify their sha256 once, before Paddock starts";
          before = [ "paddock.service" ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = stage;
            TimeoutStartSec = "15min";
          };
        };

        paddock = {
          description = "Paddock: a MoE model on the GPU, experts pinned in RAM, for acer's gateway";
          wantedBy = [ "multi-user.target" ];
          wants = [ "network-online.target" ];
          requires = [ "paddock-verify.service" ];
          after = [
            "paddock-verify.service"
            "network-online.target"
            "nvidia-persistenced.service"
            "nvidia-power-limit.service"
          ];
          # stopped (SIGTERM drains the request in flight) before the poweroff starts, not raced by it
          conflicts = [ shutdown ];
          before = [ shutdown ];
          # retries a GPU busy up to ~6 min, then stays failed; experiments take the card per docs/adr/0092-paddock-gpu-owner.md
          unitConfig = {
            StartLimitIntervalSec = 600;
            StartLimitBurst = 5;
          };
          environment = {
            # cudarc dlopens libcuda.so by name; on NixOS only this directory has it
            LD_LIBRARY_PATH = "/run/opengl-driver/lib";
            RUST_LOG = "info";
            PADDOCK_DATA = "/var/lib/paddock";
            XDG_RUNTIME_DIR = "/run/paddock";
          };
          serviceConfig = {
            ExecStartPre = "+-${config.systemd.package}/bin/systemctl --user --machine=${username}@ stop paddock-serve.service";
            ExecStart = "${lib.getExe pkgs.paddockRunner} --config ${settings} --kernel-pack ${pkgs.paddockCudaSm86}/lib/paddock/pd-cuda-sm86.so";
            Restart = "on-failure";
            RestartSec = 90;
            # load 20 s, warm-up 2.3 s on asus
            TimeoutStartSec = "5min";
            TimeoutStopSec = "60s";
            DynamicUser = true;
            StateDirectory = "paddock";
            RuntimeDirectory = "paddock";
            WorkingDirectory = "/var/lib/paddock";
            # 19.8 GiB experts and up to 2.5 GiB K/V page-locked, then reclaimable GGUF page cache; asus's RAM assertion budgets the rest; the kernel OOM-kills it last
            MemoryMax = "26G";
            MemorySwapMax = 0;
            OOMScoreAdjust = -900;
            CPUQuota = "800%";
            # the sandbox nixpkgs gives a CUDA service, which runs CUDA on this host
            CapabilityBoundingSet = [ "" ];
            DeviceAllow = [
              "char-nvidiactl"
              "char-nvidia-caps"
              "char-nvidia-frontend"
              "char-nvidia-uvm"
            ];
            DevicePolicy = "closed";
            LockPersonality = true;
            NoNewPrivileges = true;
            PrivateDevices = false;
            PrivateTmp = true;
            PrivateUsers = true;
            ProcSubset = "all";
            ProtectClock = true;
            ProtectControlGroups = true;
            ProtectHome = true;
            ProtectHostname = true;
            ProtectKernelLogs = true;
            ProtectKernelModules = true;
            ProtectKernelTunables = true;
            ProtectProc = "invisible";
            ProtectSystem = "strict";
            RemoveIPC = true;
            RestrictNamespaces = true;
            RestrictRealtime = true;
            RestrictSUIDSGID = true;
            RestrictAddressFamilies = [
              "AF_INET"
              "AF_INET6"
              "AF_UNIX"
            ];
            SystemCallArchitectures = "native";
            SystemCallFilter = [
              "@system-service @resources"
              "~@privileged"
            ];
            UMask = "0077";
          };
        };

      };
    };

    assertions = [
      {
        assertion = lib.length served.sha256 == lib.length models;
        message = "modules/homelab/paddock.nix: the ${served.name} arm has ${toString (lib.length models)} GGUF shard(s) and ${toString (lib.length served.sha256)} sha256; give one per shard, in order.";
      }
      {
        assertion = servedStem == arms.served.stem;
        message = "modules/homelab/paddock.nix: asus serves ${servedStem}, but modules/homelab/paddock-arms.nix serves ${arms.served.stem}, which acer's gateway, lenovo's pi-nix and llm-bench read; set the arm in that file, not on asus alone.";
      }
      {
        assertion = lib.length models == lib.length sources;
        message = "modules/homelab/paddock.nix: homelab.paddock.model is ${toString (lib.length models)} GGUF file(s) and modelSource ${toString (lib.length sources)}; a shard with no source would never be staged.";
      }
      {
        assertion = config.hardware.graphics.enable;
        message = "modules/homelab/paddock.nix: set hardware.graphics.enable = true; Paddock loads libcuda.so from /run/opengl-driver/lib, which exists only with it.";
      }
      {
        assertion = listener.host == host;
        message = "modules/homelab/paddock.nix: sam.fleet.listeners.paddock-asus serves ${listener.host}, not ${host}; Paddock binds where its listener is.";
      }
      {
        assertion =
          !config.sam.powerSchedule.poweroff.enable
          || config.systemd.services ? ${lib.removeSuffix ".service" shutdown};
        message = "modules/homelab/paddock.nix: ${host} has no ${shutdown} (sam.fleet power window), so nothing stops Paddock before its poweroff.";
      }
      {
        assertion = lib.all (i: i == "lo") config.networking.firewall.trustedInterfaces;
        message = "modules/homelab/paddock.nix: a trusted interface bypasses the firewall and reaches Paddock, which serves with no key; trust only loopback.";
      }
    ]
    ++ (import ./llm-gateway-asus.nix { inherit lib; }).serving {
      inherit (cfg) maxBatch;
      inherit (served) contextLength;
      stem = servedStem;
      fragment = (import ./llm-gateway-asus.nix { inherit lib; }).settings {
        address = config.sam.fleet.hosts.asus-b460m.address;
        paddockPort = config.sam.fleet.listeners.paddock-asus.port;
        inherit (arms.served) stem;
      };
    };
  };
}
