{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.sam.agents;
  dev = config.services.devEnvironments;
  names = map (n: "agent${toString n}") (lib.range 1 cfg.slots);
  taskDir = n: "/run/agents/${n}";
  slice = "environments-agents";
  memoryMax = "6G";
  runtimeMax = "2h";
  laneOf = hostAddress: "http://${hostAddress}:${toString dev.egress.lane.port}";
  laneKey = "/run/agents-lane/pi-lane-key";
  laneModels = [
    "local"
    "auto"
  ];
  gatewayAdmin = config.sam.fleet.listeners.gateway-admin.url;
  modelsFor =
    hostAddress:
    let
      homelab = import ../programs/cli/pi/homelab-provider.nix {
        baseUrl = "${laneOf hostAddress}/v1";
        apiKey = "held-by-the-host";
      };
    in
    pkgs.writeText "lane-models.json" (
      builtins.toJSON {
        providers.homelab = homelab // {
          models = lib.filter (m: lib.elem m.id laneModels) homelab.models;
        };
      }
    );
  piSettings = pkgs.writeText "pi-settings.json" (
    builtins.toJSON {
      compaction = (import ../programs/cli/pi/settings.nix { inherit lib; }).localCompaction;
    }
  );

  agentRun = pkgs.writeShellApplication {
    name = "agent-run";
    runtimeInputs = [
      pkgs.systemd
      pkgs.util-linux
      pkgs.findutils
      pkgs.curl
      pkgs.jq
    ];
    text = ''
      model=
      if [[ ''${1-} == --auto ]]; then model=auto; shift; fi
      repo=''${1:?usage: agent-run [--auto] REPO REV ID [CHECK...] < prompt} rev=''${2:?} id=''${3:?}
      shift 3
      [[ $repo =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $repo != *..* && $rev =~ ^[0-9a-f]{40}$ && $id =~ ^[A-Za-z0-9_][A-Za-z0-9_-]{0,99}$ ]] || { echo "agent-run: bad argument" >&2; exit 2; }
      allowed=${lib.escapeShellArg " ${lib.concatStringsSep " " cfg.repos} "}
      [[ $allowed == *" $repo "* ]] || { echo "agent-run: $repo is not in sam.agents.repos:''${allowed% }" >&2; exit 2; }
      exec 9> /run/agents/.lock
      flock 9
      slots=(${lib.escapeShellArgs names})
      slot=
      for s in "''${slots[@]}"; do
        [[ $(systemctl show -P ActiveState "container@$s") == @(inactive|failed) ]] && { slot=$s; break; }
      done
      [[ -n $slot ]] || { echo "agent-run: every slot is busy" >&2; exit 1; }
      dir=/run/agents/$slot
      rm -f "$dir/prompt.md" "$dir/check"
      (umask 077 && cat > "$dir/prompt.md")
      if (($#)); then printf '%s\n' "$*"; fi > "$dir/check"
      if [[ -z $model ]]; then
        model=auto
        status=$(curl -fsS -m 10 ${gatewayAdmin}/status) || status='{}'
        if jq -e 'any(.models[]?; (.model | startswith("asus-paddock/")) and .health.state == "ready")' <<< "$status" > /dev/null; then
          model=local
        fi
      fi
      printf 'REPO=%s\nREV=%s\nID=%s\nMODEL=%s\n' "$repo" "$rev" "$id" "$model" > "$dir/spec.env"
      home=${dev.stateDir}/$slot/home
      find "$home" -mindepth 1 ! -path "$home/.cache" -delete
      find "${dev.stateDir}/$slot/eval-cache" -mindepth 1 -delete
      systemctl start "container@$slot"
      echo "$slot (lane model $model): journalctl -M $slot -u agent"
    '';
  };

  guest =
    {
      config,
      lib,
      pkgs,
      devEnvironment,
      ...
    }:
    let
      home = config.users.users.${dev.user}.home;
      lane = laneOf devEnvironment.hostAddress;
      models = modelsFor devEnvironment.hostAddress;
      work = "${home}/work";
      git = "${pkgs.git}/bin/git -C ${work}";
      creds = "\${CREDENTIALS_DIRECTORY:-/run/credentials/agent.service}";
      spec = ''
        set -a
        . "${creds}/spec.env"
        set +a
      '';
      prepare = pkgs.writeShellScript "agent-prepare" ''
        ${spec}
        [[ ! -s ${creds}/check ]] || ${pkgs.curl}/bin/curl -fsS -m 5 -o /dev/null ${lane}/livez || {
          echo "agent: the llm-gateway (${config.sam.fleet.listeners.gateway-api.url}) did not answer /livez within 5 s" >&2
          exit 1
        }
        ${pkgs.coreutils}/bin/rm -rf ${work}
        ${pkgs.git}/bin/git clone "https://github.com/$REPO" ${work} || exit 1
        ${git} checkout -b "pool/$ID" "$REV"
      '';
      park = pkgs.writeShellScript "agent-park" ''
        ${git} add -A
        ${git} diff --cached --quiet || ${git} commit -q -m "agent ''${ID}: parked work" || exit 1
        for i in 1 2 3 4 5; do
          ${pkgs.coreutils}/bin/timeout 100 ${git} push origin HEAD:refs/heads/pool/''${ID} && exit 0
          ((i == 5)) || sleep 10
        done
        echo "agent: push of pool/''${ID} failed after 5 attempts" >&2
        exit 1
      '';
      stop = pkgs.writeShellScript "agent-stop" ''
        ${spec}
        [[ -e ${work}/.git ]] || exec ${config.systemd.package}/bin/systemctl poweroff --no-block
        if ${pkgs.util-linux}/bin/setpriv --reuid=${dev.user} --regid=${
          config.users.users.${dev.user}.group
        } --init-groups ${pkgs.coreutils}/bin/env HOME=${home} ${park} && [[ $SERVICE_RESULT == success ]]; then
          exec ${config.systemd.package}/bin/systemctl poweroff --no-block
        fi
        ${config.systemd.package}/bin/systemctl exit 1 --no-block
        exit 1
      '';
      start = pkgs.writeShellScript "agent-start" ''
        ${spec}
        ${pkgs.curl}/bin/curl -sS -m 5 -o /dev/null --retry 30 --retry-delay 3 --retry-all-errors --retry-max-time 90 \
          http://${devEnvironment.hostAddress}:${toString dev.egress.github.port}/ || {
          echo "agent: ${devEnvironment.hostAddress} did not answer within 90 s: its veth address comes up after the guest's boot" >&2
          exit 1
        }
        ${prepare} || exit 1
        cd ${work} || exit 1
        exec < "${creds}/prompt.md"
        [[ -s ${creds}/check ]] || exec ${pkgs.claude-code}/bin/claude -p --output-format json --dangerously-skip-permissions
        set -o pipefail
        export PATH=${
          lib.makeBinPath [
            pkgs.pi-coding-agent
            pkgs.piOffload
            pkgs.curl
            pkgs.jq
          ]
        }:$PATH
        [[ $MODEL == local || $MODEL == auto ]] || { echo "agent: spec.env names no lane model (MODEL=$MODEL)" >&2; exit 1; }
        listed=$(curl -fsS -m 5 ${lane}/v1/models) || { echo "agent: the lane's /v1/models did not answer" >&2; exit 1; }
        jq -e --arg m "$MODEL" 'any(.data[]; .id == $m)' <<< "$listed" > /dev/null || { echo "agent: the gateway does not list $MODEL for pi-lane" >&2; exit 1; }
        mkdir -p ~/.pi/agent
        install -m 0644 ${models} ~/.pi/agent/models.json || exit 1
        [[ $MODEL != local ]] || install -m 0644 ${piSettings} ~/.pi/agent/settings.json || exit 1
        rc=0
        arm=${lib.escapeShellArg (import ../homelab/paddock-arms.nix).served.stem}
        [[ $MODEL == local ]] || arm=auto
        out=$(PI_OFFLOAD_ARM=$arm pi-offload --class other --via agent-run --repo . --task "$(cat)" --check "$(cat "${creds}/check")" --model "homelab/$MODEL" --rounds 3) || rc=$?
        jq -ec --arg arm "$arm" '. + {arm: $arm}' <<< "$out" 2>/dev/null || printf '%s\n' "$out"
        patch=$(jq -r '.patch // empty' <<< "''${out##*$'\n'}")
        result=$(jq -r '.status // "unknown"' <<< "''${out##*$'\n'}" 2>/dev/null) || result=unknown
        stop=$(jq -r '.stop_reason // ""' <<< "''${out##*$'\n'}" 2>/dev/null) || stop=
        echo "agent: result=$result rc=$rc''${stop:+ stop_reason=$stop}"
        [[ ! -s $patch ]] || git apply "$patch" || exit 1
        if [[ $result == failed || $result == invalid ]] && ((rc == 1 || rc == 2)); then exit 0; fi
        if [[ $result == error && $stop == oracle-unavailable ]] && ((rc == 70)); then exit 0; fi
        exit "$rc"
      '';
    in
    {
      systemd.services.agent = lib.mkIf (lib.elem devEnvironment.name names) {
        description = "One coding task from the slot's credentials, parked on a pool/<id> branch";
        wantedBy = [ "multi-user.target" ];
        wants = [ "home-manager-${dev.user}.service" ];
        after = [
          "home-manager-${dev.user}.service"
          "network-online.target"
        ];
        unitConfig.ConditionCredential = "spec.env";
        environment = lib.filterAttrs (_: v: !lib.hasInfix "$" v) config.environment.variables // {
          GIT_AUTHOR_NAME = config.sam.userConfig.git.userName;
          GIT_AUTHOR_EMAIL = config.sam.userConfig.git.email;
          GIT_COMMITTER_NAME = config.sam.userConfig.git.userName;
          GIT_COMMITTER_EMAIL = config.sam.userConfig.git.email;
          HEAVY_LOCK_WAIT_MAX = "600";
        };
        path = [
          pkgs.git
          pkgs.gh
          "/run/wrappers"
          "/etc/profiles/per-user/${dev.user}"
          "/run/current-system/sw"
        ];
        serviceConfig = {
          User = dev.user;
          ImportCredential = [
            "spec.env"
            "prompt.md"
            "check"
          ];
          WorkingDirectory = "-${work}";
          RuntimeMaxSec = runtimeMax;
          StandardOutput = "journal+console";
          StandardError = "journal+console";
          TimeoutStopSec = "10min";
          IgnoreSIGPIPE = false;
          ExecStart = "${start}";
          ExecStopPost = [
            "+${stop}"
          ];
        };
      };
    };
