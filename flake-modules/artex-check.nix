{ config, lib, ... }:
let
  asus = config.flake.nixosConfigurations.asus-b460m;
  asusUid = asus.extendModules {
    modules = [
      { homelab.artex.ownerUid = "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"; }
    ];
  };
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  seeded = module: failing (asus.extendModules { modules = [ module ]; }).config;
  inGuest = guest: { containers.artex.config = guest; };
  artexEnv = env: inGuest { systemd.services.artex.environment = env; };
  url = "ARTEX's model must be provider ollama";
  cloud = "no cloud key, proxy, archive or update check";
  named = "outside its named list";
  nix = "must keep nix.enable = false";
  globalEnv = "systemd.globalEnvironment holds";
  defaultEnv = "systemd.settings.Manager sets DefaultEnvironment";
  passEnv = "ARTEX's unit sets PassEnvironment";
  exec = "ARTEX's ExecStart is not the module's own";
  edge = "ARTEX must take X-Authentik-Username from 10.234.0.1 alone";
  metricsAddr = "the metrics listener binds the veth address only";
  cases = {
    real = {
      got = failing asus.config;
      expect = [ ];
    };
    openai-key = {
      got = seeded (artexEnv {
        OPENAI_API_KEY = "fixture";
      });
      expect = [
        cloud
        named
      ];
    };
    anthropic-key = {
      got = seeded (artexEnv {
        ANTHROPIC_API_KEY = "fixture";
      });
      expect = [
        cloud
        named
      ];
    };
    archive = {
      got = seeded (artexEnv {
        ARTEX_ARCHIVE_STORAGE = "s3";
      });
      expect = [
        cloud
        named
      ];
    };
    environment-file = {
      got = seeded (inGuest {
        systemd.services.artex.serviceConfig.EnvironmentFile = "/run/fixture";
      });
      expect = [ cloud ];
    };
    cloud-url = {
      got = seeded (artexEnv {
        ARTEX_LLM_BASE_URL = lib.mkForce "https://api.openai.com/v1";
      });
      expect = [ url ];
    };
    other-fleet-port = {
      got = seeded (artexEnv {
        ARTEX_LLM_BASE_URL = lib.mkForce "${asus.config.sam.fleet.listeners.store-cache-asus-b460m.url}/v1";
      });
      expect = [ url ];
    };
    openai-provider = {
      got = seeded (artexEnv {
        ARTEX_LLM_PROVIDER = lib.mkForce "openai";
      });
      expect = [ url ];
    };
    unnamed-variable = {
      got = seeded (artexEnv {
        ARTEX_NOTIFY_ALLOW_LOCAL = "1";
      });
      expect = [ named ];
    };
    metrics-wildcard = {
      got = seeded (artexEnv {
        ARTEX_METRICS_ADDR = lib.mkForce ":8789";
      });
      expect = [ metricsAddr ];
    };
    nix-inside = {
      got = seeded (inGuest {
        nix.enable = lib.mkForce true;
      });
      expect = [ nix ];
    };
    global-environment = {
      got = seeded (inGuest {
        systemd.globalEnvironment.OPENAI_API_KEY = "fixture";
      });
      expect = [ globalEnv ];
    };
    manager-default-environment = {
      got = seeded (inGuest {
        systemd.settings.Manager.DefaultEnvironment = "OPENAI_API_KEY=fixture";
      });
      expect = [ defaultEnv ];
    };
    pass-environment = {
      got = seeded (inGuest {
        systemd.services.artex.serviceConfig.PassEnvironment = "OPENAI_API_KEY";
      });
      expect = [ passEnv ];
    };
    edge-peer = {
      got = seeded (artexEnv {
        ARTEX_EDGE_PEERS = lib.mkForce "10.234.0.0/30";
      });
      expect = [ edge ];
    };
    edge-header = {
      got = seeded (artexEnv {
        ARTEX_EDGE_USER_HEADER = lib.mkForce "X-Forwarded-User";
      });
      expect = [ edge ];
    };
    exec-start = {
      got = seeded (inGuest {
        systemd.services.artex.serviceConfig.ExecStart =
          lib.mkForce "/run/current-system/sw/bin/env OPENAI_API_KEY=fixture /bin/artex";
      });
      expect = [ exec ];
    };
  };
  failsExactly =
    c:
    lib.all (e: lib.count (lib.hasInfix e) c.got == 1) c.expect
    && lib.all (m: lib.count (e: lib.hasInfix e m) c.expect == 1) c.got;
  wrong = lib.filterAttrs (_: c: !failsExactly c) cases;
  table = lib.last (
    lib.splitString " " asus.config.systemd.services.artex-firewall.serviceConfig.ExecStart
  );
  rendered = import ../modules/homelab/artex-rendered.nix {
    inherit lib;
    inherit (asus) pkgs;
  };
  seededArgs = module: rendered.args (asus.extendModules { modules = [ module ]; }).config;
  renderedSeeds = {
    e3 = {
      reason = "DefaultEnvironment";
      module = {
        containers.artex.config.systemd.settings.Manager.DefaultEnvironment = "OPENAI_API_KEY=fixture";
      };
    };
    e4 = {
      reason = "systemd directories";
      module = {
        containers.artex.config.systemd.packages = [ (dropIn "etc/systemd/system/artex.service.d") ];
      };
    };
    e5 = {
      reason = "systemd directories";
      module = {
        containers.artex.config.systemd.packages = [ (dropIn "etc/systemd/system/service.d") ];
      };
    };
    e6 = {
      reason = "systemd directories";
      module = {
        containers.artex.config.environment.etc."systemd/system.control/artex.service.d/override.conf".text =
          "[Service]\nEnvironment=OPENAI_API_KEY=fixture\n";
      };
    };
    b1 = {
      reason = "container definition";
      module = {
        containers.artex.bindMounts."/etc/systemd/system/artex.service.d" = {
          hostPath = "${dropIn "d"}/d";
          isReadOnly = true;
        };
      };
    };
    flag = {
      reason = "container definition";
      module = {
        containers.artex.extraFlags = [ "--bind-ro=/run/fixture:/run/systemd/system/artex.service.d" ];
      };
    };
    v2 = {
      reason = "container definition";
      module = {
        containers.artex.extraVeths.artex1 = {
          hostAddress = "10.235.0.1";
          localAddress = "10.235.0.2";
        };
      };
    };
    c1 = {
      reason = "artex.conf";
      module = {
        environment.etc."nixos-containers/artex.conf".text =
          lib.mkAfter "EXTRA_NSPAWN_FLAGS=\"--bind-ro=/run/fixture:/etc/systemd/system.control/artex.service.d\"\n";
      };
    };
    u1 = {
      reason = "container units";
      module = {
        systemd.services."container@artex".serviceConfig.EnvironmentFile = lib.mkAfter [
          "${asus.pkgs.writeText "u1" "EXTRA_NSPAWN_FLAGS=\"--network-macvlan=eth1\"\n"}"
        ];
      };
    };
    u2 = {
      reason = "container drop-ins";
      module = {
        systemd.packages = [
          (asus.pkgs.writeTextDir "etc/systemd/system/container@artex.service.d/override.conf" "[Service]\nEnvironmentFile=/run/fixture\n")
        ];
      };
    };
    g1 = {
      reason = "host generators";
      module = {
        systemd.generators.g1 = "${asus.pkgs.coreutils}/bin/true";
      };
    };
    g3 = {
      reason = "host DefaultEnvironment";
      module = {
        systemd.settings.Manager.DefaultEnvironment = "HOST_BRIDGE=br9";
      };
    };
    g4 = {
      reason = "host generator environment";
      module = {
        systemd.generatorEnvironment.HOST_BRIDGE = "br9";
      };
    };
    g5 = {
      reason = "host ManagerEnvironment";
      module = {
        systemd.managerEnvironment.HOST_BRIDGE = "br9";
      };
    };
    unit-environment = {
      reason = "Environment names";
      module = {
        containers.artex.config.systemd.services.artex.environment.OPENAI_API_KEY = "fixture";
      };
    };
  };
  dropIn =
    path:
    asus.pkgs.writeTextDir "${path}/override.conf" "[Service]\nEnvironment=OPENAI_API_KEY=fixture\n";
  goldenTable = builtins.toFile "artex-golden.nft" ''
    table inet artex
    delete table inet artex
    table inet artex {
      chain input {
        type filter hook input priority filter; policy accept;
        iifname != "artex0" ip saddr 10.234.0.2 counter drop
        iifname != "artex0" accept
        meta nfproto ipv6 drop
        ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 11540 accept
        ip saddr 10.234.0.2 ip daddr 10.234.0.1 tcp sport 8787 ct state established accept
        ip saddr 10.234.0.2 ip daddr 10.234.0.1 tcp sport 8789 ct state established accept
        counter drop
      }
      chain output {
        type filter hook output priority filter; policy accept;
        tcp dport 11541 fib daddr type local reject with tcp reset
        tcp dport 11542 fib daddr type local reject with tcp reset
        oifname != "artex0" ip daddr 10.234.0.2 counter drop
        oifname != "artex0" accept
        meta nfproto ipv6 drop
        ip saddr 192.168.10.113 tcp sport 11540 ip daddr 10.234.0.2 ct state established accept
        ip saddr 10.234.0.1 ip daddr 10.234.0.2 tcp dport 8787 meta skuid { root, artex-ui } accept
        ip saddr 10.234.0.1 ip daddr 10.234.0.2 tcp dport 8789 meta skuid { root, artex-metrics } accept
        counter drop
      }
      chain forward {
        type filter hook forward priority filter; policy accept;
        ip saddr 10.234.0.2 counter drop
        ip daddr 10.234.0.2 counter drop
        iifname != "artex0" oifname != "artex0" accept
        counter drop
      }
    }
  '';
  rules = [
    "input: type filter hook input priority filter; policy accept;"
    "input: iifname != \"artex0\" ip saddr 10.234.0.2 counter drop"
    "input: iifname != \"artex0\" accept"
    "input: meta nfproto ipv6 drop"
    "input: ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 11540 accept"
    "input: ip saddr 10.234.0.2 ip daddr 10.234.0.1 tcp sport 8787 ct state established accept"
    "input: ip saddr 10.234.0.2 ip daddr 10.234.0.1 tcp sport 8789 ct state established accept"
    "input: counter drop"
    "output: type filter hook output priority filter; policy accept;"
    "output: tcp dport 11541 fib daddr type local reject with tcp reset"
    "output: tcp dport 11542 fib daddr type local reject with tcp reset"
    "output: oifname != \"artex0\" ip daddr 10.234.0.2 counter drop"
    "output: oifname != \"artex0\" accept"
    "output: meta nfproto ipv6 drop"
    "output: ip saddr 192.168.10.113 tcp sport 11540 ip daddr 10.234.0.2 ct state established accept"
    "output: ip saddr 10.234.0.1 ip daddr 10.234.0.2 tcp dport 8787 meta skuid { root, artex-ui } accept"
    "output: ip saddr 10.234.0.1 ip daddr 10.234.0.2 tcp dport 8789 meta skuid { root, artex-metrics } accept"
    "output: counter drop"
    "forward: type filter hook forward priority filter; policy accept;"
    "forward: ip saddr 10.234.0.2 counter drop"
    "forward: ip daddr 10.234.0.2 counter drop"
    "forward: iifname != \"artex0\" oifname != \"artex0\" accept"
    "forward: counter drop"
  ];
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") (
        lib.mapAttrs' (
          name: s:
          lib.nameValuePair "artex-rendered-${name}" (
            pkgs.runCommand "artex-rendered-${name}" { } ''
              ${rendered.script}
              if rendered ${seededArgs s.module} > seed; then
                echo "artex-rendered: seed ${name} passed" >&2
                exit 1
              fi
              if ! grep -qx ${lib.escapeShellArg "rendered: ${s.reason}"} seed; then
                cat seed >&2
                exit 1
              fi
              echo ${lib.escapeShellArg "seed ${name} red: ${s.reason}"}
              touch $out
            ''
          )
        ) renderedSeeds
        // {
          artex-eval =
            assert lib.assertMsg (
              wrong == { }
            ) "artex-eval: cases that do not fail exactly as expected: ${builtins.toJSON wrong}";
            pkgs.runCommand "artex-eval" { } ''
              if ! diff -u ${goldenTable} ${table}; then
                echo "artex-eval: ${table} differs from the reviewed table above" >&2
                exit 1
              fi
              seed() {
                if diff -u ${goldenTable} "$2" > "$1.diff"; then
                  echo "artex-eval: seed $1 did not change the table" >&2
                  exit 1
                fi
                grep -qxF -- "$3" "$1.diff"
                echo "seed $1 red:"
                cat "$1.diff"
              }
              sed '/^ *chain input {/,/^ *counter drop/s/^\( *\)counter drop/\1ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 22 accept\n\1counter drop/' ${table} > n3.nft
              seed n3 n3.nft '+    ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 22 accept'
              t1='table inet artex { chain input { type filter hook input priority filter; policy accept; ip saddr 10.234.0.2 tcp dport 22 accept; }; }'
              sed "/^delete table inet artex$/a $t1" ${table} > t1.nft
              seed t1 t1.nft "+$t1"
              echo ${lib.escapeShellArg (lib.concatStringsSep " " (lib.attrNames cases))} > $out
            '';
          artex-rendered = pkgs.runCommand "artex-rendered" { } ''
            ${rendered.script}
            rendered ${rendered.args asus.config}
            touch $out
          '';
          artex-vm = import ../tests/artex-vm.nix {
            inherit pkgs rules;
            asus = asus.config;
          };
          artex-uid-vm = import ../tests/artex-uid-vm.nix {
            inherit pkgs;
            asusUid = asusUid.config;
          };
        }
      );
    };
}
