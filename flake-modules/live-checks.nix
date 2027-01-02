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
  navMetrics =
    pkgs: ssh:
    pkgs.writers.writePython3Bin "nav-metrics" { flakeIgnore = [ "E501" ]; } ''
      import subprocess
      import sys

      PROM = "/var/lib/nav-metrics/nav.prom"
      out = subprocess.run(
          ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes",
           f"deploy@{sys.argv[1]}",
           f"sudo systemctl start nav-metrics.service && stat -c '%a %Y' {PROM} && stat -c %Y /run/current-system && grep '^agent_nav_collector_section_failed' {PROM}"],
          capture_output=True, text=True, timeout=280, check=True,
      ).stdout.splitlines()
      mode, written = out[0].split()
      assert mode == "644" and int(written) >= int(out[1]), out
      assert sorted(out[2:]) == sorted(f'agent_nav_collector_section_failed{{section="{s}"}} 0' for s in ("scan", "stretches", "misses", "rereads", "cost")), out
    '';
  textfileWriters =
    pkgs: ssh: adguard:
    pkgs.writers.writePython3Bin "textfile-writers" { flakeIgnore = [ "E501" ]; } ''
      import subprocess
      import sys

      ADGUARD = ${if adguard then "True" else "False"}
      FILES = ["/run/journal-metrics/journal.prom", "/run/node-exporter-textfile/nixos.prom"] + (["/run/node-exporter-textfile/adguard.prom"] if ADGUARD else [])
      units = "journal-metrics.service" + (" adguard-textfile.service" if ADGUARD else "")
      done = subprocess.run(
          ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes",
           f"deploy@{sys.argv[1]}",
           f"sudo systemctl start {units} && stat -c '%a %Y' {' '.join(FILES)} && stat -c %Y /run/current-system && readlink /run/current-system && cat {' '.join(FILES)}"],
          capture_output=True, text=True, timeout=120, check=False,
      )
      assert done.returncode == 0, (done.returncode, done.stderr)
      out = done.stdout.splitlines()
      n = len(FILES)
      stats = [line.split() for line in out[:n]]
      switch = int(out[n])
      toplevel = out[n + 1].rsplit("/", 1)[-1].split("-", 1)[0]
      body = out[n + 2:]
      assert [m for m, _ in stats] == ["644"] * n, out
      assert int(stats[0][1]) >= switch and "homelab_journal_metrics_collection_success 1" in body, out
      info = [line for line in body if line.startswith("homelab_nixos_info{")]
      assert len(info) == 1 and f'toplevel="{toplevel}"}}' in info[0], out
      assert not [line for line in body if line.startswith("homelab_nixos_textfile_failed")], out
      assert not ADGUARD or (int(stats[2][1]) >= switch and "homelab_dns_up 1" in body), out
    '';
  backupShipping =
    pkgs: ssh: shipping:
    pkgs.writers.writePython3Bin "backup-shipping" { flakeIgnore = [ "E501" ]; } ''
      import subprocess
      import sys

      SHIPPING = ${if shipping then "True" else "False"}
      FILES = ["/run/node-exporter-textfile/backup.prom"] + (["/var/lib/shipping-metrics/shipping.prom"] if SHIPPING else [])
      units = "backup-metrics.service" + (" shipping-metrics.service" if SHIPPING else "")
      done = subprocess.run(
          ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=yes",
           f"deploy@{sys.argv[1]}",
           f"sudo systemctl start {units} && stat -c '%a %Y' {' '.join(FILES)} && stat -c %Y /run/current-system && cat {' '.join(FILES)}"],
          capture_output=True, text=True, timeout=330, check=False,
      )
      assert done.returncode == 0, (done.returncode, done.stderr)
      out = done.stdout.splitlines()
      n = len(FILES)
      stats = [line.split() for line in out[:n]]
      switch = int(out[n])
      body = out[n + 1:]
      assert [m for m, _ in stats] == ["644"] * n and all(int(t) >= switch for _, t in stats), out
      assert len([line for line in body if line.startswith("homelab_backup_collector_last_success_timestamp_seconds ")]) == 1, out
      assert [line for line in body if line.startswith("homelab_backup_metadata_available{")], out
      assert not SHIPPING or "shipping_collector_authenticated 1" in body, out
    '';
  assistantModelsBound = 60;
  assistantModels =
    pkgs: ssh: bound: listen:
    pkgs.writers.writePython3Bin "assistant-models" { flakeIgnore = [ "E501" ]; } ''
      import json
      import shlex
      import subprocess
      import sys

      BOUND = ${toString bound}
      ATTEMPT = BOUND // 6
      DELAY = BOUND // 12
      RETRY_TIME = BOUND - ATTEMPT - DELAY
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
              ["${ssh}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               f"deploy@{sys.argv[1]}", script],
              capture_output=True, text=True, timeout=BOUND + 5, check=True,
          ).stdout


      remote("systemctl is-active --quiet assistant.service")
      rows = json.loads(remote(f"sudo ${acer.pkgs.python3.interpreter} -I -c {shlex.quote(QUERY)} {shlex.quote(json.dumps(IDS))}"))
      assert sorted(rows) == [[i, 1, "open-webui-declarative"] for i in IDS], rows
      probes = " --next ".join(
          f"-s -o /dev/null -w {shlex.quote(i + ' %{http_code}' + chr(10))} -m {ATTEMPT} --retry {RETRY_TIME // DELAY} --retry-delay {DELAY} --retry-max-time {RETRY_TIME} --retry-connrefused -X POST -H 'Content-Type: application/json' "
          f"-d {shlex.quote(json.dumps({'id': i}))} http://127.0.0.1:${toString listen}/api/v1/models/model/delete"
          for i in IDS
      )
      codes = sorted(line.split() for line in remote(f"sudo curl --parallel {probes}").splitlines())
      assert codes == [[i, "401"] for i in sorted(IDS)], codes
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
        live-check-nav-metrics =
          let
            check = lib.getExe (
              navMetrics pkgs (pkgs.writeScript "ssh" "#!${pkgs.runtimeShell}\nprintf %s \"$REPLY\"\n")
            );
            sections = lib.concatMapStrings (s: "agent_nav_collector_section_failed{section=\"${s}\"} 0\n") [
              "scan"
              "stretches"
              "misses"
              "rereads"
              "cost"
            ];
          in
          pkgs.runCommand "live-check-nav-metrics" { } ''
            REPLY=$'644 200\n100\n${sections}' ${check} host
            for reply in $'600 200\n100\n${sections}' $'644 99\n100\n${sections}' $'644 200\n100\n${
              lib.replaceStrings [ "\"cost\"} 0" ] [ "\"cost\"} 1" ] sections
            }' $'644 200\n100\n${lib.removeSuffix "agent_nav_collector_section_failed{section=\"cost\"} 0\n" sections}' ""; do
              if REPLY="$reply" ${check} host; then echo "nav-metrics: passed on $reply" >&2; exit 1; fi
            done
            touch $out
          '';
        live-check-textfile-writers =
          let
            ssh = pkgs.writeScript "ssh" "#!${pkgs.runtimeShell}\nprintf %s \"$REPLY\"\n";
            check = adguard: lib.getExe (textfileWriters pkgs ssh adguard);
            journal = "homelab_journal_metrics_collection_success 1\n";
            nixos = "homelab_nixos_info{version=\"26.11\",toplevel=\"abc\"} 1\nhomelab_nixos_generation 7\n";
            good = "644 200\n644 90\n100\n/nix/store/abc-nixos-system-host\n${journal}${nixos}";
            dns = "homelab_dns_up 1\n";
            lenovo = "644 200\n644 90\n644 150\n100\n/nix/store/abc-nixos-system-host\n${journal}${nixos}${dns}";
          in
          pkgs.runCommand "live-check-textfile-writers" { } ''
            REPLY=$'${good}' ${check false} host
            REPLY=$'${lenovo}' ${check true} host
            for reply in $'${lib.replaceStrings [ "644 200" ] [ "600 200" ] good}' $'${
              lib.replaceStrings [ "644 90" ] [ "600 90" ] good
            }' $'${lib.replaceStrings [ "644 200" ] [ "644 99" ] good}' $'${
              lib.replaceStrings [ "success 1" ] [ "success 0" ] good
            }' $'${lib.replaceStrings [ "toplevel=\"abc\"" ] [ "toplevel=\"old\"" ] good}' $'${
              lib.replaceStrings [ nixos ] [ "" ] good
            }' $'${good}homelab_nixos_textfile_failed{reason="version-unreadable"} 1\n' $'${good}${lib.head (lib.splitString "\n" nixos)}\n' ""; do
              if REPLY="$reply" ${check false} host; then echo "textfile-writers: passed on $reply" >&2; exit 1; fi
            done
            for reply in $'${lib.replaceStrings [ "644 150" ] [ "600 150" ] lenovo}' $'${
              lib.replaceStrings [ "644 150" ] [ "644 99" ] lenovo
            }' $'${lib.replaceStrings [ dns ] [ "homelab_dns_up 0\n" ] lenovo}' $'${good}'; do
              if REPLY="$reply" ${check true} host; then echo "textfile-writers adguard: passed on $reply" >&2; exit 1; fi
            done
            touch $out
          '';
        live-check-backup-shipping =
          let
            ssh = pkgs.writeScript "ssh" "#!${pkgs.runtimeShell}\nprintf %s \"$REPLY\"\nexit \"\${CODE:-0}\"\n";
            check = shipping: lib.getExe (backupShipping pkgs ssh shipping);
            backup = "homelab_backup_metadata_available{backup=\"a\",validation=\"archive_list\"} 1\nhomelab_backup_collector_last_success_timestamp_seconds 150\n";
            good = "644 200\n100\n${backup}";
            lenovo = "644 200\n644 210\n100\n${backup}shipping_collector_authenticated 1\n";
          in
          pkgs.runCommand "live-check-backup-shipping" { } ''
            REPLY=$'${good}' ${check false} host
            REPLY=$'${lenovo}' ${check true} host
            if CODE=1 REPLY=$'${good}' ${check false} host; then echo "backup-shipping: passed on a failed remote command" >&2; exit 1; fi
            for reply in $'${lib.replaceStrings [ "644 200" ] [ "600 200" ] good}' $'${
              lib.replaceStrings [ "644 200" ] [ "644 99" ] good
            }' $'${
              lib.replaceStrings [ "homelab_backup_collector_last_success_timestamp_seconds 150\n" ] [ "" ] good
            }' $'${
              lib.replaceStrings [ "homelab_backup_metadata_available{" ] [ "x{" ] good
            }' $'${good}homelab_backup_collector_last_success_timestamp_seconds 160\n' ""; do
              if REPLY="$reply" ${check false} host; then echo "backup-shipping: passed on $reply" >&2; exit 1; fi
            done
            for reply in $'${lib.replaceStrings [ "644 210" ] [ "600 210" ] lenovo}' $'${
              lib.replaceStrings [ "644 210" ] [ "644 99" ] lenovo
            }' $'${lib.replaceStrings [ "authenticated 1" ] [ "authenticated 0" ] lenovo}' $'${good}'; do
              if REPLY="$reply" ${check true} host; then echo "backup-shipping shipping: passed on $reply" >&2; exit 1; fi
            done
            touch $out
          '';
        live-check-assistant-models =
          let
            ssh = pkgs.writeScript "ssh" "#!${pkgs.runtimeShell}\nexec \"$FAKE_SSH\" \"$@\"\n";
            check = bound: lib.getExe (assistantModels pkgs ssh bound 18095);
          in
          pkgs.runCommand "live-check-assistant-models"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.curl
              ];
            }
            ''
              python3 -I ${../scripts/test-live-check-assistant-models.py} ${check 12} 12 ${check assistantModelsBound} 18095
              touch $out
            '';
      };
    };

  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    let
      host-healthy = hostHealthy pkgs (lib.getExe' pkgs.openssh "ssh");
      nav-metrics = navMetrics pkgs (lib.getExe' pkgs.openssh "ssh");
      textfile-writers = textfileWriters pkgs (lib.getExe' pkgs.openssh "ssh") false;
    in
    {
      black-pi = { inherit host-healthy textfile-writers; };
      msi-ms7758 = { inherit host-healthy nav-metrics textfile-writers; };
      asus-b460m = { inherit host-healthy nav-metrics textfile-writers; };
      acer-swift = {
        inherit host-healthy nav-metrics textfile-writers;
        backup-shipping = backupShipping pkgs (lib.getExe' pkgs.openssh "ssh") false;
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
        assistant-models = assistantModels pkgs (lib.getExe' pkgs.openssh "ssh") assistantModelsBound port;
        assistant-maps = pkgs.writers.writePython3Bin "assistant-maps" { flakeIgnore = [ "E501" ]; } ''
          import json
          import shlex
          import subprocess
          import sys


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
          found = rpc("tools/call", {"name": "search_places", "arguments": {"query": "Uppsala", "limit": 1}})
          pins = found["_meta"]["map"]["pins"]
          assert found["content"][0]["text"].startswith("1. Uppsala, SE") and [p["name"] for p in pins] == ["Uppsala"], found
          assert abs(pins[0]["lat"] - 59.86) < 0.1 and abs(pins[0]["lon"] - 17.64) < 0.1, pins
          peak, cap = remote(
              "systemctl show -P MemoryPeak assistant-maps.slice; systemctl show -P MemoryMax assistant-maps.slice"
          ).split()
          assert int(peak) < int(cap) * 9 // 10, (peak, cap)
        '';
        assistant-notes = pkgs.writers.writePython3Bin "assistant-notes" { flakeIgnore = [ "E501" ]; } ''
          import json
          import shlex
          import subprocess
          import sys


          def remote(script):
              return subprocess.run(
                  ["${lib.getExe' pkgs.openssh "ssh"}", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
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
        inherit host-healthy nav-metrics;
        textfile-writers = textfileWriters pkgs (lib.getExe' pkgs.openssh "ssh") true;
        backup-shipping = backupShipping pkgs (lib.getExe' pkgs.openssh "ssh") true;
        factory-outcomes = pkgs.writeScriptBin "factory-outcomes" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2 }
          $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
          $1 == "factory_outcomes_source_failed{source=\"nixos-config\"}" && $2 == 1 { bad = 1 }
          END { exit !(last != "" && systime() - last <= 900 && !bad) }
        '';
        github-rate = pkgs.writeScriptBin "github-rate" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN {
            if (system("${lib.getExe' pkgs.openssh "ssh"} -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes deploy@" ARGV[1] " sudo systemctl start factory-outcomes.service") != 0) exit
            ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2
          }
          $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
          $1 == "factory_github_rate_read_up" { up = $2 }
          match($1, /^factory_github_rate_(remaining|limit)\{resource="(core|graphql)"\}$/, m) && $2 >= 0 { seen[m[1] m[2]] = 1 }
          END { exit !(last != "" && systime() - last <= 900 && up == "1" && length(seen) == 4) }
        '';
        hold-reasons = pkgs.writeScriptBin "hold-reasons" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN {
            if (system("${lib.getExe' pkgs.openssh "ssh"} -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes deploy@" ARGV[1] " sudo systemctl start factory-outcomes.service") != 0) exit
            ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2
          }
          $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
          match($1, /^factory_hold_items\{reason="([a-z-]+)",repo="nixos-config"\}$/, m) && $2 >= 0 { held[m[1]] = 1 }
          match($1, /^factory_state_unlinked_items\{repo="nixos-config",state="([a-z_]+)"\}$/, m) && $2 >= 0 { unlinked[m[1]] = 1 }
          END { exit !(last != "" && systime() - last <= 900 && length(held) == 9 && length(unlinked) == 7) }
        '';
        factory-pick = pkgs.writeScriptBin "factory-pick" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/herdr-metrics/factory-pick.prom"; ARGC = 2 }
          $1 == "factory_pick_last_success_timestamp_seconds" { last = $2 }
          END { exit !(last != "" && systime() - last <= 2400) }
        '';
        claude-plan = pkgs.writeScriptBin "claude-plan" ''
          #!${lib.getExe pkgs.gawk} -f
          @load "filefuncs"
          BEGIN {
            if (system("XDG_RUNTIME_DIR=/run/user/$(${lib.getExe' pkgs.coreutils "id"} -u) ${lib.getExe' pkgs.systemd "systemctl"} --user start usage-reset-pages.service") != 0) exit
            ARGV[1] = "/var/lib/claude-plan-metrics/claude-plan.prom"; ARGC = 2
            if (stat(ARGV[1], st) != 0 || systime() - st["mtime"] > 900) { stale = 1; exit }
          }
          $1 == "claude_plan_reading_up" && $2 == 1 { up = 1 }
          $1 ~ /^claude_plan_used_ratio\{window="seven_day"\}$/ { weekly = 1 }
          $1 ~ /^claude_plan_resets_at_timestamp_seconds\{window="seven_day"\}$/ && $2 > systime() { open = 1 }
          END { exit stale || !(up && weekly && open) }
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
