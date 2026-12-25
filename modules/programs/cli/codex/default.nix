skillsSrc:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  # a host's Codex follows nativeOtel even with Claude's telemetry off (acer, msi); an environment has no
  # nativeOtel (no relay, no secret), so its Codex follows the sam.claude.telemetry its host sets
  nativeOtel = config.sam.profile.nativeOtel || config.sam.claude.telemetry.enable;
  home = config.users.users.${config.sam.profile.username}.home;
  codexSkillNames = lib.attrNames (
    lib.filterAttrs (_: type: type == "directory") (builtins.readDir "${skillsSrc}/skills")
  );
  agentSkillNames = [
    "credentials"
    "knowledge-vault"
    "nix-audit-operator"
    "nix-flake-development"
    "pi-offload"
    "rust-engineering"
    "secrets-management"
    "tooling-feedback"
  ];

  mkSkillLinks =
    prefix: names:
    builtins.listToAttrs (
      map (name: {
        name = "${prefix}/${name}";
        value = {
          source = "${skillsSrc}/skills/${name}";
        };
      }) names
    );

  workspaceRoutingSkill = {
    source = ./workspace-routing;
    recursive = true;
  };

  codexSkillSync = pkgs.writeShellApplication {
    name = "codex-sync-skills";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.findutils
      pkgs.gawk
      pkgs.gnugrep
    ];
    text = builtins.readFile ./sync-codex-skills.sh;
  };

  codexContextHook = pkgs.writeShellApplication {
    name = "codex-workspace-context-hook";
    runtimeInputs = [
      pkgs.jq
      pkgs.gawk
      pkgs.coreutils
    ];
    text = builtins.readFile ./context-hook.sh;
  };

  codexValidateBashHook = pkgs.writeShellApplication {
    name = "codex-validate-bash-hook";
    runtimeInputs = [
      pkgs.jq
      pkgs.gnugrep
      pkgs.gawk
      pkgs.coreutils
    ];
    text = builtins.readFile ./validate-bash.sh;
  };

  hooksConfig = builtins.toJSON {
    hooks = {
      SessionStart = [
        {
          hooks = [
            {
              type = "command";
              command = "${codexContextHook}/bin/codex-workspace-context-hook";
            }
          ];
        }
        {
          hooks = [
            {
              type = "command";
              command = "bash '${home}/.codex/herdr-agent-state.sh' session";
              timeout = 10;
            }
          ];
        }
      ];
      UserPromptSubmit = [
        {
          hooks = [
            {
              type = "command";
              command = "${codexContextHook}/bin/codex-workspace-context-hook";
            }
          ];
        }
      ];
      PreToolUse = [
        {
          matcher = "Bash";
          hooks = [
            {
              type = "command";
              command = "${codexValidateBashHook}/bin/codex-validate-bash-hook";
            }
          ];
        }
      ];
    };
  };

  codexConfig = ''
    personality = "pragmatic"
    model_reasoning_effort = "xhigh"
    approvals_reviewer = "user"
    check_for_update_on_startup = false
    cli_auth_credentials_store = "file"
    project_doc_fallback_filenames = ["CLAUDE.md", "CONTEXT.md"]
    project_doc_max_bytes = 65536

    [features]
    hooks = true

    ${lib.optionalString nativeOtel ''
      [shell_environment_policy.filters]
      "OTEL_EXPORTER_OTLP_HEADERS" = "exclude"
    ''}

    [projects."/home/lukas"]
    trust_level = "trusted"

    [notice]
    hide_full_access_warning = true

    [notice.model_migrations]
    "gpt-5.3-codex" = "gpt-5.4"

    [mcp_servers.playwright]
    enabled = true
    command = "${pkgs.playwright-mcp}/bin/playwright-mcp"
    args = ["--isolated", "--executable-path", "${pkgs.chromium}/bin/chromium", "--headless", "--sandbox"]
    startup_timeout_sec = 20
    ${lib.optionalString nativeOtel ''

      [otel]
      environment = "prod"
      exporter = "none"
      metrics_exporter = { "otlp-http" = { endpoint = "${config.sam.claude.telemetry.endpoint}/v1/metrics", protocol = "binary" } }
      trace_exporter = "none"
    ''}
  '';
in
{
  config = lib.mkIf config.sam.profile.devTools {
    environment.etc."codex/hooks.json".text = hooksConfig;

    home-manager.sharedModules = [
      (
        { lib, ... }:
        {
          home = {
            packages = [ pkgs.codex ];

            file =
              (mkSkillLinks ".agents/skills" agentSkillNames)
              // (mkSkillLinks ".codex/skills" codexSkillNames)
              // {
                ".agents/skills/workspace-routing" = workspaceRoutingSkill;
                ".codex/skills/workspace-routing" = workspaceRoutingSkill // {
                  recursive = false;
                };
                ".codex/config.toml".text = codexConfig;
                ".codex/AGENTS.md".source = "${skillsSrc}/global-context.md";
              };

            activation.syncCodexSkills = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
              run ${codexSkillSync}/bin/codex-sync-skills
            '';

            activation.cleanCodexSkills = lib.hm.dag.entryBefore [ "writeBoundary" ] ''
              skill_dir="$HOME/.codex/skills"
              manifest_file="$skill_dir/.codex-generated.manifest"
              set -e
              mkdir -p "$skill_dir"
              for name in ${lib.concatStringsSep " " codexSkillNames}; do
                target="$skill_dir/$name"
                if [ -e "$target" ]; then
                  rm -rf "$target"
                fi
              done
              if [ -f "$manifest_file" ]; then
                while IFS= read -r name; do
                  target="$skill_dir/$name"
                  if [ -d "$target" ] && [ ! -L "$target" ]; then
                    rm -rf "$target"
                  fi
                done < "$manifest_file"
                rm -f "$manifest_file"
              fi
            '';
          };

          programs.bash.enable = true;
        }
      )
    ];
  };
}
