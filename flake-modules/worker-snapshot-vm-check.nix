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
                containers.dev1 = {
                  privateUsers = 524288;
                  path = pkgs.emptyDirectory;
                };
                users = {
                  users.lukas = {
                    isNormalUser = true;
                    uid = 1000;
                    group = "users";
                  };
                  users.vu-dev1-1000 = {
                    isSystemUser = true;
                    uid = 525288;
                    group = "vg-dev1-100";
                  };
                  groups.vg-dev1-100.gid = 524388;
                };
                services.prometheus.exporters.node = {
                  enable = true;
                  extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
                };
                systemd.tmpfiles.rules = [ "d /run/node-exporter-textfile 0755 root root -" ];
                systemd.services."container@dev1" = lib.mkForce {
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
            reset = "worker-reset@dev1.service"
            tomb = "/var/lib/workers/snapshots/dev1.discarded"
            checker = "worker-reset-checker@dev1.service"
            guest = "525288:524388"
            tar = f"worker-snapshot-tar-dev1@{tid}.service"

            def state(u, prop):
                return machine.succeed(f"systemctl show -p {prop} --value {u}").strip()

            def thawed():
                return state("container@dev1.service", "FreezerState") == "running"

            def run_sampled(start, watched):
                return machine.succeed(f"""
                  systemctl start --no-block {start}
                  for i in $(seq 1 200); do
                    [ "$(systemctl show -p ActiveState --value {watched})" = activating ] && break
                    sleep 0.02
                  done
                  for i in $(seq 1 1200); do
                    a=$(systemctl show -p ActiveState --value {watched})
                    echo "$a $(systemctl show -p FreezerState --value container@dev1.service)"
                    [ "$a" = activating ] || break
                    sleep 0.05
                  done
                """).split("\n")

            start_all()
            machine.wait_for_unit("container@dev1.service")
            machine.succeed(
                f"mkdir -p {home}/work/{tid}/repo/.git"
                f" && echo head > {home}/work/{tid}/repo/.git/HEAD"
                f" && head -c 400M /dev/urandom > {home}/work/{tid}/repo/blob"
                f" && chown -R {guest} {home}"
            )

            samples = run_sampled(unit, unit)
            print(samples)
            during = [s for s in samples if s.startswith("activating ")]
            assert during, f"the snapshot never showed as activating: {samples}"
            assert during.count("activating frozen") >= 3, f"container@dev1 was never frozen while the snapshot ran: {during}"
            assert state(unit, "Result") == "success"
            assert thawed(), "container@dev1 is not thawed after the snapshot"
            machine.succeed(f"t=work/{tid}; tar --zstd -tf {snap} | grep -x $t/repo/.git/HEAD > /dev/null")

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
            assert thawed(), "a task with no checkout froze container@dev1"
            assert machine.succeed(f"sha256sum {snap} {prom}") == before, "a task with no checkout changed the last good snapshot"


            machine.succeed("systemd-analyze log-level debug")
            def refusals():
                return int(machine.succeed(f"journalctl -q -o cat _PID=1 UNIT={checker} EXIT_STATUS=3 | wc -l"))

            task = f"{home}/work/{tid}"
            machine.succeed(f"echo late > {task}/repo/late && chown {guest} {task}/repo/late")
            machine.succeed(f"systemctl start {reset}")
            assert thawed(), "a refused reset left container@dev1 frozen"
            assert refusals() == 1, "the reset checker did not exit with its refusal code"
            machine.fail(f"systemctl is-failed --quiet {reset} {checker}")
            machine.succeed(f"test -f {task}/repo/late && test -f {task}/repo/blob && test -f {task}/repo/.git/HEAD")
            machine.succeed(f"journalctl -u {checker} | grep 'work/{tid}: repo/late is not in the snapshot: refused' > /dev/null")
            machine.succeed(f"rm {task}/repo/late")

            samples = run_sampled(reset, checker)
            print(samples)
            during = [s for s in samples if s.startswith("activating ")]
            assert during.count("activating frozen") >= 3, f"container@dev1 was never frozen while the reset checker ran: {during}"
            machine.wait_until_succeeds(f"[ $(systemctl show -p ActiveState --value {reset}) = inactive ]")
            assert state(reset, "Result") == "success" and state(checker, "Result") == "success"
            assert thawed(), "container@dev1 is not thawed after the reset"
            machine.succeed(f"[ -z \"$(ls -A {home}/work)\" ]")
            assert machine.succeed(f"stat -c '%u:%g %a' {tomb}").strip() == f"{guest} 600", "the slot's .discarded is not the checker's own 0600 file"
            assert machine.succeed(f"cat {tomb}").split() == [machine.succeed(f"sha256sum {snap}").split()[0]], "the sandboxed checker did not record the discarded snapshot"
            assert "a" in machine.succeed(f"${pkgs.e2fsprogs}/bin/lsattr {tomb}").split()[0], "the slot's .discarded is not append-only"
            machine.fail(f"echo 0 > {tomb}")
            machine.succeed("systemd-tmpfiles --create --prefix=/var/lib/workers/snapshots")
            assert machine.succeed(f"cat {tomb}").split() == [machine.succeed(f"sha256sum {snap}").split()[0]], "root truncated the append-only .discarded, or tmpfiles changed it"

            before = machine.succeed(f"sha256sum {snap} {prom}")
            sha = machine.succeed(f"sha256sum {snap}").split()[0]
            kept = f"/var/lib/workers/snapshots/kept/dev1-{sha}.tar.zst"
            machine.succeed(f"touch {kept}")
            machine.succeed(
                f"mkdir -p {task}/repo/.git && echo 'ref: refs/heads/main' > {task}/repo/.git/HEAD && chown -R {guest} {home}/work"
            )
            machine.succeed(f"systemctl start {unit}")
            assert thawed(), "a refused snapshot of a re-dispatched task left container@dev1 frozen"
            assert machine.succeed(f"sha256sum {snap} {prom}") == before, "a re-dispatched task id replaced the only copy of the discarded task, or its metrics"
            for u in (unit, tar):
                assert int(machine.succeed(f"journalctl -q -o cat _PID=1 UNIT={u} EXIT_STATUS=3 | wc -l")) == 1, f"{u} did not exit with its refusal code"
            machine.fail(f"systemctl is-failed --quiet {unit} {tar}")
            machine.succeed(f"journalctl -u {tar} | grep 'holds a task a reset discarded' > /dev/null")
            machine.succeed(f"rm -r {task} {kept}")

            holder = "systemd-run --unit=lock-holder ${pkgs.util-linux}/bin/flock /var/lib/workers/snapshots/dev1.lock ${pkgs.coreutils}/bin/sleep infinity"
            def frozen_while_locked(start, stop, what):
                machine.succeed(holder)
                machine.wait_until_succeeds("systemctl is-active lock-holder.service")
                machine.succeed(f"systemctl start --no-block {start}")
                machine.wait_until_succeeds("[ $(systemctl show -p FreezerState --value container@dev1.service) = frozen ]")
                if stop:
                    machine.succeed(f"systemctl stop --no-block {stop}")
                machine.sleep(3)
                assert state("container@dev1.service", "FreezerState") == "frozen", f"{what} thawed the slot while the lock was held"
                assert state(start, "ActiveState") == "deactivating", f"{what} is {state(start, 'ActiveState')}, not waiting in its thaw"
                machine.succeed("systemctl stop lock-holder.service")
                machine.wait_until_succeeds(f"[ $(systemctl show -p ActiveState --value {start}) != deactivating ]")
                assert thawed(), f"{what} left the slot frozen once the lock was free"

            machine.succeed(
                f"mkdir -p {home}/work/t2/repo/.git"
                f" && echo 'ref: refs/heads/main' > {home}/work/t2/repo/.git/HEAD && chown -R {guest} {home}/work"
            )
            before = machine.succeed(f"sha256sum {snap}")
            frozen_while_locked("worker-snapshot-dev1@t2.service", "worker-snapshot-dev1@t2.service", "a stopped snapshot")
            assert state("worker-snapshot-tar-dev1@t2.service", "ActiveState") in ("inactive", "failed")
            assert machine.succeed(f"sha256sum {snap}") == before, "a snapshot stopped while waiting for the lock changed the slot's snapshot"
            frozen_while_locked(reset, None, "a reset refused for a held lock")
            assert refusals() == 2, "a reset ran while the slot's lock was held"
            machine.succeed(f"test -f {home}/work/t2/repo/.git/HEAD")

            keep = "worker-reset-keep@dev1.service"
            machine.succeed("systemctl start worker-snapshot-dev1@t2.service")
            assert machine.succeed(f"sha256sum < {kept}").split()[0] == sha, "the snapshot did not first keep the discarded archive in kept/"
            assert machine.succeed(f"sha256sum {snap}").split()[0] != sha, "the snapshot of t2 kept the discarded archive but wrote no new one"
            assert thawed(), "the snapshot after its keep left container@dev1 frozen"
            fresh = machine.succeed(f"sha256sum {snap}")
            machine.fail(f"systemctl start {keep}")
            assert state(keep, "Result") == "exit-code", "a keep of an archive no reset discarded did not fail its unit"
            assert machine.succeed(f"sha256sum {snap}") == fresh and machine.succeed("ls /var/lib/workers/snapshots/kept").split() == [f"dev1-{sha}.tar.zst"], "a refused keep moved something"
          '';
        };
      };
    };
}
