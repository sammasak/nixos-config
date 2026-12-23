{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.sam.agents;
  dev = config.services.devEnvironments;
  agentNames = map (n: "agent${toString n}") (lib.range 1 cfg.slots);
  ticketName = "ticket1";
  names = agentNames ++ [ ticketName ];
  taskDir = n: "/run/agents/${n}";
  slice = "environments-agents";
  memoryMax = "6G";
  runtimeMax = "2h";
  laneOf = hostAddress: "http://${hostAddress}:${toString dev.egress.lane.port}";
  laneKey = "/run/agents-lane/pi-lane-key";
  ticketKey = "/run/agents-lane/pi-ticket-key";
  freeKey = "/run/agents-lane/pi-ticket-free-key";
  arms = import ../homelab/paddock-arms.nix;
  stable = arms.stem arms.stable;
  laneModels = [
    "local"
    "auto"
  ];
  gatewayAdmin = config.sam.fleet.listeners.gateway-admin.url;
  completionSite = port: key: path: {
    inherit port;
    for = _: false;
    site = _: ''
      @completion {
        method POST
        path /v1/chat/completions
      }
      handle @completion {
        reverse_proxy ${config.sam.fleet.listeners.gateway-api.url} {
          header_up Host {upstream_hostport}
          header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/${key}}"
          header_up -Cookie
        }
      }
      handle {
        respond 403
      }
    '';
    secrets.${key} = path;
    missing = "The host-only completion endpoint needs ${key}.";
  };
  modelsFor =
    hostAddress: localOnly:
    let
      homelab = import ../programs/cli/pi/homelab-provider.nix {
        baseUrl = "${laneOf hostAddress}/v1";
        apiKey = "held-by-the-host";
      };
    in
    pkgs.writeText "lane-models.json" (
      builtins.toJSON {
        providers.homelab = homelab // {
          models = lib.filter (
            m: lib.elem m.id (if localOnly then [ "local" ] else laneModels)
          ) homelab.models;
        };
      }
    );
  piSettings = pkgs.writeText "pi-settings.json" (
    builtins.toJSON {
      compaction = (import ../programs/cli/pi/settings.nix { inherit lib; }).localCompaction;
    }
  );

  approvedChecks = lib.concatMapStrings (k: "[${lib.escapeShellArg k}]=1 ") (
    lib.concatLists (
      lib.mapAttrsToList (repo: checks: map (c: "${repo}\t${c}") (lib.attrNames checks)) cfg.ticketChecks
    )
  );
  agentRun = pkgs.writeShellApplication {
    name = "agent-run";
    runtimeInputs = [
      pkgs.systemd
      pkgs.util-linux
      pkgs.findutils
      pkgs.coreutils
      pkgs.curl
      pkgs.jq
    ];
    text = ''
      run=''${AGENT_RUN_DIR:-/run/agents}
      state=''${AGENT_RUN_STATE:-${dev.stateDir}}
      systemctl=''${AGENT_RUN_SYSTEMCTL:-systemctl}
      spool=$run/spool
      results=$run/results
      inbox=$run/inbox
      drain_one() {
        local entry=$1 name f spec rc=2 out="" kind
        name=''${entry##*/}
        f=$inbox/$name
        rm -rf -- "$f" "$f.spec"
        if ! mv -T -- "$entry" "$f"; then
          rm -rf -- "$entry"
          return 0
        fi
        if [[ ! $name =~ ^[0-9]{1,20}-[0-9]{1,10}$ ]]; then
          echo "agent-run: refused spool entry with a bad name" >&2
          rm -rf -- "$f"
          return 0
        fi
        spec=$f.spec
        kind=$(stat -c "%F %h" -- "$f")
        if [[ $kind != "regular file 1" && $kind != "regular empty file 1" ]] || ! head -c 262145 -- "$f" > "$spec" || (($(stat -c %s -- "$spec") > 262144)); then
          out="agent-run: refused $name: not a single-link regular file under 256 KiB"
        elif ! jq -e '(.argv | type == "array" and length == 12 and .[0] == "--local" and all(.[]; type == "string" and (contains("\u0000") | not))) and (.prompt | type == "string")' "$spec" > /dev/null 2>&1; then
          out="agent-run: refused $name: the spec is not {argv: [--local and 11 strings], prompt: string}"
        else
          local -a argv
          mapfile -d "" -t argv < <(jq -j '.argv[1:][] | . + "\u0000"' "$spec")
          out=$(AGENT_RUN_DIRECT=1 "$0" --local "''${argv[@]}" < <(jq -j .prompt "$spec") 2>&1) && rc=0 || rc=$?
        fi
        rm -rf -- "$f" "$spec"
        (umask 077 && jq -n --arg out "$out" --argjson rc "$rc" '{rc: $rc, out: $out}' > "$results/.$name")
        chown -- "$owner" "$results/.$name"
        mv -T -- "$results/.$name" "$results/$name"
      }
      if [[ ''${1-} == --spool ]]; then
        owner=''${AGENT_RUN_SPOOL_USER:-${config.sam.profile.username}}
        if [[ -L $spool/new || ! -d $spool/new || $(stat -c '%U %a' -- "$spool/new") != "$owner 700" ]]; then
          echo "agent-run: refused $spool/new: not a 0700 directory of $owner" >&2
          exit 1
        fi
        while IFS= read -r -d "" entry; do
          drain_one "$entry" || echo "agent-run: could not drain ''${entry##*/}" >&2
        done < <(find "$spool/new" -mindepth 1 -maxdepth 1 -print0)
        exit 0
      fi
      if [[ ''${1-} == --local && -z ''${AGENT_RUN_DIRECT-} && $(id -u) != 0 ]]; then
        name=$(date +%s)-$$
        trap 'rm -f -- "$spool/new/$name"' EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM
        jq -n --rawfile prompt /dev/stdin '{argv: $ARGS.positional, prompt: $prompt}' --args -- "$@" > "$spool/tmp/$name"
        mv -T -- "$spool/tmp/$name" "$spool/new/$name"
        for _ in $(seq 170); do
          if [[ -f $results/$name ]]; then
            jq -j '.out + "\n"' "$results/$name"
            exit "$(jq -r .rc "$results/$name")"
          fi
          sleep 1
        done
        echo "agent-run: no answer from agent-run-spool.service within 170 s; a request already taken may still start ticket1" >&2
        exit 1
      fi
      target=
      mode=normal
      model=
      rounds=3
      check_timeout=
      project=
      if [[ ''${1-} == --local ]]; then
        mode=local
        [[ $# == 12 && $2 == --rounds && $4 == --check-timeout && $6 == --project ]] || { echo "usage: agent-run --local --rounds N --check-timeout S --project DIR REPO REV ID CHECK NEW_FILE < prompt" >&2; exit 2; }
        rounds=$3 check_timeout=$5 project=$7
        repo=$8 rev=$9 id=''${10} check=''${11} target=''${12}
      else
        if [[ ''${1-} == --auto ]]; then model=auto; shift; fi
        repo=''${1:?usage: agent-run [--auto] REPO REV ID [CHECK...] < prompt} rev=''${2:?} id=''${3:?}
        shift 3
      fi
      [[ $repo =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $repo != *..* && $rev =~ ^[0-9a-f]{40}$ && $id =~ ^[A-Za-z0-9_][A-Za-z0-9_-]{0,99}$ ]] || { echo "agent-run: bad argument" >&2; exit 2; }
      if [[ $mode == local ]]; then
        [[ -z $target || ( $target =~ ^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$ && ! $target =~ (^|/)\.(\.|git)?(/|$) ) ]] || { echo "agent-run: bad target path" >&2; exit 2; }
        [[ $rounds =~ ^[1-3]$ && $check_timeout =~ ^([1-9]|[1-9][0-9]|[1-8][0-9]{2}|900)$ ]] || { echo "agent-run: bad local budget" >&2; exit 2; }
        [[ $project =~ ^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$ && ! $project =~ (^|/)\.(\.|git)(/|$) ]] || { echo "agent-run: bad project path" >&2; exit 2; }
      fi
      allowed=${lib.escapeShellArg " ${lib.concatStringsSep " " cfg.repos} "}
      [[ $allowed == *" $repo "* ]] || { echo "agent-run: $repo is not in sam.agents.repos:''${allowed% }" >&2; exit 2; }
      declare -A approved=(${approvedChecks})
      [[ $mode != local || -n ''${approved["$repo"$'\t'"$check"]-} ]] || { echo "agent-run: the check is not in sam.agents.ticketChecks for $repo" >&2; exit 2; }
      exec 9> "$run/.lock"
      flock 9
      slots=(${lib.escapeShellArgs agentNames})
      slot=
      if [[ $mode == local ]]; then
        slot=${ticketName}
        active=$("$systemctl" show -P ActiveState "container@$slot") || { echo "agent-run: cannot read the state of container@$slot" >&2; exit 1; }
        [[ $active == @(inactive|failed) ]] || { echo "agent-run: ticket1 is busy" >&2; exit 1; }
      else
        for s in "''${slots[@]}"; do
          [[ $("$systemctl" show -P ActiveState "container@$s") == @(inactive|failed) ]] && { slot=$s; break; }
        done
      fi
      [[ -n $slot ]] || { echo "agent-run: every slot is busy" >&2; exit 1; }
      dir=$run/$slot
      rm -f "$dir/prompt.md" "$dir/check"
      (umask 077 && cat > "$dir/prompt.md")
      if [[ $mode == local ]]; then
        printf '%s\n' "$check" > "$dir/check"
        model=local
      elif (($#)); then printf '%s\n' "$*" > "$dir/check"
      else : > "$dir/check"
      fi
      if [[ -z $model ]]; then
        model=auto
        status=$(curl -fsS -m 10 ${gatewayAdmin}/status) || status='{}'
        if jq -e 'any(.models[]?; (.model | startswith("asus-paddock/")) and .health.state == "ready")' <<< "$status" > /dev/null; then
          model=local
        fi
      fi
      printf 'REPO=%s\nREV=%s\nID=%s\nMODEL=%s\nTICKET=%s\nPROJECT=%s\nROUNDS=%s\nCHECK_TIMEOUT=%s\nTARGET=%s\n' "$repo" "$rev" "$id" "$model" "$([[ $mode == local ]] && echo 1 || echo 0)" "$project" "$rounds" "$check_timeout" "$target" > "$dir/spec.env"
      home=$state/$slot/home
      find "$home" -mindepth 1 ! -path "$home/.cache" ! -path "$home/.cache/*" -delete
      find "$state/$slot/eval-cache" -mindepth 1 -delete
      "$systemctl" start "container@$slot" || { rm -f "$dir/spec.env"; echo "agent-run: container@$slot did not start" >&2; exit 1; }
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
      models = modelsFor devEnvironment.hostAddress (devEnvironment.name == ticketName);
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
        [[ $TICKET != 1 ]] || { [[ $MODEL == local && $PROJECT =~ ^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$ && ! $PROJECT =~ (^|/)\.\.(/|$) && $ROUNDS =~ ^[1-3]$ && $CHECK_TIMEOUT =~ ^([1-9]|[1-9][0-9]|[1-8][0-9][0-9]|900)$ && -s ${creds}/check ]] || { exit 2; }; }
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
        if ! ${git} diff --cached --quiet; then
          if [[ $TICKET == 1 ]]; then
            ${git} commit -q -m "fix: park verified Pi ticket for review" \
              -m "Why: send the local change to the dispatcher for independent checks." \
              -m "Pi-Run: $ID" || exit 1
          else
            ${git} commit -q -m "agent ''${ID}: parked work" || exit 1
          fi
        fi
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
        if [[ $TICKET == 1 && $SERVICE_RESULT != success ]]; then
          exec ${config.systemd.package}/bin/systemctl poweroff --no-block
        fi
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
        ticket_unavailable() {
          printf '{"ticket_id":"%s","status":"unavailable"}\n' "$ID"
          exit 75
        }
        ${pkgs.curl}/bin/curl -sS -m 5 -o /dev/null --retry 30 --retry-delay 3 --retry-all-errors --retry-max-time 90 \
          http://${devEnvironment.hostAddress}:${toString dev.egress.github.port}/ || {
          if [[ $TICKET == 1 ]]; then ticket_unavailable; fi
          echo "agent: ${devEnvironment.hostAddress} did not answer within 90 s: its veth address comes up after the guest's boot" >&2
          exit 1
        }
        if [[ $TICKET == 1 ]]; then
          ${prepare} >/dev/null 2>&1 || ticket_unavailable
        else
          ${prepare} || exit 1
        fi
        cd ${work} || { [[ $TICKET != 1 ]] || ticket_unavailable; exit 1; }
        exec < "${creds}/prompt.md"
        [[ -s ${creds}/check ]] || exec ${pkgs.claude-code}/bin/claude -p --output-format json --dangerously-skip-permissions
        set -o pipefail
        export PATH=${
          lib.makeBinPath [
            pkgs.pi-coding-agent
            pkgs.piOffload
            (pkgs.python3.withPackages (ps: [
              ps.pytest
              ps.pyyaml
            ]))
            pkgs.curl
            pkgs.jq
          ]
        }:$PATH
        [[ $MODEL == local || $MODEL == auto ]] || { echo "agent: spec.env names no lane model (MODEL=$MODEL)" >&2; exit 1; }
        if ! listed=$(curl -fsS -m 5 ${lane}/v1/models); then
          [[ $TICKET != 1 ]] || ticket_unavailable
          echo "agent: the lane's /v1/models did not answer" >&2
          exit 1
        fi
        if ! jq -e --arg m "$MODEL" --arg ticket "$TICKET" 'any(.data[]; .id == $m) and ($ticket != "1" or ([.data[].id] == ["local"]))' <<< "$listed" > /dev/null; then
          [[ $TICKET != 1 ]] || ticket_unavailable
          echo "agent: the gateway does not list only $MODEL for the selected lane" >&2
          exit 1
        fi
        mkdir -p ~/.pi/agent
        install -m 0644 ${models} ~/.pi/agent/models.json || exit 1
        [[ $MODEL != local ]] || install -m 0644 ${piSettings} ~/.pi/agent/settings.json || exit 1
        rc=0
        arm=${lib.escapeShellArg arms.served.stem}
        [[ $MODEL == local ]] || arm=auto
        if [[ $TICKET == 1 ]]; then
          arm=${lib.escapeShellArg stable}
          if [[ -n $TARGET ]]; then
            export PICODE_EP=${lane}
            export PICODE_GATE_TIMEOUT_MS=20000
            export PI_OFFLOAD_HARNESS=${../home/pi-harness/ticket.bundle.mjs}
            export PI_OFFLOAD_TARGET="$TARGET"
            export PATH=${lib.makeBinPath [ pkgs.nodejs ]}:$PATH
          fi
          export PI_OFFLOAD_SPILL=${../programs/cli/pi/spill}/index.ts
          [[ -d $PROJECT ]] || ticket_unavailable
          check=$(cat "${creds}/check")
          check=$'set -eo pipefail\n'"$check"
          runner=()
          shell=()
          if [[ -f "$PROJECT/devenv.nix" ]]; then
            runner=(--runner 'devenv shell --')
            shell=(devenv shell --)
          fi
          check_rc=0
          (cd "$PROJECT" && ${pkgs.coreutils}/bin/timeout -k 5 "$CHECK_TIMEOUT" "''${shell[@]}" bash -eo pipefail -c "$check") </dev/null >/dev/null 2>&1 || check_rc=$?
          ((check_rc > 0 && check_rc < 124 && check_rc != 75)) || ticket_unavailable
          out=$(PI_OFFLOAD_ARM=$arm pi-offload --class other --via pi-ticket --repo . --project "$PROJECT" \
            --task "$(cat)" --check "$check" --check-timeout "$CHECK_TIMEOUT" \
            --model homelab/local --rounds "$ROUNDS" "''${runner[@]}") || rc=$?
          summary=$(jq -ec --arg id "$ID" '
            {ticket_id:$id, status:(if .stop_reason == "oracle-unavailable" or (.pi_tokens == 0 and .status == "error" and has("rounds"))
              then "unavailable" else .status end),
             served_models, models, pi_tokens, tokens_in, tokens_out, tool_errors, rounds,
             elapsed_s, first_pass, route, harness_calls, stop_reason}' <<< "''${out##*$'\n'}") || exit 70
          [[ -n $summary ]] || exit 70
          if [[ $(jq -r .status <<< "$summary") == passed ]]; then
            patch=$(jq -r '.patch // empty' <<< "''${out##*$'\n'}")
            if [[ $rc != 0 || ! -s $patch ]] ||
              ! jq -e --arg arm "$arm" '.models == ["homelab/local"] and .served_models == [$arm]' <<< "$summary" >/dev/null ||
              ! git apply "$patch"; then
              jq -c '.status = "failed"' <<< "$summary"
              exit 1
            fi
            printf '%s\n' "$summary"
            exit 0
          fi
          printf '%s\n' "$summary"
          exit 1
        fi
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
    freeHosted.enable = lib.mkEnableOption "the free-hosted ticket route: the host-only signer for the gateway's pi-ticket-free project on loopback 4114, its extracted key and /etc/pi-ticket/free.json; off until the owner approves a hosted ticket route";
    slots = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "How many agent containers agent1..agentN are declared, alongside ticket1.";
    };
    ticketChecks = lib.mkOption {
      type = lib.types.attrsOf (lib.types.attrsOf lib.types.str);
      default = {
        "sammasak/devenv-platform"."python3 -B tests/comment_ban_test.py" = "tests/comment_ban_test.py";
        "sammasak/skills"."cd evals && python3 -B -m pytest -q tests/test_nix_audit_regressions.py" =
          "evals/tests/test_nix_audit_regressions.py";
      };
      description = "Approved unattended Python verification commands and protected test files, keyed by repository.";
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
        headlessAgents = if n == ticketName then [ ] else [ "claude" ];
        egress.github = {
          inherit (cfg) repos;
          gitOnly = n == ticketName;
        };
        memory.reserved = "1G";
        credentials = lib.genAttrs [ "spec.env" "prompt.md" "check" ] (f: "${taskDir n}/${f}");
      });
      guestModules = [ guest ];
      hostEgress = [ "ticket-prepare" ] ++ lib.optional cfg.freeHosted.enable "ticket-free";
      egress = {
        ticket-free = lib.mkIf cfg.freeHosted.enable (completionSite 4114 "pi_ticket_free_key" freeKey);
        ticket-prepare = completionSite 4115 "pi_ticket_prepare_key" ticketKey;
        lane = {
          for = i: lib.elem i.name names;
          site = w: ''
            @other not path_regexp ^/(v1/|livez$)
            respond @other 403
            reverse_proxy ${config.sam.fleet.listeners.gateway-api.url} {
              header_up Host {upstream_hostport}
              header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/${
                if w.name == ticketName then "pi_ticket_key" else "pi_lane_key"
              }}"
              header_up -Cookie
              flush_interval -1
            }
          '';
          port = 4108;
          secrets.pi_lane_key = laneKey;
          secrets.pi_ticket_key = ticketKey;
          missing = "sam.agents: agent slots require the pi-lane key and ticket1 requires the pi-ticket key for gateway calls.";
          guest.env = {
            PI_SKIP_VERSION_CHECK = "1";
            PI_TELEMETRY = "0";
            PICODE_MAX_TASK_CHARS = "0";
          };
        };
      };
    };

    systemd = {
      paths.agent-run-spool = {
        wantedBy = [ "paths.target" ];
        pathConfig.DirectoryNotEmpty = "/run/agents/spool/new";
      };
      slices.${slice}.sliceConfig = {
        MemoryMax = memoryMax;
        MemorySwapMax = "1G";
      };
      tmpfiles.rules = [
        "d /run/agents 0755 root root -"
        "d /run/agents/spool 0755 root root -"
        "d /run/agents/spool/tmp 0700 ${config.sam.profile.username} root 1h"
        "d /run/agents/spool/new 0700 ${config.sam.profile.username} root -"
        "d /run/agents/inbox 0700 root root 1h"
        "d /run/agents/results 0755 root root 1h"
      ]
      ++ map (n: "d ${taskDir n} 0755 root root -") names;
      services =
        lib.genAttrs (map (n: "container-idle-restart-${n}") names) (_: {
          enable = false;
        })
        // lib.genAttrs (map (n: "container@${n}") names) (_: {
          unitConfig.ConditionPathExists = "/run/agents/%i/spec.env";
          onFailure = lib.mkForce [ ];
          serviceConfig = {
            Slice = lib.mkOverride 40 "${slice}.slice";
            Restart = lib.mkForce "no";
            ExecStopPost = "${pkgs.coreutils}/bin/rm -f /run/agents/%i/spec.env";
          };
        })
        // {
          agent-run-spool = {
            description = "Start the local ticket guest for each spooled agent-run --local request";
            serviceConfig = {
              Type = "oneshot";
              ExecStart = "${lib.getExe agentRun} --spool";
              TimeoutStartSec = "10min";
            };
          };
          agents-lane-key = {
            description = "Extract the agent project keys for the host egress proxy";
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
              ${pkgs.gawk}/bin/awk -F' = ' '{ gsub(/"/, "") } $1 == "pi-ticket" { printf "%s", $2; found = 1 } END { exit !found }' \
                ${config.sops.secrets."llm-gateway/project-keys.toml".path} > ${ticketKey}
            ''
            + lib.optionalString cfg.freeHosted.enable ''
              ${pkgs.gawk}/bin/awk -F' = ' '{ gsub(/"/, "") } $1 == "pi-ticket-free" { printf "%s", $2; found = 1 } END { exit !found }' \
                ${config.sops.secrets."llm-gateway/project-keys.toml".path} > ${freeKey}
            '';
          };
        };
    };

    environment = {
      systemPackages = [ agentRun ];

      etc."pi-ticket/free.json" = lib.mkIf cfg.freeHosted.enable {
        text = builtins.toJSON {
          inherit (cfg) repos;
          gateway = gatewayAdmin;
          endpoint = "http://127.0.0.1:${toString dev.egress.ticket-free.port}";
        };
      };

      etc."pi-ticket/local.json".text = builtins.toJSON {
        agent_run = lib.getExe agentRun;
        checks = cfg.ticketChecks;
        inherit (cfg) repos;
        model = stable;
        gateway = gatewayAdmin;
        paddock = config.sam.fleet.listeners.paddock-asus.url;
      };

    };

    sops.secrets."llm-gateway/project-keys.toml".restartUnits = [
      "agents-lane-key.service"
      "dev-env-egress.service"
    ];
  };
}
