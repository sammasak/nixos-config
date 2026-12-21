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
          assert expect "every Herdr machine is a host, msi and asus with their power window" (
            lib.all (h: lib.hasInfix ''"${h}":{"machine":"${h}"'' unit.ExecStart) [
              "acer-swift"
              "msi-ms7758"
              "asus-b460m"
            ]
            && lib.hasInfix ''"off":"Mon-Fri 21:00"'' unit.ExecStart
          );
          assert expect
            "main's head comes from the deploy units' git remote, so a due deploy is the one they would run"
            (lib.hasInfix " --repo git@github.com:${lenovo.homelab.deployUnits.repo}.git" unit.ExecStart);
          pkgs.runCommand "worker-lifecycle" { nativeBuildInputs = [ pkgs.python3 ]; } ''
            cp ${../scripts/gate_probe.py} gate_probe.py
            PYTHONPATH=$PWD python3 ${../scripts/test-worker-lifecycle.py} ${
              lib.getExe (pkgs.callPackage ../pkgs/worker-lifecycle/package.nix { })
            } | tee $out
          '';
      };
    };
}