in
{
  options.sam.agents = {
    enable = lib.mkEnableOption "plain agent containers, started by agent-run";
    slots = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "How many containers agent1..agentN are declared.";
    };
    repos = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "The GitHub repositories, OWNER/REPO, an agent fetches from and pushes its pool/<id> branch to.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.devEnvironments = {
      instances = lib.genAttrs names (n: {
        headlessAgents = [ "claude" ];
        egress.github = { inherit (cfg) repos; };
        memory.reserved = "1G";
        credentials = lib.genAttrs [ "spec.env" "prompt.md" "check" ] (f: "${taskDir n}/${f}");
      });
      guestModules = [ guest ];
      egress.lane = {
        for = i: lib.elem i.name names;
        site = _: ''
          @other not path_regexp ^/(v1/|livez$)
          respond @other 403
          reverse_proxy ${config.sam.fleet.listeners.gateway-api.url} {
            header_up Host {upstream_hostport}
            header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/pi_lane_key}"
            header_up -Cookie
            flush_interval -1
          }
        '';
        port = 4108;
        secrets.pi_lane_key = laneKey;
        missing = "sam.agents: the agent slots' gateway calls are signed with the pi-lane project key.";
        guest.env = {
          PI_SKIP_VERSION_CHECK = "1";
          PI_TELEMETRY = "0";
        };
      };
    };

    systemd = {
      slices.${slice}.sliceConfig = {
        MemoryMax = memoryMax;
        MemorySwapMax = "1G";
      };
      tmpfiles.rules = [
        "d /run/agents 0755 root root -"
      ]
      ++ map (n: "d ${taskDir n} 0755 root root -") names;
      services =
        lib.genAttrs (map (n: "container@${n}") names) (_: {
          unitConfig.ConditionPathExists = "/run/agents/%i/spec.env";
          onFailure = lib.mkForce [ ];
          serviceConfig = {
            Slice = lib.mkOverride 40 "${slice}.slice";
            Restart = lib.mkForce "no";
            ExecStopPost = "${pkgs.coreutils}/bin/rm -f /run/agents/%i/spec.env";
          };
        })
        // {
          agents-lane-key = {
            description = "The pi-lane project key alone, out of the gateway's project keys, for the agent slots' egress";
            requiredBy = [ "dev-env-egress.service" ];
            before = [ "dev-env-egress.service" ];
            serviceConfig = {
              Type = "oneshot";
              RemainAfterExit = true;
              RuntimeDirectory = baseNameOf (dirOf laneKey);
              RuntimeDirectoryMode = "0700";
              UMask = "0077";
            };
            script = ''
              ${pkgs.gawk}/bin/awk -F' = ' '{ gsub(/"/, "") } $1 == "pi-lane" { printf "%s", $2; found = 1 } END { exit !found }' \
                ${config.sops.secrets."llm-gateway/project-keys.toml".path} > ${laneKey}
            '';
          };
        };
    };

    environment.systemPackages = [ agentRun ];

    sops.secrets."llm-gateway/project-keys.toml".restartUnits = [
      "agents-lane-key.service"
      "dev-env-egress.service"
    ];
  };
}
