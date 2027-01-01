{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  fixture = "/run/assistant-github-check.json";
  present =
    extra:
    (acer.extendModules {
      modules = [
        { homelab.assistant.github.configFile = lib.mkForce fixture; }
        extra
      ];
    }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  facts = c: {
    unit = c.systemd.services ? assistant-github;
    secret = c.sops.secrets ? "assistant-github/token";
    server = c.homelab.assistant.toolServers.github or null;
    connections = lib.filter (x: x.info.id == "github") (
      builtins.fromJSON c.systemd.services.assistant.environment.TOOL_SERVER_CONNECTIONS
    );
    attached = lib.elem "server:mcp:github" (
      (builtins.fromJSON c.systemd.services.assistant.environment.DEFAULT_MODEL_METADATA).toolIds or [ ]
    );
    assistantMax = c.systemd.services.assistant.serviceConfig.MemoryMax;
    expendable = c.sam.memory.expendable ? "assistant-github.slice";
  };
  live = facts acer.config;
  keyFile = builtins.pathExists ../secrets/github/assistant-read.yaml;
  on = present { };
  onFacts = facts on;
  unit = on.systemd.services.assistant-github.serviceConfig;
  rendered = builtins.toJSON [
    on.systemd.services.assistant.environment
    on.systemd.services.assistant.serviceConfig
    on.systemd.services.assistant-github.serviceConfig
    (on.systemd.services.assistant-github.environment or { })
  ];
  pinnedMessage = lib.any (lib.hasInfix "differ from the pinned read-only set");
  test =
    seed:
    import ../tests/assistant-github-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-github-eval =
          assert lib.assertMsg
            (
              if keyFile then
                live.unit && live.secret && live.server != null && live.expendable && live.assistantMax == "1920M"
              else
                !live.unit
                && !live.secret
                && live.server == null
                && live.connections == [ ]
                && !live.attached
                && live.assistantMax == "1920M"
                && !live.expendable
            )
            "assistant-github-eval: acer does not follow secrets/github/assistant-read.yaml (${
              if keyFile then "present" else "absent"
            }): with it a GitHub server, its secret and its slice; without it none of them: ${builtins.toJSON live}";
          assert lib.assertMsg
            (
              failed on == [ ]
              && onFacts.unit
              &&
                onFacts.connections == [
                  {
                    type = "mcp";
                    url = "http://127.0.0.1:8096/servers/github/mcp";
                    path = "";
                    auth_type = "none";
                    key = "";
                    config = {
                      enable = true;
                      function_name_filter_list = "get_file_contents,issue_read,list_issues,list_pull_requests,pull_request_read";
                    };
                    info = {
                      id = "github";
                      name = "GitHub";
                      inherit (onFacts.server) description;
                    };
                  }
                ]
              && !onFacts.attached
              && onFacts.assistantMax == "1920M"
              && onFacts.expendable
              && on.systemd.slices.assistant-github.sliceConfig.MemoryMax == "128M"
              && unit.Slice == "assistant-github.slice"
              && unit.OOMScoreAdjust == 500
              && !(unit ? MemoryMax)
              && unit.DynamicUser
              && unit.LoadCredential == "servers:${fixture}"
              && lib.hasSuffix "--named-server-config %d/servers" unit.ExecStart
              && !(
                on.systemd.services.assistant-github ? environment
                && on.systemd.services.assistant-github.environment ? GITHUB_PERSONAL_ACCESS_TOKEN
              )
              && !lib.hasInfix "github_pat_" rendered
              && !lib.hasInfix "GITHUB_PERSONAL_ACCESS_TOKEN" rendered
            )
            "assistant-github-eval: with a token config acer does not declare exactly one admin-only GitHub connection, its unit with the config as a credential in its own expendable 128M slice beside the assistant's untouched 1920M, or a token reaches a rendered unit: ${builtins.toJSON onFacts} ${toString (failed on)}";
          pkgs.writeText "assistant-github-eval" "ok";
        assistant-github-eval-seed =
          assert lib.assertMsg
            (
              pinnedMessage (
                failed (present {
                  homelab.assistant.github.args = lib.mkForce [
                    "stdio"
                    "--lockdown-mode"
                    "--toolsets=issues,pull_requests,repos"
                  ];
                })
              )
              && pinnedMessage (
                failed (present {
                  homelab.assistant.github.args = lib.mkForce [
                    "stdio"
                    "--read-only"
                    "--lockdown-mode"
                    "--toolsets=issues,pull_requests,repos,actions"
                  ];
                })
              )
            )
            "assistant-github-eval-seed: dropping --read-only or adding a toolset does not fail acer's evaluation";
          pkgs.writeText "assistant-github-eval-seed" "ok";
        assistant-github-vm = test { };
        assistant-github-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-github-vm-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              homelab.assistant.github.args = lib.mkForce [
                "stdio"
                "--lockdown-mode"
                "--toolsets=issues,pull_requests,repos"
              ];
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-github-vm: a write tool is served" ];
        };
        assistant-github-vm-legacy-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-github-vm-legacy-seed";
          drv =
            (test {
              systemd.services.assistant.environment.DEFAULT_MODEL_PARAMS = ''{"function_calling":"legacy"}'';
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-github-vm: a chat with a tool server selected is not one model request carrying its tools"
          ];
        };
      };
    };
}
