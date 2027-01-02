# Imported applied, for hosts with sam.profile.pi (flake-modules/nixos-configurations.nix):
#   (import .../pi inputs.devenv-platform)
# No provider key reaches the host: the llm-gateway on acer holds them. Auth, upgrade,
# rollback: docs/pi.md.
devenvPlatform:
{
  config,
  lib,
  osConfig,
  pkgs,
  ...
}:
let
  inherit (config.sam.pi) gatewayUrl;
  hostGateway = lib.elem "gateway" (osConfig.services.devEnvironments.hostEgress or [ ]);
  # pi-ticket's quota check reads /status, which the gateway serves on its admin listener alone (the API answers 404)
  gatewayAdminUrl = osConfig.sam.fleet.listeners.gateway-admin.url;

  ticketLocal = pkgs.writers.writePython3Bin "pi-ticket-local" { doCheck = false; } (
    builtins.readFile "${devenvPlatform}/agents/pi/ticket/local_runner.py"
  );
  ticketFree = pkgs.writers.writePython3Bin "pi-ticket-free" { doCheck = false; } (
    builtins.readFile "${devenvPlatform}/agents/pi/ticket/free_runner.py"
  );
  ticketCommand =
    name: script:
    pkgs.runCommand name
      {
        nativeBuildInputs = [ pkgs.makeBinaryWrapper ];
        meta.mainProgram = name;
      }
      ''
        makeBinaryWrapper ${pkgs.python3}/bin/python3 "$out/bin/${name}" \
          --prefix PATH : ${
            lib.makeBinPath [
              pkgs.gh
              pkgs.git
              pkgs.openssh
            ]
          } \
          --set PYTHONTZPATH ${pkgs.tzdata}/share/zoneinfo \
          --set-default PI_OFFLOAD_LOKI_URL ${lib.escapeShellArg osConfig.sam.fleet.listeners.loki.url} \
          --add-flags "-B -s ${devenvPlatform}/agents/pi/ticket/${script}"
      '';
  ticketQueue = ticketCommand "pi-ticket-queue" "ticket_queue.py";
  ticketReview = ticketCommand "pi-ticket-review" "review_worker.py";
  inherit (config.sam.pi)
    pollRepos
    autonomousRepos
    freeRepos
    reviewRepos
    ;
  poll = pollRepos != [ ];
  pollSchedule = [
    "Mon..Fri *-*-* 08:30,45:00 Europe/Stockholm"
    "Mon..Fri *-*-* 09..17:00/15:00 Europe/Stockholm"
  ];
  ticketTimer = name: description: schedule: argv: {
    timers.${name} = {
      Unit.Description = description;
      Timer.OnCalendar = schedule;
      Install.WantedBy = [ "timers.target" ];
    };
    services.${name} = {
      Unit.Description = description;
      Service = {
        Type = "oneshot";
        EnvironmentFile = "%h/.config/pi-ticket/poll.env";
        Environment = "PATH=/run/wrappers/bin:/etc/profiles/per-user/%u/bin:/run/current-system/sw/bin";
        ExecStart = lib.escapeShellArgs argv;
        SuccessExitStatus = "75";
        TimeoutStartSec = "3h";
        UMask = "0077";
      };
    };
  };

  piSettings = import ./settings.nix { inherit lib; };

  # Seeded only when missing.
  defaultSettings = builtins.toJSON {
    # Free-tier 429s carry ~10-60s resets; the 2s default base gives up first.
    retry = {
      maxRetries = 5;
      baseDelayMs = 5000;
    };
  };

  # Re-applied on every activation: the llm-gateway on acer is the default
  # path (sammasak/llm-gateway#8); router/free stays selectable as the fallback.
  pinnedSettings = builtins.toJSON {
    defaultProvider = "homelab";
    defaultModel = "auto";
    enabledModels = [
      "homelab/auto"
      "homelab/best"
      "homelab/local"
      "router/free"
    ];
    compaction.modelOverrides."homelab/local" = piSettings.localCompaction;
  };

  # Pi rewrites settings.json (/model, /settings), so seed missing top-level
  # keys (and re-pin the default model) into the writable file instead of
  # symlinking a read-only one over it.
  # A malformed user file is skipped, not fatal: it must not abort HM activation.
  seedPiSettings = pkgs.writeShellScript "seed-pi-settings" ''
    set -eu
    f="$HOME/.pi/agent/settings.json"
    mkdir -p "$(dirname "$f")"
    [ -f "$f" ] || echo '{}' > "$f"
    if ! ${pkgs.jq}/bin/jq -e 'type == "object"' "$f" >/dev/null 2>&1; then
      echo "seed-pi-settings: $f is not a JSON object, leaving it alone" >&2
      exit 0
    fi
    tmp="$(mktemp "$f.XXXXXX")"
    trap 'rm -f "$tmp"' EXIT
    ${pkgs.jq}/bin/jq --argjson d ${lib.escapeShellArg defaultSettings} --argjson p ${lib.escapeShellArg pinnedSettings} ${lib.escapeShellArg piSettings.merge} "$f" > "$tmp"
    cmp -s "$tmp" "$f" || mv "$tmp" "$f"
  '';

  # The default (`homelab/auto`, pinned above): the llm-gateway on acer picks a free model
  # by tier and fails over. `!cat` reads the sops key per request, so it never
  # enters the store or the environment.
  homelab = import ./homelab-provider.nix {
    baseUrl = "${gatewayUrl}/v1";
    inherit (config.sam.pi) apiKey;
  };
  homelabProvider = builtins.toJSON homelab;

  # Same rules as seedPiSettings: a malformed user file is left alone.
  mergePiModels = pkgs.writeShellScript "merge-pi-models" ''
    set -eu
    f="''${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/models.json"
    mkdir -p "$(dirname "$f")"
    [ -f "$f" ] || echo '{}' > "$f"
    if ! ${pkgs.jq}/bin/jq -e 'type == "object" and ((.providers // {}) | type == "object")' "$f" >/dev/null 2>&1; then
      echo "merge-pi-models: $f is not a models.json object, leaving it alone" >&2
      exit 0
    fi
    tmp="$(mktemp "$f.XXXXXX")"
    trap 'rm -f "$tmp"' EXIT
    ${pkgs.jq}/bin/jq --argjson h ${lib.escapeShellArg homelabProvider} '.providers.homelab = $h | del(.providers.ollama, .providers["msi-ollama"])' "$f" > "$tmp"
    chmod --reference="$f" "$tmp"
    cmp -s "$tmp" "$f" || mv "$tmp" "$f"
  '';

  # Loki on black-pi. Baked into the wrappers so non-login shells and timers get it too.
  lokiDefault = ''
    export PI_OFFLOAD_LOKI_URL="''${PI_OFFLOAD_LOKI_URL:-${osConfig.sam.fleet.listeners.loki.url}}"
  '';

  piOffload = pkgs.piOffload.override { lokiUrl = osConfig.sam.fleet.listeners.loki.url; };
  subagentExtension = import ./subagent/package.nix { inherit pkgs; };
  paddock = osConfig.sam.fleet.listeners.paddock-asus;
  piNixBin = pkgs.writers.writePython3Bin "pi-nix" { doCheck = false; } (
    builtins.replaceStrings
      [
        "@gatewayAdmin@"
        "@paddock@"
        "@paddockWindow@"
        "@nixFind@"
        "@piModels@"
        "@piSettings@"
        "@piExtension@"
        "@paddockModel@"
      ]
      [
        gatewayAdminUrl
        paddock.url
        "wake ${
          lib.concatStringsSep " and " (lib.toList osConfig.sam.fleet.hosts.${paddock.host}.power.wake)
        }, off ${osConfig.sam.fleet.hosts.${paddock.host}.power.off}"
        "${./nix-find.py}"
        "${pkgs.writeText "pi-nix-models.json" (
          builtins.toJSON {
            providers.homelab = homelab // {
              models = lib.filter (
                m:
                lib.elem m.id [
                  "local"
                  "auto"
                ]
              ) homelab.models;
            };
          }
        )}"
        "${pkgs.writeText "pi-nix-settings.json" (
          builtins.toJSON {
            defaultProvider = "homelab";
            defaultModel = "local";
            enabledModels = [
              "homelab/local"
              "homelab/auto"
            ];
            defaultProjectTrust = "never";
            compaction.modelOverrides."homelab/local" = piSettings.localCompaction;
          }
        )}"
        "${./pi-nix.ts}"
        (import ../../../homelab/paddock-arms.nix).served.stem
      ]
      (builtins.readFile ./pi-nix.py)
  );
  piNix = pkgs.runCommand "pi-nix" { nativeBuildInputs = [ pkgs.git ]; } ''
    cp ${./pi-nix.py} pi-nix.py
    cp ${./test_pi_nix.py} test_pi_nix.py
    ${lib.getExe pkgs.python3} test_pi_nix.py
    mkdir -p $out/bin
    ln -s ${lib.getExe piNixBin} $out/bin/pi-nix
  '';
