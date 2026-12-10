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
  paddock = "http://127.0.0.1:${toString dev.egress.paddock.port}";
  homelab = import ../programs/cli/pi/homelab-provider.nix {
    baseUrl = "${paddock}/v1";
    apiKey = "none";
  };
  models = pkgs.writeText "paddock-models.json" (
    builtins.toJSON {
      providers.paddock = homelab // {
        models = lib.filter (m: m.id == "local") homelab.models;
      };
    }
  );

  agentRun = pkgs.writeShellApplication {
    name = "agent-run";
    runtimeInputs = [
      pkgs.systemd
      pkgs.util-linux
      pkgs.findutils
    ];
    text = ''
      repo=''${1:?usage: agent-run REPO REV ID [CHECK...] < prompt} rev=''${2:?} id=''${3:?}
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
      (($# == 0)) || printf '%s\n' "$*" > "$dir/check"
      printf 'REPO=%s\nREV=%s\nID=%s\n' "$repo" "$rev" "$id" > "$dir/spec.env"
      printf '{"task":{"id":"%s"}}\n' "$id" > "$dir/manifest.json"
      home=${dev.stateDir}/$slot/home
      find "$home" -mindepth 1 ! -path "$home/.cache" -delete
      find "${dev.stateDir}/$slot/eval-cache" -mindepth 1 -delete
      systemctl start "container@$slot"
      echo "$slot: journalctl -M $slot -u agent"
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
      work = "${home}/work";
      git = "${pkgs.git}/bin/git -C ${work}";
      probe = pkgs.writeShellScript "agent-paddock-probe" ''
        [[ ! -e /task/check ]] || ${pkgs.curl}/bin/curl -fsS -m 5 -o /dev/null ${paddock}/healthz || {
          echo "agent: Paddock (${config.sam.fleet.listeners.paddock-asus.url}) did not answer /healthz within 5 s" >&2
          exit 1
        }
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
        [[ -e ${work}/.git ]] || exec ${config.systemd.package}/bin/systemctl poweroff --no-block
        if ${pkgs.util-linux}/bin/setpriv --reuid=${dev.user} --regid=${
          config.users.users.${dev.user}.group
        } --init-groups ${pkgs.coreutils}/bin/env HOME=${home} ${park}; then
          exec ${config.systemd.package}/bin/systemctl poweroff --no-block
        fi
        ${config.systemd.package}/bin/systemctl exit 1 --no-block
        exit 1
      '';
      start = pkgs.writeShellScript "agent-start" ''
        [[ -e /task/check ]] || exec ${pkgs.claude-code}/bin/claude -p --output-format json --dangerously-skip-permissions
        set -o pipefail
        export PATH=${
          lib.makeBinPath [
            pkgs.pi-coding-agent
            pkgs.piOffload
            pkgs.curl
            pkgs.jq
          ]
        }:$PATH
        id=$(curl -fsS -m 5 ${paddock}/v1/models | jq -er '.data[0].id') || { echo "agent: Paddock lists no model" >&2; exit 1; }
        mkdir -p ~/.pi/agent
        jq --arg id "$id" '.providers.paddock.models[0] |= (.id = $id | .name = $id)' ${models} > ~/.pi/agent/models.json || exit 1
        rc=0
        out=$(pi-offload --class other --via agent-run --repo . --task "$(cat)" --check "$(cat /task/check)" --model "paddock/$id" --rounds 3) || rc=$?
        printf '%s\n' "$out"
        patch=$(jq -r '.patch // empty' <<< "''${out##*$'\n'}")
        [[ ! -s $patch ]] || git apply "$patch" || exit 1
        exit "$rc"
      '';
    in
    {
      systemd.services.agent = lib.mkIf (lib.elem devEnvironment.name names) {
        description = "One coding task from /task, parked on a pool/<id> branch";
        wantedBy = [ "multi-user.target" ];
        wants = [ "home-manager-${dev.user}.service" ];
        after = [
          "home-manager-${dev.user}.service"
          "network-online.target"
        ];
        unitConfig.ConditionPathExists = "/task/spec.env";
        environment = lib.filterAttrs (_: v: !lib.hasInfix "$" v) config.environment.variables // {
          GIT_AUTHOR_NAME = config.sam.userConfig.git.userName;
          GIT_AUTHOR_EMAIL = config.sam.userConfig.git.email;
          GIT_COMMITTER_NAME = config.sam.userConfig.git.userName;
          GIT_COMMITTER_EMAIL = config.sam.userConfig.git.email;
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
          EnvironmentFile = "/task/spec.env";
          WorkingDirectory = "-${work}";
          StandardInput = "file:/task/prompt.md";
          RuntimeMaxSec = runtimeMax;
          StandardOutput = "journal+console";
          StandardError = "journal+console";
          TimeoutStopSec = "10min";
          ExecStartPre = [
            "${probe}"
            "${pkgs.coreutils}/bin/rm -rf ${work}"
            "${pkgs.git}/bin/git clone https://github.com/\${REPO} ${work}"
            "${git} checkout -b pool/\${ID} \${REV}"
          ];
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
    services.devEnvironments.instances = lib.genAttrs names (n: {
      agent = "none";
      headlessAgents = [ "claude" ];
      egress.github = {
        inherit (cfg) repos;
        ownRefs = "${taskDir n}/manifest.json";
      };
      rootInGuest = true;
      ownNixCache = true;
      memory.reserved = "1G";
      autoStart = false;
      bindMounts."/task".hostPath = taskDir n;
    });
    services.devEnvironments.guestModules = [ guest ];
    services.devEnvironments.egress.paddock = {
      for = i: lib.elem i.name names;
      site = _: ''
        @other not path_regexp ^/(v1/|healthz$)
        respond @other 403
        reverse_proxy ${config.sam.fleet.listeners.paddock-asus.url} {
          header_up Host {upstream_hostport}
          header_up -Authorization
          flush_interval -1
        }
      '';
      port = 4108;
      guest.env = {
        PI_SKIP_VERSION_CHECK = "1";
        PI_TELEMETRY = "0";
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
          serviceConfig = {
            Slice = lib.mkOverride 40 "${slice}.slice";
            Restart = lib.mkForce "no";
            ExecStopPost = "${pkgs.coreutils}/bin/rm -f /run/agents/%i/spec.env";
          };
        })
        // lib.genAttrs (map (n: "${dev.unitPrefix}-${n}") names) (_: {
          wantedBy = lib.mkForce [ ];
        })
        // lib.optionalAttrs (dev.sessionSurface != null) (
          lib.genAttrs (map (n: "${dev.unitPrefix}-${dev.sessionSurface.name}-${n}") names) (_: {
            enable = false;
          })
        );
    };

    environment.systemPackages = [ agentRun ];
  };
}
