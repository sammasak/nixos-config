{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        worker-snapshot-vm = pkgs.testers.runNixOSTest {
          name = "worker-snapshot-vm";
          nodes.machine =
            { pkgs, ... }:
            {
              imports = [ ../modules/workers/core/snapshot.nix ];
              disabledModules = [ "virtualisation/nixos-containers.nix" ];
              options.containers = lib.mkOption { type = lib.types.attrsOf lib.types.anything; };
              options.services.devEnvironments = {
                instances = lib.mkOption { type = lib.types.attrsOf lib.types.anything; };
                stateDir = lib.mkOption { type = lib.types.str; };
                user = lib.mkOption { type = lib.types.str; };
                uid = lib.mkOption { type = lib.types.int; };
                paths = lib.mkOption { type = lib.types.attrsOf lib.types.str; };
              };
              config = {
                virtualisation = {
                  diskSize = 3072;
                  memorySize = 1536;
                };
                services.devEnvironments = {
                  instances.dev1 = { };
                  stateDir = "/var/lib/workers";
                  user = "lukas";
                  uid = 1000;
                  paths = {
                    home = "/home/lukas";
                    cgroup = "/sys/fs/cgroup/environments.slice";
                  };
                };
                containers.dev1.privateUsers = 524288;
                users.users.lukas = {
                  isNormalUser = true;
                  uid = 1000;
                  group = "users";
                };
                services.prometheus.exporters.node = {
                  enable = true;
                  extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
                };
                systemd.tmpfiles.rules = [ "d /run/node-exporter-textfile 0755 root root -" ];
                systemd.services."container@dev1" = {
                  wantedBy = [ "multi-user.target" ];
                  serviceConfig = {
                    ExecStart = "${pkgs.coreutils}/bin/sleep infinity";
                    Slice = "environments.slice";
                  };
                };
              };
            };
          testScript = ''
            import re

            tid = "a-b1"
            home = "/var/lib/workers/dev1/home"
            snap = "/var/lib/workers/snapshots/dev1.tar.zst"
            prom = "/run/node-exporter-textfile/worker-snapshot-dev1.prom"
            unit = f"worker-snapshot-dev1@{tid}.service"
            tar = f"worker-snapshot-tar-dev1@{tid}.service"

            def state(u, prop):
                return machine.succeed(f"systemctl show -p {prop} --value {u}").strip()

            def thawed():
                return state("container@dev1.service", "FreezerState") == "running"

            def run_sampled():
                return machine.succeed(f"""
                  systemctl start --no-block {unit}
                  for i in $(seq 1 200); do
                    [ "$(systemctl show -p ActiveState --value {unit})" = activating ] && break
                    sleep 0.02
                  done
                  for i in $(seq 1 1200); do
                    a=$(systemctl show -p ActiveState --value {unit})
                    echo "$a $(systemctl show -p FreezerState --value container@dev1.service)"
                    [ "$a" = activating ] || break
                    sleep 0.05
                  done
                """).split("\n")

            start_all()
            machine.wait_for_unit("container@dev1.service")
            machine.succeed(
                f"mkdir -p {home}/work/{tid}/repo"
                f" && echo '{{\"id\":\"{tid}\"}}' > {home}/work/{tid}/task.json"
                f" && head -c 400M /dev/urandom > {home}/work/{tid}/repo/blob"
                f" && chown -R 1000:100 {home}"
            )

            samples = run_sampled()
            print(samples)
            during = [s for s in samples if s.startswith("activating ")]
            assert during, f"the snapshot never showed as activating: {samples}"
            assert during.count("activating frozen") >= 3, f"container@dev1 was never frozen while the snapshot ran: {during}"
            assert state(unit, "Result") == "success"
            assert thawed(), "container@dev1 is not thawed after the snapshot"
            machine.succeed(f"t=work/{tid}; tar --zstd -tf {snap} | grep -qx $t/task.json")

            size = int(machine.succeed(f"stat -c %s {snap}"))
            text = machine.succeed(f"cat {prom}")
            print(text)
            labels = '{slot="dev1",host="machine"}'
            def value(name):
                m = re.search(rf"^{name}{re.escape(labels)} (\S+)$", text, re.M)
                assert m, f"{name}{labels} missing from {prom}: {text}"
                return float(m.group(1))
            assert value("worker_snapshot_bytes") == size, "worker_snapshot_bytes is not the snapshot's size"
            assert 0 < value("worker_snapshot_seconds") < 300
            assert abs(value("worker_snapshot_last_timestamp_seconds") - float(machine.succeed("date +%s.%N"))) < 60
            machine.succeed(f"su -s /bin/sh nobody -c 'cat {prom}' >/dev/null")
            before = machine.succeed(f"sha256sum {snap} {prom}")

            machine.succeed(f"""
              systemctl start --no-block {unit}
              for i in $(seq 1 400); do
                [ "$(systemctl show -p ActiveState --value {tar})" = activating ] && break
                sleep 0.05
              done
              [ "$(systemctl show -p ActiveState --value {tar})" = activating ]
              systemctl stop {unit}
            """)
            assert state(tar, "ActiveState") in ("inactive", "failed"), "stopping the snapshot left its tar running"
            assert thawed(), "a stopped snapshot left container@dev1 frozen"
            machine.succeed(f"test ! -e /var/lib/workers/snapshots/dev1.{tid}.tar.zst.part")
            assert machine.succeed(f"sha256sum {snap} {prom}") == before, "a stopped snapshot changed the last good snapshot or its metrics"

            drop = "/run/systemd/system/worker-snapshot-tar-dev1@.service.d"
            machine.succeed(f"mkdir -p {drop} && printf '[Service]\\nExecStartPre=/run/current-system/sw/bin/false\\n' > {drop}/fail.conf && systemctl daemon-reload")
            machine.fail(f"systemctl start {unit}")
            assert thawed(), "a failed snapshot left container@dev1 frozen"
            assert machine.succeed(f"sha256sum {snap} {prom}") == before, "a failed snapshot changed the last good snapshot or its metrics"
            machine.succeed(f"rm -r {drop} && systemctl daemon-reload")

            machine.fail("systemctl start worker-snapshot-dev1@absent.service")
            assert thawed(), "a task with no task.json froze container@dev1"
            assert machine.succeed(f"sha256sum {snap} {prom}") == before, "a task with no task.json changed the last good snapshot"
          '';
        };
      };
    };
}
