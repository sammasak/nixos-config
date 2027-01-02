{ config, lib, ... }:
let
  hosts = config.flake.nixosConfigurations;
  acer = hosts.acer-swift;
  inherit (hosts) lenovo;
  budget = import ../lib/assistant-budget.nix lib;
  with' = host: extra: (host.extendModules { modules = [ extra ]; }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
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
  rule = "ip daddr ${address "lenovo-21CB001PMX"} tcp dport ${toString listener.port} meta skuid != { root, assistant } reject with tcp reset";
  tableLines = c: map lib.trim (lib.splitString "\n" c.homelab.assistant.portTable.text);
  notesRules =
    c:
    lib.filter (
      l:
      lib.hasInfix "ip daddr ${address "lenovo-21CB001PMX"} " l
      || builtins.match ".*[^0-9]${toString listener.port}([^0-9].*)?" l != null
    ) (tableLines c);
  load = c: "${lib.getExe acer.pkgs.nftables} -f ${c.homelab.assistant.portTable}";
  unloaded =
    map
      (
        attrs:
        with' acer {
          systemd.services.assistant-port-firewall = lib.mapAttrsRecursive (_: lib.mkForce) attrs;
        }
      )
      [
        { serviceConfig.ExecStart = "/bin/true"; }
        { serviceConfig.ExecReload = "/bin/true"; }
        { wantedBy = [ ]; }
      ];
  ruleProblems =
    c:
    lib.optional (notesRules c != [ rule ])
      "acer's assistant-port table holds ${builtins.toJSON (notesRules c)} for the notes listener, not exactly the one rule `${rule}`"
    ++ lib.optional (
      c.systemd.services.assistant-port-firewall.serviceConfig.ExecStart != load c
      || c.systemd.services.assistant-port-firewall.serviceConfig.ExecReload != load c
      || c.systemd.services.assistant-port-firewall.wantedBy != [ "multi-user.target" ]
    ) "acer's assistant-port-firewall.service does not load homelab.assistant.portTable at boot";
  rewritten =
    f:
    with' acer {
      homelab.assistant.portTable = acer.pkgs.writeText "assistant-port.nft" (
        lib.concatStringsSep "\n" (f (lib.splitString "\n" acer.config.homelab.assistant.portTable.text))
      );
    };
  dropped = rewritten (lib.filter (l: !lib.hasInfix rule l));
  widened = rewritten (
    map (lib.replaceStrings [ "{ root, assistant }" ] [ "{ root, assistant, caddy }" ])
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
          assert lib.assertMsg (ruleProblems acer.config == [ ]) (
            "assistant-notes-eval: " + lib.concatStringsSep "; " (ruleProblems acer.config)
          );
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
              && notesOnly both == notesOnly acer.config
              && lib.elem "github" (map (c: c.info.id) (connections both))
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
        assistant-notes-eval-rule-seed =
          assert lib.assertMsg
            (
              lib.any (lib.hasInfix rule) (ruleProblems dropped)
              && lib.any (lib.hasInfix rule) (ruleProblems widened)
              && lib.all (
                c: lib.any (lib.hasInfix "does not load homelab.assistant.portTable") (ruleProblems c)
              ) unloaded
              &&
                dropped.systemd.services.assistant-port-firewall.serviceConfig.ExecStart
                != acer.config.systemd.services.assistant-port-firewall.serviceConfig.ExecStart
            )
            "assistant-notes-eval-rule-seed: acer's assistant-port table without the notes listener's rule, or with it admitting caddy too, passes assistant-notes-eval without naming `${rule}`, or assistant-port-firewall.service not loading it on start, reload or boot passes";
          pkgs.writeText "assistant-notes-eval-rule-seed" "ok";
        assistant-notes-eval-dir-seed =
          assert lib.assertMsg
            (secondDir.systemd.services.assistant-notes.serviceConfig.ExecStart != execStart)
            "assistant-notes-eval-dir-seed: a second allowed directory in assistant-notes' start command passes the exact ExecStart comparison";
          pkgs.writeText "assistant-notes-eval-dir-seed" "ok";
        live-check-assistant-notes =
          let
            ssh = pkgs.writers.writePython3 "ssh" { flakeIgnore = [ "E501" ]; } ''
              import json
              import os
              import shlex
              import sys

              args = shlex.split(sys.argv[-1])
              if "-d" not in args:
                  print("000 7")
                  sys.exit(0)
              call = json.loads(args[args.index("-d") + 1])
              dirs = [d for d in os.environ["DIRS"].split(",") if d]
              tool = call["params"].get("name")
              if call["method"] == "tools/list":
                  result = {"tools": [{"name": n} for n in json.loads('${builtins.toJSON acer.config.homelab.assistant.toolServers.notes.functions}') + ["list_allowed_directories"]]}
              elif tool == "list_allowed_directories":
                  result = {"content": [{"type": "text", "text": "Allowed directories:\n" + "\n".join(dirs)}]}
              elif any(call["params"]["arguments"]["path"].startswith(d + "/") for d in dirs) and not os.environ.get("UNREADABLE"):
                  result = {"content": [{"type": "text", "text": "Opt-in remember me"}]}
              else:
                  result = {"content": [{"type": "text", "text": "Access denied - path outside allowed directories"}], "isError": True}
              print("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}))
            '';
          in
          pkgs.runCommand "live-check-assistant-notes" { } ''
            cp ${lib.getExe config.flake.liveChecks.acer-swift.assistant-notes} check
            chmod +w check
            substituteInPlace check --replace-fail ${lib.getExe' pkgs.openssh "ssh"} ${ssh}
            DIRS=/nix/store/00000000000000000000000000000000-assistant-notes ${pkgs.python3.interpreter} check host
            DIRS=/nix/store/11111111111111111111111111111111-assistant-notes ${pkgs.python3.interpreter} check host
            for env in DIRS= DIRS=/nix/store/a-assistant-notes,/var "DIRS=/nix/store/a-assistant-notes UNREADABLE=1"; do
              if env $env ${pkgs.python3.interpreter} check host; then exit 1; fi
            done
            touch $out
          '';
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
