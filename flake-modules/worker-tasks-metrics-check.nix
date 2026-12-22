{ config, lib, ... }:
let
  inherit (config.flake.nixosConfigurations) acer-swift lenovo;
  acer = acer-swift.config;
  expect = name: ok: lib.assertMsg ok "worker-tasks-metrics: ${name}";
  unit = acer.systemd.services.worker-tasks-metrics or { };
  exec = builtins.unsafeDiscardStringContext (unit.serviceConfig.ExecStart or "");
  assigners = lib.filter (p: (p.pname or "") == "worker-assign") acer.environment.systemPackages;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-tasks-metrics =
          assert expect "acer, a host with slots, runs worker-tasks-metrics.service from a minutely timer" (
            unit != { } && acer.systemd.timers.worker-tasks-metrics.timerConfig.OnCalendar == "minutely"
          );
          assert expect
            "its ExecStart runs the collector on the worker-assign that is on PATH, writing the node-exporter textfile"
            (
              lib.all (piece: lib.hasInfix (builtins.unsafeDiscardStringContext piece) exec) [
                "-I ${../scripts/worker-tasks-metrics.py} --out"
                "--out /var/lib/worker-tasks-metrics/workers.prom"
                "--config /etc/worker-assign.json"
                "--assign ${lib.getExe (lib.head assigners)}"
                "--systemctl ${acer.systemd.package}/bin/systemctl"
              ]
            );
          assert expect "node-exporter reads its textfile directory" (
            lib.elem "--collector.textfile.directory=/var/lib/worker-tasks-metrics" acer.services.prometheus.exporters.node.extraFlags
          );
          assert expect "lenovo, a host without slots, has no such unit" (
            !(lenovo.config.systemd.services ? worker-tasks-metrics)
          );
          pkgs.runCommand "worker-tasks-metrics"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.ruff
                pkgs.mypy
              ];
            }
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../scripts/worker-tasks-metrics.py} ${../scripts/test-worker-tasks-metrics.py}
              mypy --strict --cache-dir="$TMPDIR/mypy" ${../scripts/worker-tasks-metrics.py}
              python3 ${../scripts/test-worker-tasks-metrics.py} ${../scripts/worker-tasks-metrics.py}
              echo "worker-tasks-metrics: scripts/test-worker-tasks-metrics.py passed" > $out
            '';
      };
    };
}
