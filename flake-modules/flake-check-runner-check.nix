{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  start = acer.systemd.services.flake-check.serviceConfig.ExecStart;
  msiConfig = config.flake.nixosConfigurations.msi-ms7758.config;
  msi = msiConfig.systemd;
  sw = "/run/current-system/sw";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        flake-check-runner =
          assert lib.assertMsg
            (
              acer.nix.settings.builders == "@/run/nix-builders/machines"
              && lib.hasInfix " --in-window asus-b460m --in-window black-pi --builders /run/nix-builders/machines" start
            )
            "flake-check-runner: acer's gate builds asus and black-pi only in msi's builder window, the machines file its nix builders setting names (${start})";
          assert lib.assertMsg
            (!lib.hasInfix "flock" start && lib.hasInfix " --lock /run/work-locks/heavy-work.lock" start)
            "flake-check-runner: acer's ExecStart must not hold the heavy-work lock for the whole run; the runner takes it once itself (--lock) (${start})";
          assert lib.assertMsg
            (acer.systemd.timers.flake-check.timerConfig.OnCalendar == "*-*-* 05,13,21:20:00")
            "flake-check-runner: acer's scheduled gate fires every 8 h, so a red main is seen within 8 h plus the run (#1928), and at 05:20 and 13:20 so a result lands before the morning deploys and the last weekday ones";
          assert lib.assertMsg
            (
              msi.timers.morning-gate.timerConfig.OnCalendar == "Mon-Fri 11:05:00"
              && lib.hasInfix " --max-jobs 1 --light-lock /run/work-locks/light-work.lock --lock /run/work-locks/heavy-work.lock" msi.services.morning-gate.serviceConfig.ExecStart
            )
            "flake-check-runner: msi's morning lane runs at 11:05, five minutes into its power window, under its light and heavy work locks with --max-jobs 1 (#2514, #2546)";
          assert lib.assertMsg
            (
              lib.getAttrs [
                "Slice"
                "OOMScoreAdjust"
                "Nice"
                "MemoryHigh"
                "MemoryMax"
              ] msi.services.morning-gate.serviceConfig == {
                Slice = "heavy.slice";
                OOMScoreAdjust = 600;
                Nice = 10;
                MemoryHigh = "8G";
                MemoryMax = "9G";
              }
            )
            "flake-check-runner: msi's morning-gate runs in heavy.slice at the gate's OOM score and Nice, capped at 9G, though msi's heavy.slice (5G, shared with nix-daemon) binds first (#2546, #2469)";
          assert lib.assertMsg
            (
              lib.elem sw acer.systemd.services.flake-check.path
              && lib.elem sw msi.services.morning-gate.path
              && lib.elem msiConfig.programs.ssh.package msiConfig.environment.systemPackages
            )
            "flake-check-runner: msi's morning-gate path carries ${sw}, as acer's flake-check.service does, so git's https-to-ssh rewrite finds ssh (#2538)";
          assert lib.assertMsg (!acer.systemd.services.flake-check.restartIfChanged)
            "flake-check-runner: an acer deploy must never stop or start a running gate; the next timer run picks the new unit up (#2424)";
          pkgs.runCommand "flake-check-runner" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-flake-check.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/flake-check/package.nix { })
            } ${../modules/homelab/flake-check.nix} ${../scripts/fixtures/gate-step-deferred.jsonl}
            PYTHONPATH=$PWD python3 ${../scripts/test-flake-check-morning.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/flake-check/package.nix { })
            }
            touch $out
          '';
      };
    };
}
