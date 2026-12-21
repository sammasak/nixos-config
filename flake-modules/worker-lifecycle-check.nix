{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  unit = lenovo.systemd.services.worker-lifecycle.serviceConfig;
  timer = lenovo.systemd.timers.worker-lifecycle.timerConfig;
  expect = name: ok: lib.assertMsg ok "worker-lifecycle: ${name}";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-lifecycle =
          assert expect "lenovo ticks every 5 min as the owner, no catch-up" (
            timer.OnCalendar == "*:0/5" && timer.Persistent == false && unit.User == "lukas"
          );
          assert expect
            "the policy ships as a dry run: no --apply until the owner flips homelab.workerLifecycle.apply"
            (!lenovo.homelab.workerLifecycle.apply && !(lib.hasInfix "--apply" unit.ExecStart));
          assert expect
            "every Herdr machine is a host with its own fleet power window: acer none, msi Mon-Fri, asus off every day"
            (
              lenovo.homelab.workerLifecycle.hosts == [
                {
                  name = "acer-swift";
                  target = "acer-swift";
                  window = null;
                }
                {
                  name = "msi-ms7758";
                  target = "msi-ms7758";
                  window = {
                    wake = "Mon-Fri 08:30";
                    off = "Mon-Fri 21:00";
                  };
                }
                {
                  name = "asus-b460m";
                  target = "asus-b460m";
                  window = {
                    wake = "Mon-Fri 08:30";
                    off = "*-*-* 21:00";
                  };
                }
              ]
              && lib.hasInfix (lib.escapeShellArg (builtins.toJSON lenovo.homelab.workerLifecycle.hosts)) unit.ExecStart
            );
          assert expect "observe and freeze/thaw only: no deploy repo, no PR reads, no stop (#1693 scope cut)"
            (!(lib.hasInfix "--repo" unit.ExecStart) && !(lib.hasInfix "--owner" unit.ExecStart));
          pkgs.runCommand "worker-lifecycle" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-worker-lifecycle.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/worker-lifecycle/package.nix { })
            } | tee $out
          '';
      };
    };
}
