{
  config,
  lib,
  withSystem,
  ...
}:
let
  inherit (config.flake.nixosConfigurations.acer-swift.pkgs) openWebui;
  inherit (config.flake.nixosConfigurations.acer-swift.config.homelab.assistant) speech;
  runForks = lib.attrNames (lib.filterAttrs (_: f: f.run) (import ../lib/forks.nix).forks);
in
{
  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    {
      acer-swift.open-webui = pkgs.writers.writePython3Bin "open-webui" { flakeIgnore = [ "E501" ]; } ''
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
      acer-swift.assistant-speech =
        pkgs.writers.writePython3Bin "assistant-speech" { flakeIgnore = [ "E501" ]; }
          ''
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
      lenovo = {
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
