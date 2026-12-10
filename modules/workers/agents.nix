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

  agentRun = pkgs.writeShellApplication {
    name = "agent-run";
    runtimeInputs = [ pkgs.systemd ];
    text = ''
      repo=''${1:?usage: agent-run REPO REV ID < prompt} rev=''${2:?} id=''${3:?}
      [[ $repo =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && $rev =~ ^[0-9a-f]{40}$ && $id =~ ^[A-Za-z0-9_][A-Za-z0-9_-]{0,99}$ ]] || { echo "agent-run: bad argument" >&2; exit 2; }
      slots=(${lib.escapeShellArgs names})
      slot=
      for s in "''${slots[@]}"; do
        systemctl is-active --quiet "container@$s" || { slot=$s; break; }
      done
      [[ -n $slot ]] || { echo "agent-run: every slot is busy" >&2; exit 1; }
      dir=/run/agents/$slot
      cat > "$dir/prompt.md"
      printf 'REPO=%s\nREV=%s\nID=%s\n' "$repo" "$rev" "$id" > "$dir/spec.env"
      printf '{"task":{"id":"%s"}}\n' "$id" > "$dir/manifest.json"
      systemctl start "container@$slot"
      echo "$slot: journalctl -M $slot -u agent"
    '';
  };

  guest =
    { config, pkgs, ... }:
    let
      home = config.users.users.${dev.user}.home;
      work = "${home}/work";
      git = "${pkgs.git}/bin/git -C ${work}";
    in
    {
      systemd.services.agent = {
        description = "One coding task from /task, parked on a pool/<id> branch";
        wantedBy = [ "multi-user.target" ];
        wants = [ "home-manager-${dev.user}.service" ];
        after = [
          "home-manager-${dev.user}.service"
          "network-online.target"
        ];
        unitConfig.ConditionPathExists = "/task/spec.env";
        environment = config.environment.variables;
        path = [
          pkgs.git
          pkgs.gh
        ];
        serviceConfig = {
          User = dev.user;
          EnvironmentFile = "/task/spec.env";
          WorkingDirectory = "-${work}";
          StandardInput = "file:/task/prompt.md";
          RuntimeMaxSec = cfg.runtimeMax;
          TimeoutStopSec = "10min";
          ExecStartPre = [
            "${pkgs.coreutils}/bin/rm -rf ${work}"
            "${pkgs.git}/bin/git clone https://github.com/\${REPO} ${work}"
            "${git} checkout -b pool/\${ID} \${REV}"
          ];
          ExecStart = "${pkgs.claude-code}/bin/claude -p --output-format json --dangerously-skip-permissions";
          ExecStopPost = [
            "-${git} add -A"
            "-${git} commit -m 'agent \${ID}: parked work'"
            "-${git} push origin HEAD:refs/heads/pool/\${ID}"
            "-+${config.systemd.package}/bin/systemctl poweroff --no-block"
          ];
        };
      };
    };
in
{
  options.sam.agents = {
    enable = lib.mkEnableOption "plain agent containers, started by agent-run beside the execution pool";
    slots = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "How many containers agent1..agentN are declared.";
    };
    memoryMax = lib.mkOption {
      type = lib.types.str;
      default = "3G";
      description = "MemoryMax of the slice holding the agent containers, inside the environments slice.";
    };
    runtimeMax = lib.mkOption {
      type = lib.types.str;
      default = "2h";
      description = "RuntimeMaxSec of a task's agent service; it is then stopped, parked and the container powers off.";
    };
  };

  config = lib.mkIf cfg.enable {
    services.devEnvironments.instances = lib.genAttrs names (n: {
      agent = "none";
      headlessAgents = [ "claude" ];
      egress.github = {
        repos = config.homelab.execPool.repos;
        ownRefs = "${taskDir n}/manifest.json";
      };
      rootInGuest = true;
      ownNixCache = true;
      sessionDock = true;
      memory.reserved = "1G";
    });

    containers = lib.genAttrs names (n: {
      autoStart = lib.mkForce false;
      bindMounts."/task" = {
        hostPath = taskDir n;
        isReadOnly = true;
        mountPoint = "/task:idmap";
      };
      config = guest;
    });

    systemd = {
      slices.${slice}.sliceConfig.MemoryMax = cfg.memoryMax;
      tmpfiles.rules = [
        "d /run/agents 0755 root root -"
      ]
      ++ map (n: "d ${taskDir n} 0755 root root -") names;
      services =
        lib.genAttrs (map (n: "container@${n}") names) (_: {
          serviceConfig.Slice = lib.mkOverride 40 "${slice}.slice";
        })
        // lib.genAttrs (map (n: "${dev.unitPrefix}-${n}") names) (_: {
          wantedBy = lib.mkForce [ ];
        });
    };

    environment.systemPackages = [ agentRun ];
  };
}
