{
  config,
  lib,
  withSystem,
  ...
}:
let
  inherit (config.flake.nixosConfigurations.acer-swift.pkgs) openWebui;
  acer = config.flake.nixosConfigurations.acer-swift;
  inherit (acer.config.homelab.assistant) speech port models;
  inherit (acer.config.homelab.assistant.toolServers) maps notes;
  lenovo = config.flake.nixosConfigurations.lenovo;
  notesListener = lenovo.config.sam.fleet.listeners.assistant-notes;
  database = "${acer.config.systemd.services.assistant.environment.DATA_DIR}/webui.db";
  runForks = lib.attrNames (lib.filterAttrs (_: f: f.run) (import ../lib/forks.nix).forks);
  hostHealthy =
    pkgs: ssh:
    pkgs.writers.writePython3Bin "host-healthy" { flakeIgnore = [ "E501" ]; } ''
      import subprocess
      import sys

      out = subprocess.run(
          ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes",
           f"deploy@{sys.argv[1]}", "systemctl --failed --no-legend --plain; systemctl is-system-running"],
          capture_output=True, text=True, timeout=60, check=False,
      ).stdout
      assert out.splitlines() == ["running"], out
    '';
  acerNotes =
    pkgs: ssh:
    pkgs.writers.writePython3Bin "assistant-notes" { flakeIgnore = [ "E501" ]; } ''
      import json
      import shlex
      import subprocess
      import sys


      def remote(script):
          return subprocess.run(
              ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               f"deploy@{sys.argv[1]}", script],
              capture_output=True, text=True, timeout=60, check=True,
          ).stdout


      def rpc(method, params):
          body = shlex.quote(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
          out = remote(
              "sudo curl -fsS -m 20 -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' "
              f"-H 'MCP-Protocol-Version: 2025-06-18' -d {body} ${notes.url}"
          )
          if "data:" in out:
              out = "\n".join(line[5:] for line in out.splitlines() if line.startswith("data:"))
          return json.loads(out)["result"]


      tools = sorted(t["name"] for t in rpc("tools/list", {})["tools"])
      assert set(json.loads('${builtins.toJSON notes.functions}')) <= set(tools) and "write_file" not in tools, tools
      allowed = rpc("tools/call", {"name": "list_allowed_directories", "arguments": {}})
      dirs = [line.strip() for line in allowed["content"][0]["text"].split("\n\n")[0].splitlines()[1:] if line.strip()]
      assert not allowed.get("isError") and len(dirs) == 1, str(allowed)[:300]
      read = rpc("tools/call", {"name": "read_text_file", "arguments": {"path": f"{dirs[0]}/nixos-config/docs/adr/0102-authentik-opt-in-remember-me.md"}})
      assert not read.get("isError") and "remember" in json.dumps(read).lower(), str(read)[:300]
      code = remote("curl -s -o /dev/null -w '%{http_code}' -m 10 ${notes.url}; echo \" $?\"").split()
      assert code[-1] == "7", code
    '';
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        live-check-host-healthy =
          let
            check = lib.getExe (
              hostHealthy pkgs (pkgs.writeScript "ssh" "#!${pkgs.runtimeShell}\nprintf %s \"$HEALTH\"\n")
            );
          in
          pkgs.runCommand "live-check-host-healthy" { } ''
            HEALTH=$'running\n' ${check} host
            for reply in $'degraded\n' $'foo.service loaded failed failed Foo\nrunning\n' ""; do
              if HEALTH="$reply" ${check} host; then exit 1; fi
            done
            touch $out
          '';
        live-check-assistant-notes =
          let
            server = pkgs.writers.writePython3 "ssh" { flakeIgnore = [ "E501" ]; } ''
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
                  result = {"tools": [{"name": n} for n in json.loads('${builtins.toJSON notes.functions}') + ["list_allowed_directories"]]}
              elif tool == "list_allowed_directories":
                  result = {"content": [{"type": "text", "text": "Allowed directories:\n" + "\n".join(dirs)}]}
              elif any(call["params"]["arguments"]["path"].startswith(d + "/") for d in dirs) and not os.environ.get("UNREADABLE"):
                  result = {"content": [{"type": "text", "text": "Opt-in remember me"}]}
              else:
                  result = {"content": [{"type": "text", "text": "Access denied - path outside allowed directories"}], "isError": True}
              print("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}))
            '';
            check = lib.getExe (acerNotes pkgs server);
          in
          pkgs.runCommand "live-check-assistant-notes" { } ''
            DIRS=/nix/store/00000000000000000000000000000000-assistant-notes ${check} host
            DIRS=/nix/store/11111111111111111111111111111111-assistant-notes ${check} host
            for env in DIRS= DIRS=/nix/store/a-assistant-notes,/var "DIRS=/nix/store/a-assistant-notes UNREADABLE=1"; do
              if env $env ${check} host; then exit 1; fi
            done
            touch $out
          '';
      };
    };

  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    let
      host-healthy = hostHealthy pkgs (lib.getExe' pkgs.openssh "ssh");
    in
    {
      black-pi = { inherit host-healthy; };
      msi-ms7758 = { inherit host-healthy; };
      asus-b460m = { inherit host-healthy; };
      acer-swift = {
        inherit host-healthy;
        open-webui = pkgs.writers.writePython3Bin "open-webui" { flakeIgnore = [ "E501" ]; } ''
          import subprocess
          import sys

          script = (
              "systemctl is-active --quiet assistant.service && "
              "tr \\\\0 \\  < /proc/$(systemctl show -P MainPID assistant.service)/cmdline"
          )
          out = subprocess.run(
              ["${lib.getExe' pkgs.openssh "ssh"}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               f"deploy@{sys.argv[1]}", script],
              capture_output=True, text=True, timeout=60, check=True,
          ).stdout
          assert "${openWebui}/" in out, out
        '';
        assistant-speech = pkgs.writers.writePython3Bin "assistant-speech" { flakeIgnore = [ "E501" ]; } ''
          import json
          import shlex
          import subprocess
          import sys


          def remote(script):
              return subprocess.run(
                  ["${lib.getExe' pkgs.openssh "ssh"}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                   f"deploy@{sys.argv[1]}", script],
                  capture_output=True, text=True, timeout=120, check=True,
              ).stdout


          for voice, text in {
              "en_US-ljspeech-medium": "This is the assistant speaking.",
              "sv_SE-nst-medium": "Det här är assistenten som talar.",
          }.items():
              body = json.dumps({"input": text, "voice": voice})
              out = remote(
                  f"sudo curl -fsS -m 60 -H 'Content-Type: application/json' -d {shlex.quote(body)} "
                  "http://127.0.0.1:${toString speech.port}/v1/audio/speech | { head -c 4; wc -c; }"
              )
              assert out.startswith("RIFF") and int(out[4:]) > 20000, (voice, out[:40])
          peak, cap = remote(
              "systemctl show -P MemoryPeak assistant-speech.slice; systemctl show -P MemoryMax assistant-speech.slice"
          ).split()
          assert int(peak) < int(cap) * 9 // 10, (peak, cap)
        '';
        assistant-models = pkgs.writers.writePython3Bin "assistant-models" { flakeIgnore = [ "E501" ]; } ''
          import json
          import shlex
          import subprocess
          import sys

          IDS = json.loads('${builtins.toJSON (lib.attrNames models)}')
          QUERY = (
              "import json, sqlite3, sys; "
              "db = sqlite3.connect('file:${database}?mode=ro', uri=True); "
              "ids = json.loads(sys.argv[1]); "
              "rows = db.execute('SELECT id, is_active, json_extract(meta, \\'$.managed_by\\') FROM model WHERE id IN (%s)' % ','.join('?' * len(ids)), ids).fetchall(); "
              "print(json.dumps(rows))"
          )


          def remote(script):
              return subprocess.run(
                  ["${lib.getExe' pkgs.openssh "ssh"}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                   f"deploy@{sys.argv[1]}", script],
                  capture_output=True, text=True, timeout=150, check=True,
              ).stdout


          remote("systemctl is-active --quiet assistant.service")
          rows = json.loads(remote(f"sudo ${acer.pkgs.python3.interpreter} -I -c {shlex.quote(QUERY)} {shlex.quote(json.dumps(IDS))}"))
          assert sorted(rows) == [[i, 1, "open-webui-declarative"] for i in IDS], rows
          for i in IDS:
              body = shlex.quote(json.dumps({"id": i}))
              code = remote(
                  f"sudo curl -s -o /dev/null -w '%{{http_code}}' -m 20 --retry 18 --retry-delay 5 --retry-max-time 90 --retry-connrefused -X POST -H 'Content-Type: application/json' "
                  f"-d {body} http://127.0.0.1:${toString port}/api/v1/models/model/delete"
              )
              assert code == "401", (i, code)
        '';
        assistant-maps = pkgs.writers.writePython3Bin "assistant-maps" { flakeIgnore = [ "E501" ]; } ''
          import json
          import shlex
          import subprocess
          import sys

          OFF = "Maps is not configured: no geocoding provider is set, so no place was looked up and nothing left the server."


          def remote(script):
              return subprocess.run(
                  ["${lib.getExe' pkgs.openssh "ssh"}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                   f"deploy@{sys.argv[1]}", script],
                  capture_output=True, text=True, timeout=60, check=True,
              ).stdout


          def rpc(method, params):
              body = shlex.quote(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
              return json.loads(remote(
                  "sudo curl -fsS -m 20 -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' "
                  f"-H 'MCP-Protocol-Version: 2025-06-18' -d {body} ${maps.url}"
              ))["result"]


          remote("systemctl is-active --quiet assistant-maps.service")
          tools = sorted(t["name"] for t in rpc("tools/list", {})["tools"])
          assert tools == sorted(json.loads('${builtins.toJSON maps.functions}')), tools
          trip = rpc("tools/call", {"name": "plan_trip", "arguments": {"trip": "live check", "stops": [{"place": "Stockholm"}, {"place": "Uppsala"}]}})
          assert trip["content"][0]["text"] == OFF and trip["_meta"]["map"]["pins"] == [], trip
          peak, cap = remote(
              "systemctl show -P MemoryPeak assistant-maps.slice; systemctl show -P MemoryMax assistant-maps.slice"
          ).split()
          assert int(peak) < int(cap) * 9 // 10, (peak, cap)
        '';
        assistant-notes = acerNotes pkgs (lib.getExe' pkgs.openssh "ssh");
      };
      lenovo = {
        assistant-notes = pkgs.writers.writePython3Bin "assistant-notes" { flakeIgnore = [ "E501" ]; } ''
          import subprocess


          def run(*argv):
              return subprocess.run(argv, capture_output=True, text=True, timeout=60, check=True).stdout


          SYSTEMCTL = "${lib.getExe' pkgs.systemd "systemctl"}"
          run(SYSTEMCTL, "is-active", "--quiet", "assistant-notes.service")
          listen = [line.split()[3] for line in run("${lib.getExe' pkgs.iproute2 "ss"}", "-Htln", "sport = :${toString notesListener.port}").splitlines()]
          assert listen == ["${
            lenovo.config.sam.fleet.hosts.${notesListener.host}.address
          }:${toString notesListener.port}"], listen
          peak, cap = (run(SYSTEMCTL, "show", "-P", p, "assistant-notes.slice").strip() for p in ("MemoryPeak", "MemoryMax"))
          assert int(peak) < int(cap) * 9 // 10, (peak, cap)
        '';
        inherit host-healthy;
        factory-outcomes = pkgs.writeScriptBin "factory-outcomes" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2 }
          $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
          $1 == "factory_outcomes_source_failed{source=\"nixos-config\"}" && $2 == 1 { bad = 1 }
          END { exit !(last != "" && systime() - last <= 900 && !bad) }
        '';
        factory-pick = pkgs.writeScriptBin "factory-pick" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/herdr-metrics/factory-pick.prom"; ARGC = 2 }
          $1 == "factory_pick_last_success_timestamp_seconds" { last = $2 }
          END { exit !(last != "" && systime() - last <= 2400) }
        '';
        fork-metrics = pkgs.writeScriptBin "fork-metrics" ''
          #!${lib.getExe pkgs.gawk} -f
          @load "filefuncs"
          BEGIN {
            ARGV[1] = "/var/lib/fork-metrics/fork.prom"; ARGC = 2
            if (stat(ARGV[1], st) != 0 || systime() - st["mtime"] > 7200) { stale = 1; exit }
          }
          match($0, /^(fork_behind_commits|fork_ahead_commits|fork_last_sync_timestamp_seconds)\{fork="([^"]+)"/, m) { seen[m[2] " " m[1]] = 1 }
          END {
            if (stale) exit 1
            split("${toString runForks}", forks, " ")
            for (i in forks) {
              if (!((forks[i] " fork_behind_commits") in seen && (forks[i] " fork_ahead_commits") in seen && (forks[i] " fork_last_sync_timestamp_seconds") in seen)) exit 1
            }
          }
        '';
      };
    }
  );
}
