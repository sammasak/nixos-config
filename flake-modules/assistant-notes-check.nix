{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  acer = hosts.acer-swift;
  inherit (hosts) lenovo;
  budget = import ../lib/assistant-budget.nix lib;
  with' = host: extra: (host.extendModules { modules = [ extra ]; }).config;
  failed = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  env = c: c.systemd.services.assistant.environment;
  connections = c: builtins.fromJSON (env c).TOOL_SERVER_CONNECTIONS;
  notesOnly = c: lib.filter (x: x.info.id == "notes") (connections c);
  listener = acer.config.sam.fleet.listeners.assistant-notes;
  address = h: lenovo.config.sam.fleet.hosts.${h}.address;
  unit = lenovo.config.systemd.services.assistant-notes;
  execStart = "${lib.getExe lenovo.pkgs.mcp-server-filesystem} --transport streamable-http --read-only ${lenovo.config.homelab.assistant.notes.directory}";
  secondDir = with' lenovo {
    systemd.services.assistant-notes.serviceConfig.ExecStart = lib.mkForce "${execStart} /var";
  };
  both = with' acer {
    homelab.assistant.github.configFile = lib.mkForce "/run/assistant-github-check.json";
  };
  granted = builtins.tryEval (
    builtins.deepSeq
      (env (
        with' acer {
          homelab.assistant.toolServers.notes.access_grants = [
            {
              principal_type = "user";
              principal_id = "*";
              permission = "read";
            }
          ];
        }
      )).TOOL_SERVER_CONNECTIONS
      true
  );
  cookies = builtins.tryEval (
    builtins.deepSeq
      (env (
        with' acer {
          homelab.assistant.toolServers.notes.forward_cookies = true;
        }
      )).TOOL_SERVER_CONNECTIONS
      true
  );
  unlisted = failed (
    with' acer {
      homelab.assistant.toolServers.notes.url = lib.mkForce "http://${address "msi-ms7758"}:8098/mcp";
    }
  );
  acerCaps = budget.caps (with' acer { homelab.assistant.github.configFile = lib.mkForce null; });
  githubCaps = budget.caps both;
  test =
    seed:
    import ../tests/assistant-notes-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
      notes = lenovo.config.homelab.assistant.notes.directory;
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
              && listener.host == "lenovo-21CB001PMX"
              && listener.port == 8098
              && listener.from == [ "acer-swift" ]
              &&
                notesOnly acer.config == [
                  {
                    type = "mcp";
                    url = "${listener.url}/mcp";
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
              && !((builtins.fromJSON (env acer.config).DEFAULT_MODEL_METADATA) ? toolIds)
              && map (b: b.id) (builtins.fromJSON (env acer.config).WEBUI_BANNERS) == [ "night" ]
              && acer.config.systemd.services.assistant.serviceConfig.MemoryMax == "1920M"
              && !acer.config.systemd.services ? assistant-notes
              && !acer.config.systemd.slices ? assistant-notes
              && !acer.config.sam.memory.expendable ? "assistant-notes.slice"
              && !(lenovo.config.homelab.assistant.enable or false)
              && lenovo.config.sam.memory.expendable ? "assistant-notes.slice"
              && lenovo.config.systemd.slices.assistant-notes.sliceConfig.MemoryMax == "144M"
              && unit.wantedBy == [ "multi-user.target" ]
              && unit.environment.HOST == address "lenovo-21CB001PMX"
              && unit.environment.PORT == "8098"
              && unit.serviceConfig.Slice == "assistant-notes.slice"
              && unit.serviceConfig.OOMScoreAdjust == 500
              && !unit.serviceConfig ? MemoryMax
              && unit.serviceConfig.DynamicUser
              && unit.serviceConfig.IPAddressDeny == "any"
              && unit.serviceConfig.IPAddressAllow == [ (address "acer-swift") ]
              && !unit.serviceConfig ? StateDirectory
              && unit.serviceConfig.ExecStart == execStart
              && failed both == [ ]
              &&
                map (c: c.info.id) (connections both) == [
                  "fleet"
                  "github"
                  "maps"
                  "notes"
                ]
              && both.systemd.services.assistant.serviceConfig.MemoryMax == "1920M"
            )
            "assistant-notes-eval: acer does not declare exactly the read-only, admin-only notes connection to sam.fleet.listeners.assistant-notes on lenovo (ADR 0105 slice 1), with no notes unit or slice of its own, the night banner and the assistant's untouched 1920M; or lenovo does not serve it in its sandboxed unit and expendable 144M slice on its LAN address for acer alone; or the GitHub server does not stack beside it";
          pkgs.writeText "assistant-notes-eval" "ok";
        assistant-notes-budget =
          assert lib.assertMsg
            (
              budget.sum acerCaps == 1360
              && budget.fits acerCaps
              && budget.sum githubCaps == 1488
              && budget.fits githubCaps
              && lib.elem {
                n = "assistant-github.slice";
                cap = "128M";
              } githubCaps
            )
            "assistant-notes-budget: with the notes server on lenovo, acer's expendable assistant caps are not 1360M (${budget.report acerCaps}), or with a GitHub token file present not 1488M and at or under ${toString budget.line}M (${budget.report githubCaps})";
          pkgs.writeText "assistant-notes-budget" ''
            acer: ${budget.report acerCaps}
            acer with a GitHub token file: ${budget.report githubCaps}
          '';
        assistant-notes-eval-seed =
          assert lib.assertMsg
            (
              !granted.success
              && !cookies.success
              && lib.any (lib.hasInfix "are neither on loopback nor under the url of a sam.fleet.listeners entry") unlisted
            )
            "assistant-notes-eval-seed: a tool server connection accepts access grants or forwarded cookies, or a LAN tool server no listener admits acer to passes";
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
                lib.mkForce "${lib.getExe acer.pkgs.mcp-server-filesystem} --transport streamable-http ${lenovo.config.homelab.assistant.notes.directory}";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-notes-vm: a write tool is served" ];
        };
        assistant-notes-vm-dir-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-notes-vm-dir-seed";
          drv =
            (test {
              systemd.services.assistant-notes.serviceConfig.ExecStart =
                lib.mkForce "${lib.getExe acer.pkgs.mcp-server-filesystem} --transport streamable-http --read-only ${lenovo.config.homelab.assistant.notes.directory} /var";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-notes-vm: the server allows more than the notes directory"
          ];
        };
      };
    };
}
