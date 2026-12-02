skillsSrc:
{
  config,
  lib,
  pkgs,
  osConfig,
  ...
}:
let
  # a host's Codex follows nativeOtel even with Claude's telemetry off (acer, msi); an environment has no
  # nativeOtel (no relay, no secret), so its Codex follows the sam.claude.telemetry its host sets
  nativeOtel = osConfig.sam.profile.nativeOtel || osConfig.sam.claude.telemetry.enable;
  coordinatorHost = osConfig.sam.herdr.machines != [ ];
  coordinatorRole = "${skillsSrc}/agents/coordinator/ROLE.md";
  coordinatorSkills =
    let
      lines = lib.splitString "\n" (builtins.readFile coordinatorRole);
      afterKey = lib.drop (
        lib.lists.findFirstIndex (l: l == "skills:") (builtins.length lines) lines + 1
      ) lines;
      count = lib.lists.findFirstIndex (l: !lib.hasPrefix "  - " l) (builtins.length afterKey) afterKey;
      items = map (lib.removePrefix "  - ") (lib.take count afterKey);
      missing = lib.filter (n: !builtins.pathExists "${skillsSrc}/skills/${n}/SKILL.md") items;
    in
    if items == [ ] then
      throw "coordinator ROLE.md: no `skills:` list in the exact `  - name` form"
    else if missing != [ ] then
      throw "coordinator ROLE.md names skills the input lacks: ${toString missing}"
    else
      items;

  portableSkillNames = lib.optionals coordinatorHost coordinatorSkills ++ [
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
    prefix:
    builtins.listToAttrs (
      map (name: {
        name = "${prefix}/${name}";
        value = {
          source = "${skillsSrc}/skills/${name}";
        };
      }) portableSkillNames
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
              command = "bash '${config.home.homeDirectory}/.codex/herdr-agent-state.sh' session";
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

    [hooks.state."${config.home.homeDirectory}/.codex/hooks.json:pre_tool_use:0:0"]
    trusted_hash = "sha256:af3156a6627ffb5207c371775dea1c7c3494fc1654e9b8383746d01d1bb7c16b"

    [hooks.state."${config.home.homeDirectory}/.codex/hooks.json:session_start:0:0"]
    trusted_hash = "sha256:d03a79642237168a30d6e6e9d1daf66d925946b94233b73769c9a867b01f2dbb"

    [hooks.state."${config.home.homeDirectory}/.codex/hooks.json:session_start:1:0"]
    trusted_hash = "sha256:a5eac408208223c9cc7cc75f813366bb92fe4d6236dc0b6622e99c0953e1395a"

    [hooks.state."${config.home.homeDirectory}/.codex/hooks.json:user_prompt_submit:0:0"]
    trusted_hash = "sha256:bb9d12c3fc8dd4e96ee194cffde4ff43bfe64b3fe37887267677231e3ee5939e"

    ${lib.optionalString coordinatorHost ''
      # Codex opens a role's config_file with O_NOFOLLOW at spawn time, so it must not be a
      # Home Manager symlink under ~/.codex/agents; a store path is a regular file.
      [agents.coordinator]
      config_file = "${skillsSrc}/agents/coordinator/codex.toml"
    ''}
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
      metrics_exporter = { "otlp-http" = { endpoint = "http://127.0.0.1:4319/v1/metrics", protocol = "binary" } }
      trace_exporter = "none"
    ''}
  '';

  # /run/secrets/openai_api_key is declared by modules/core/sops.nix. The path
  # is a literal here and in the shell inits below on purpose: this is a Home
  # Manager module, so `config` is the HM configuration and `config.sops.secrets`
  # — a NixOS option — is not in scope.
  seedCodexAuth = pkgs.writeShellScript "seed-codex-auth" ''
    set -eu

    auth_file="$HOME/.codex/auth.json"
    secret_file="/run/secrets/openai_api_key"

    if [ -f "$auth_file" ] || [ ! -f "$secret_file" ]; then
      exit 0
    fi

    cat "$secret_file" | ${pkgs.codex}/bin/codex login --with-api-key >/dev/null 2>&1 || true
  '';
in
{
  home.packages = [ pkgs.codex ];

  home.file =
    (mkSkillLinks ".agents/skills")
    // (mkSkillLinks ".codex/skills")
    // {
      ".agents/skills/workspace-routing" = workspaceRoutingSkill;
      ".codex/skills/workspace-routing" = workspaceRoutingSkill;
      ".codex/config.toml".text = codexConfig;
      ".codex/hooks.json".text = hooksConfig;
      ".codex/AGENTS.md".text = ''
        # Personal Codex Defaults

        - Treat `~/knowledge` as the active knowledge graph and route through `~/knowledge/CLAUDE.md` when a task references your projects or rooms.
        - Prefer the shared skills in `~/.agents/skills`, then the Codex-local overlay in `~/.codex/skills` for knowledge workflows.
        - When working inside `~/knowledge`, load the nearest room `CONTEXT.md`; use `INDEX.md` only when `CONTEXT.md` is absent.
        - When a task names a workflow, `skills`, or `claude-code-skills`, route through `~/knowledge/CLAUDE.md` and load the owning room `CONTEXT.md`.
        - Keep Codex and Claude aligned on bash safety: avoid force pushes, avoid encrypting SOPS payloads from `/tmp`, and follow the knowledge guardrails.
      '';
    };

  home.activation.seedCodexAuth = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${seedCodexAuth}
  '';

  home.activation.syncCodexSkills = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${codexSkillSync}/bin/codex-sync-skills
  '';

  programs.bash.enable = true;
  programs.bash.initExtra = lib.mkAfter ''
    if [ -f /run/secrets/openai_api_key ]; then
      export OPENAI_API_KEY="$(cat /run/secrets/openai_api_key)"
    elif [ -f "$HOME/.env" ] && grep -q '^OPENAI_API_KEY=' "$HOME/.env" 2>/dev/null; then
      export OPENAI_API_KEY="$(grep '^OPENAI_API_KEY=' "$HOME/.env" | cut -d= -f2-)"
    fi
  '';

  programs.fish.interactiveShellInit = lib.mkAfter ''
    if test -f /run/secrets/openai_api_key
      set -gx OPENAI_API_KEY (cat /run/secrets/openai_api_key)
    else if test -f "$HOME/.env"
      and grep -q '^OPENAI_API_KEY=' "$HOME/.env" 2>/dev/null
      set -gx OPENAI_API_KEY (grep '^OPENAI_API_KEY=' "$HOME/.env" | cut -d= -f2-)
    end
  '';

  home.activation.cleanCodexSkills = lib.hm.dag.entryBefore [ "writeBoundary" ] ''
    skill_dir="$HOME/.codex/skills"
    manifest_file="$skill_dir/.codex-generated.manifest"
    set -e
    mkdir -p "$skill_dir"
    for name in ${lib.concatStringsSep " " portableSkillNames}; do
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
}