in
{
  options.sam.pi = {
    pollRepos = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+");
      default = [ ];
      description = "Approved repositories for polling prepared local Pi tickets on the worker host.";
    };
    autonomousRepos = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+");
      default = [ ];
      description = "Repositories enrolled for standing local Pi issue preparation.";
    };
    freeRepos = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+");
      default = [ ];
      description = "Approved repositories for bundled free-hosted Pi tasks.";
    };
    reviewRepos = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+");
      default = [ ];
      description = "Repositories opted in to daily Codex Pi ticket review.";
    };
    gatewayUrl = lib.mkOption {
      type = lib.types.str;
      default =
        if hostGateway then
          "http://127.0.0.1:${toString osConfig.services.devEnvironments.egress.gateway.port}"
        else
          osConfig.sam.fleet.listeners.gateway-api.url;
      description = "The llm-gateway Pi's homelab provider calls: acer's (sam.fleet.listeners.gateway-api), whose firewall admits lenovo and which acer reaches locally; the host's own egress proxy when services.devEnvironments.hostEgress has gateway; a worker guest's is its egress proxy.";
    };
    apiKey = lib.mkOption {
      type = lib.types.str;
      default = if hostGateway then "held-by-the-host" else "!cat /run/secrets/llm_gateway_pi_key";
      description = "The homelab provider's apiKey: `!cat` reads the sops key per request; behind an egress proxy (hostEgress gateway, or a worker guest) a dummy the proxy replaces.";
    };
  };

  config = {
    assertions = [
      {
        assertion =
          !poll
          || (
            (osConfig.sam.agents.enable or false)
            && lib.all (repo: lib.elem repo osConfig.sam.agents.repos) pollRepos
            && lib.all (repo: lib.elem repo pollRepos) (autonomousRepos ++ freeRepos ++ reviewRepos)
          );
        message = "Set sam.pi.pollRepos on the agent host, within sam.agents.repos. All queue and review lists must be subsets of pollRepos.";
      }
    ];
    systemd.user = lib.mkIf poll (
      lib.mkMerge [
        (ticketTimer "pi-ticket-local" "Process one eligible local Pi ticket" pollSchedule (
          [
            (lib.getExe ticketQueue)
            "poll"
            "--lane"
            "local"
          ]
          ++ lib.concatMap (repo: [
            "--autonomous"
            repo
          ]) autonomousRepos
          ++ pollRepos
        ))
        (lib.mkIf (freeRepos != [ ]) (
          ticketTimer "pi-ticket-free" "Process one approved sanitized Pi bundle" pollSchedule (
            [
              (lib.getExe ticketQueue)
              "poll"
              "--lane"
              "free-hosted"
            ]
            ++ freeRepos
          )
        ))
        (lib.mkIf (reviewRepos != [ ]) (
          ticketTimer "pi-ticket-review" "Review new verified Pi drafts with Codex"
            "Mon..Fri *-*-* 21:05:00 Europe/Stockholm"
            ([ (lib.getExe ticketReview) ] ++ reviewRepos)
        ))
      ]
    );
    home = {
      packages = [
        pkgs.pi-coding-agent
        piOffload
        ticketLocal
        ticketFree
        ticketQueue
        ticketReview
        (pkgs.writeShellApplication {
          name = "pi-view";
          runtimeInputs = with pkgs; [
            curl
            jq
            coreutils
          ];
          text = lokiDefault + builtins.readFile "${devenvPlatform}/agents/pi/offload/pi-view";
        })
        # ADR-028 issue pipeline. Run in place from the pinned checkout, so it finds its
        # contract files (docs/templates, configs/agent-issues) next to it. Managed clones
        # push over ssh with the host key (github.com pinned in modules/core/ssh-known-hosts.nix);
        # gh is only used for API and PR calls.
        (pkgs.writeShellApplication {
          name = "pi-ticket";
          runtimeInputs = with pkgs; [
            bash
            gh
            git
            jq
            coreutils
            util-linux
            curl
            bubblewrap
            openssh
            gawk
            gnused
            gnugrep
            findutils
            diffutils
            python3
          ];
          text = lokiDefault + ''
            export PI_TICKET_CHECK_PATH=${
              lib.makeBinPath [
                (pkgs.python3.withPackages (ps: [
                  ps.pytest
                  ps.pyyaml
                ]))
                pkgs.git
                pkgs.coreutils
                pkgs.bash
                pkgs.jq
                pkgs.gnugrep
                pkgs.gnused
                pkgs.gawk
                pkgs.findutils
                pkgs.ruff
              ]
            }
            export PI_TICKET_FREE_RUNNER="''${PI_TICKET_FREE_RUNNER:-${lib.getExe ticketFree}}"
            export PI_TICKET_LOCAL_RUNNER="''${PI_TICKET_LOCAL_RUNNER:-${lib.getExe ticketLocal}}"
            export PI_TICKET_OFFLOAD="''${PI_TICKET_OFFLOAD:-${piOffload}/bin/pi-offload}"
            export PI_TICKET_GATEWAY_URL="''${PI_TICKET_GATEWAY_URL:-${gatewayAdminUrl}}"
            exec bash ${devenvPlatform}/agents/pi/ticket/pi-ticket "$@"
          '';
        })
      ]
      ++ lib.optional (osConfig.networking.hostName == osConfig.sam.fleet.deployer) piNix;

      # A store symlink: Pi only reads it, and updates arrive via `just bump devenv-platform`.
      file = {
        ".pi/agent/extensions/router-free".source = "${devenvPlatform}/agents/pi/router-free";
        ".pi/agent/extensions/spill".source = ./spill;
        ".pi/agent/extensions/subagent/index.ts".source = "${subagentExtension}/index.ts";
        ".pi/agent/extensions/subagent/gate.ts".source = "${subagentExtension}/gate.ts";
        ".pi/agent/extensions/subagent/bundled".source = "${subagentExtension}/bundled";
        ".pi/agent/agents".source = ./subagent/agents;
      };

      sessionVariables = {
        PI_SKIP_VERSION_CHECK = "1";
        PI_TELEMETRY = "0";
        PICODE_EP = gatewayUrl;
      }
      // lib.optionalAttrs (!hostGateway && (osConfig.sops.secrets or { }) ? llm_gateway_pi_key) {
        PICODE_KEY_FILE = osConfig.sops.secrets.llm_gateway_pi_key.path;
      };

      activation.seedPiSettings = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        run ${seedPiSettings}
      '';

      activation.mergePiModels = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        run ${mergePiModels}
      '';
    };
  };
}
