{ config, lib, ... }:
let
  lenovo = config.flake.nixosConfigurations.lenovo;
  module = toString ../modules/homelab/alert-finding.nix;
  svc = lenovo.config.systemd.services.alert-finding;
  unit = lenovo.config.systemd.units."alert-finding.service".text;
  pathUnit = lenovo.config.systemd.units."alert-finding.path".text;
  fromModule = lib.any (d: d.file == module) lenovo.options.systemd.services.definitionsWithLocations;
  driver = lib.head (lib.splitString " " svc.serviceConfig.ExecStart);
  client = lib.last (
    lib.init (
      lib.splitString " " lenovo.config.systemd.services.alert-finding-listen.serviceConfig.ExecStart
    )
  );
  rules = lib.filter (lib.hasInfix " alert-finding alert-finding ") lenovo.config.systemd.tmpfiles.rules;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        alert-finding-start-limit =
          assert lib.assertMsg fromModule "alert-finding.service on lenovo is not defined by ${module}";
          assert lib.assertMsg (
            lib.hasInfix "\nStartLimitBurst=100\n" unit && lib.hasInfix "\nStartLimitIntervalSec=10\n" unit
          ) "lenovo's alert-finding.service keeps the default start limit, so a burst of pages fails it";
          assert lib.assertMsg
            (lib.hasInfix "\nPathExistsGlob=/var/lib/alert-finding/inbox/*.json\n" pathUnit)
            "lenovo's alert-finding.path does not fire again on a page left in the inbox after a drain";
          assert lib.assertMsg
            (lib.elem "d /var/lib/alert-finding/inbox 0750 alert-finding alert-finding -" rules)
            "lenovo creates no inbox for alert-finding";
          pkgs.runCommand "alert-finding-start-limit" { } ''
            grep -qF 'alert-finding enqueue /var/lib/alert-finding/inbox' ${client}
            touch $out
          '';

        alert-finding-burst = pkgs.testers.runNixOSTest {
          name = "alert-finding-burst";
          nodes.machine = {
            users.users.alert-finding = {
              isSystemUser = true;
              group = "alert-finding";
              home = "/var/lib/alert-finding";
            };
            users.groups.alert-finding = { };
            systemd = {
              tmpfiles.rules = rules ++ [ "f /run/burst-ntfy-auth 0600 root root - Authorization: Bearer none" ];
              services.alert-finding = {
                inherit (svc) description path unitConfig;
                serviceConfig = svc.serviceConfig // {
                  LoadCredential = [ "ntfy-auth:/run/burst-ntfy-auth" ];
                  Environment = [ "ALERT_FINDING_DRY_RUN=1" ];
                };
              };
              paths.alert-finding = {
                inherit (lenovo.config.systemd.paths.alert-finding) wantedBy pathConfig;
              };
            };
          };
          testScript = ''
            import json, shlex

            def enqueue(ident, queue="/var/lib/alert-finding/inbox"):
                raw = json.dumps({"id": ident, "title": f"[RESOLVED] Burst{ident}", "priority": 3})
                return ("setpriv --reuid=alert-finding --regid=alert-finding --clear-groups env NTFY_RAW="
                        + shlex.quote(raw) + f" ${driver} enqueue {queue}")

            def handled(prefix):
                log = machine.succeed("journalctl -u alert-finding.service -o cat")
                return {ln.split(":")[1].strip() for ln in log.splitlines() if f": {prefix}" in ln and "resolved, no open finding" in ln}

            def settled():
                try:
                    machine.wait_until_succeeds("test -z \"$(ls -A /var/lib/alert-finding/inbox /var/lib/alert-finding/queue | grep json)\"", timeout=60)
                except Exception:
                    print(machine.execute("ls -la /var/lib/alert-finding/inbox /var/lib/alert-finding/queue; systemctl status alert-finding.path alert-finding.service; journalctl -u alert-finding.service -o cat | tail -40")[1])
                    raise
                machine.wait_until_succeeds("systemctl show -P SubState alert-finding.path | grep -qx waiting", timeout=60)
                state = machine.succeed("systemctl show -P ActiveState alert-finding.service").strip()
                assert state == "inactive", f"alert-finding.service is {state}"

            start_all()
            machine.wait_for_unit("alert-finding.path")

            with subtest("20 pages written within a second"):
                machine.succeed("install -d -o alert-finding -g alert-finding /var/lib/alert-finding/stage; "
                                + "; ".join(enqueue(f"a{i}", "/var/lib/alert-finding/stage") for i in range(20)))
                machine.succeed("cd /var/lib/alert-finding; start=$(date +%s%N); "
                                + "setpriv --reuid=alert-finding --regid=alert-finding --clear-groups sh -c 'for f in stage/*.json; do mv $f inbox/; done'; "
                                + "test $(( $(date +%s%N) - start )) -lt 1000000000")
                settled()
                assert handled("a") == {f"a{i}" for i in range(20)}, handled("a")

            with subtest("20 pages one run each"):
                for i in range(20):
                    machine.wait_until_succeeds("systemctl show -P SubState alert-finding.path | grep -qx waiting", timeout=30)
                    machine.succeed(enqueue(f"b{i}"))
                    settled()
                assert handled("b") == {f"b{i}" for i in range(20)}, handled("b")
                runs = machine.succeed("journalctl -u alert-finding.service -o cat | grep -c '^Finished '").strip()
                assert int(runs) > 20, f"only {runs} runs"
                machine.fail("systemctl is-failed alert-finding.service alert-finding.path")
          '';
        };
      };
    };
}
