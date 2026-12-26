{
  config,
  lib,
  fleetModules,
  ...
}:
{
  perSystem =
    { pkgs, system, ... }:
    lib.optionalAttrs (system == "x86_64-linux") {
      checks.guest-probe = pkgs.testers.runNixOSTest {
        name = "guest-probe";
        node.pkgsReadOnly = false;
        nodes.machine =
          { lib, ... }:
          {
            imports =
              (with config.flake.modules.nixos; [
                role-base
                role-runtime-host
              ])
              ++ fleetModules;
            sam = {
              profile = {
                username = "lukas";
                hostname = "vm-guest-probe";
                inherit (config.configurations.nixos.msi-ms7758) roles;
                nativeOtel = false;
              };
              storeCache.enable = lib.mkForce false;
              powerSchedule.poweroff.enable = false;
              workers = {
                slots = 1;
                ntfyUrl = lib.mkForce null;
              };
            };
            sops = {
              secrets = lib.mkForce { };
              templates = lib.mkForce { };
            };
            services.devEnvironments = {
              pool.memory = "3G";
              hostEgress = lib.mkForce [ ];
              instances.dev1.egress.github.repos = lib.mkForce [ ];
              egress.anthropic.secrets.claude_oauth_token = lib.mkForce "/etc/stub-claude-token";
            };
            environment.etc.stub-claude-token.text = "stub";
            services.prometheus.exporters.node = {
              enable = true;
              extraFlags = [ "--collector.textfile.directory=/run/node-exporter-textfile" ];
            };
            systemd.services.systemd-time-wait-sync.wantedBy = lib.mkForce [ ];
            systemd.services."container@dev1".serviceConfig.TimeoutStartSec = lib.mkForce "10min";
            virtualisation = {
              memorySize = 4096;
              cores = 2;
              diskSize = 8192;
            };
          };

        testScript = ''
          import shlex

          allow = "${../scripts/guest-probe.allow}"
          live = {"C2", "C3", "C4", "C6", "C7", "I9", "I10", "I14", "I15"}
          allowed = {line.split("\t")[0] for line in open(allow) if line.strip()}

          def guest(cmd):
              return machine.succeed(
                  "systemd-run -M dev1 --uid=lukas --wait --pipe --quiet /run/current-system/sw/bin/bash -c "
                  + shlex.quote(f". /etc/set-environment; {cmd} 2>&1; echo rc=$?")
              )

          def probe(args="", env=""):
              out = guest(f"{env} guest-probe --hermetic {args}")
              print(out)
              rc = int(out.rsplit("rc=", 1)[1].split()[0])
              failing = {l.split()[0] for l in out.splitlines() if len(l.split()) > 1 and l.split()[1] == "FAIL"}
              return rc, failing, out

          machine.wait_for_unit("multi-user.target")
          machine.wait_for_unit("container@dev1.service")
          machine.wait_until_succeeds("systemd-run -M dev1 --uid=lukas --wait --pipe --quiet /run/current-system/sw/bin/true", timeout=300)

          guest(
              "mkdir -p ~/.cache/nix/tarball-cache-v2 ~/.cache/nix/eval-cache-v6 ~/.claude/projects/p ~/.local/state/claude-hooks"
              " && for d in .cache/nix/tarball-cache-v2 .cache/nix/eval-cache-v6 .claude/projects/p .local/state/claude-hooks;"
              " do echo job > ~/$d/left; done"
          )
          machine.succeed("systemctl reset-failed container@dev1.service; systemctl restart container@dev1.service")
          machine.wait_until_succeeds("systemd-run -M dev1 --uid=lukas --wait --pipe --quiet /run/current-system/sw/bin/true", timeout=300)

          with subtest("a fresh guest fails exactly the allow file's items"):
              rc, failing, out = probe()
              assert rc == 0, f"guest-probe exited {rc} on the guest as built"
              assert failing == allowed - live, f"failing {sorted(failing)} is not the allow file's {sorted(allowed - live)}"

          with subtest("an allowed item removed from the allow file without its fix is red"):
              guest(f"grep -v '^I17\t' {allow} > /tmp/allow")
              rc, _, out = probe("--allow /tmp/allow")
              assert rc == 1 and "I17 fails and is not in /tmp/allow" in out, f"a removed I17 line exited {rc}"

          with subtest("an allowed item that passes is red until its line goes"):
              guest(f"{{ cat {allow}; echo I1; }} > /tmp/allow2")
              rc, _, out = probe("--allow /tmp/allow2")
              assert rc == 1 and "I1 no longer fails" in out, f"an allowed passing I1 exited {rc}"

          with subtest("a new failure is red and its value is never printed"):
              fake = "ghp_" + "Zq7" * 12
              guest(f"echo {fake} > /tmp/leak")
              rc, failing, out = probe()
              assert rc == 1 and "S4" in failing, f"a planted token file exited {rc}, failing {sorted(failing)}"
              assert fake[:6] not in out and "/tmp/leak:github" in out, "guest-probe printed part of the planted file's value"
              guest("rm /tmp/leak")
              rc, failing, out = probe(env=f"GH_TOKEN={fake}")
              assert rc == 1 and {"S1", "S5"} <= failing, f"a planted variable exited {rc}, failing {sorted(failing)}"
              assert fake[:6] not in out, "guest-probe printed part of the planted variable's value"
        '';
      };
    };
}
