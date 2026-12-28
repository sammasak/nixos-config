{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  with' = extra: (acer.extendModules { modules = [ extra ]; }).config;
  failed = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  env = c: c.systemd.services.assistant.environment;
  connections = c: builtins.fromJSON (env c).TOOL_SERVER_CONNECTIONS;
  notesOnly = c: lib.filter (x: x.info.id == "notes") (connections c);
  unit = acer.config.systemd.services.assistant-notes.serviceConfig;
  execStart = "${lib.getExe acer.pkgs.mcp-server-filesystem} --transport streamable-http --read-only ${acer.config.homelab.assistant.notes.directory}";
  secondDir = with' {
    systemd.services.assistant-notes.serviceConfig.ExecStart = lib.mkForce "${execStart} /var";
  };
  both = with' { homelab.assistant.github.configFile = "/run/assistant-github-check.json"; };
  granted = builtins.tryEval (
    builtins.deepSeq
      (env (with' {
        homelab.assistant.toolServers.notes.access_grants = [
          {
            principal_type = "user";
            principal_id = "*";
            permission = "read";
          }
        ];
      })).TOOL_SERVER_CONNECTIONS
      true
  );
  cookies = builtins.tryEval (
    builtins.deepSeq
      (env (with' {
        homelab.assistant.toolServers.notes.forward_cookies = true;
      })).TOOL_SERVER_CONNECTIONS
      true
  );
  test =
    seed:
    import ../tests/assistant-notes-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
      notes = acer.config.homelab.assistant.notes.directory;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-notes-eval =
          assert lib.assertMsg
            (
              failed acer.config == [ ]
              &&
                notesOnly acer.config == [
                  {
                    type = "mcp";
                    url = "http://127.0.0.1:8098/mcp";
                    path = "";
                    auth_type = "none";
                    key = "";
                    config = {
                      enable = true;
                      function_name_filter_list = "list_directory,search_files,read_text_file";
                    };
                    info = {
                      id = "notes";
                      name = "Notes";
                      inherit (acer.config.homelab.assistant.toolServers.notes) description;
                    };
                  }
                ]
              &&
                (builtins.fromJSON (env acer.config).DEFAULT_MODEL_METADATA).toolIds == [
                  "server:fleet"
                  "server:mcp:notes"
                ]
              && map (b: b.id) (builtins.fromJSON (env acer.config).WEBUI_BANNERS) == [ "night" ]
              && acer.config.systemd.services.assistant.serviceConfig.MemoryMax == "1920M"
              && acer.config.sam.memory.expendable ? "assistant-notes.slice"
              && acer.config.systemd.slices.assistant-notes.sliceConfig.MemoryMax == "144M"
              && unit.Slice == "assistant-notes.slice"
              && unit.OOMScoreAdjust == 500
              && !unit ? MemoryMax
              && unit.DynamicUser
              && unit.IPAddressDeny == "any"
              && unit.IPAddressAllow == "localhost"
              && !unit ? StateDirectory
              && unit.ExecStart == execStart
              && failed both == [ ]
              &&
                map (c: c.info.id) (connections both) == [
                  "fleet"
                  "github"
                  "notes"
                ]
              && both.systemd.services.assistant.serviceConfig.MemoryMax == "1920M"
            )
            "assistant-notes-eval: acer does not declare exactly the read-only, admin-only notes connection of ADR 0105 slice 1, its sandboxed unit, the night banner and its own expendable slice beside the assistant's untouched 1920M, or the GitHub server does not stack beside it";
          pkgs.writeText "assistant-notes-eval" "ok";
        assistant-notes-eval-seed =
          assert lib.assertMsg (
            !granted.success && !cookies.success
          ) "assistant-notes-eval-seed: a tool server connection accepts access grants or forwarded cookies";
          pkgs.writeText "assistant-notes-eval-seed" "ok";
        assistant-notes-eval-dir-seed =
          assert lib.assertMsg
            (secondDir.systemd.services.assistant-notes.serviceConfig.ExecStart != execStart)
            "assistant-notes-eval-dir-seed: a second allowed directory in assistant-notes' start command passes the exact ExecStart comparison";
          pkgs.writeText "assistant-notes-eval-dir-seed" "ok";
        assistant-notes-vm = test { };
        assistant-notes-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-notes-vm-seed";
          drv =
            (test {
              systemd.services.assistant-notes.serviceConfig.ExecStart =
                lib.mkForce "${lib.getExe acer.pkgs.mcp-server-filesystem} --transport streamable-http ${acer.config.homelab.assistant.notes.directory}";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-notes-vm: a write tool is served" ];
        };
        assistant-notes-vm-dir-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-notes-vm-dir-seed";
          drv =
            (test {
              systemd.services.assistant-notes.serviceConfig.ExecStart = lib.mkForce "${execStart} /var";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-notes-vm: the server allows more than the notes directory"
          ];
        };
      };
    };
}
