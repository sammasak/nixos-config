{ config, lib, ... }:
let
  asus = config.flake.nixosConfigurations.asus-b460m;
  failing = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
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
        ARTEX_LLM_BASE_URL = lib.mkForce "http://192.168.10.113:5000/v1";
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
  guestEtc = c: c.containers.artex.config.system.build.etc;
  etcOf = module: guestEtc (asus.extendModules { modules = [ module ]; }).config;
  envNames = [
    "ARTEX_INTENT_BUDGET_TOKENS"
    "ARTEX_INTENT_BUDGET_TURNS"
    "ARTEX_JWT_KEY_DIR"
    "ARTEX_LLM_BASE_URL"
    "ARTEX_LLM_MODEL"
    "ARTEX_LLM_PROVIDER"
    "ARTEX_PG_DSN"
    "ARTEX_TASK_BUDGET_TOKENS"
    "ARTEX_TASK_BUDGET_TURNS"
    "LOCALE_ARCHIVE"
    "NORMA_DISABLE_RIPGREP"
    "PATH"
    "TZDIR"
  ];
  managerNames = [
    "LOCALE_ARCHIVE"
    "PATH"
    "TZDIR"
  ];
  execStart = "${lib.getExe asus.pkgs.artex} -addr 10.234.0.2:8787 -data /var/lib/artex/data -proxy= -exec-uid -1";
  rules = [
    "input: type filter hook input priority filter; policy accept;"
    "input: iifname != \"artex0\" accept"
    "input: meta nfproto ipv6 drop"
    "input: ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 11540 accept"
    "input: ip saddr 10.234.0.2 ip daddr 10.234.0.1 tcp sport 8787 ct state established accept"
    "input: counter drop"
    "output: type filter hook output priority filter; policy accept;"
    "output: tcp dport 11541 fib daddr type local reject with tcp reset"
    "output: oifname != \"artex0\" accept"
    "output: meta nfproto ipv6 drop"
    "output: ip saddr 192.168.10.113 tcp sport 11540 ip daddr 10.234.0.2 ct state established accept"
    "output: ip saddr 10.234.0.1 ip daddr 10.234.0.2 tcp dport 8787 meta skuid { root, artex-ui } accept"
    "output: counter drop"
    "forward: type filter hook forward priority filter; policy accept;"
    "forward: iifname != \"artex0\" oifname != \"artex0\" accept"
    "forward: counter drop"
  ];
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        artex-eval =
          assert lib.assertMsg (
            wrong == { }
          ) "artex-eval: cases that do not fail exactly as expected: ${builtins.toJSON wrong}";
          pkgs.runCommand "artex-eval" { } ''
            if grep -qE '(^|[[:space:]])set [a-z_]+ [{]|@|elements' ${table}; then
              echo "artex-eval: ${table} declares, reads or fills a named set; the standing table has none" >&2
              exit 1
            fi
            rules() {
              awk '/^ *chain /{c=$2; next} /^ *}/{next} c!=""{$1=$1; if ($0!="") print c ": " $0}' "$1"
            }
            rules ${table} > rules
            if ! diff -u ${pkgs.writeText "artex-rules" (lib.concatLines rules)} rules; then
              echo "artex-eval: the rules of ${table} differ from the reviewed list above" >&2
              exit 1
            fi
            sed '/^ *chain input {/,/counter drop/s/^\( *\)counter drop/\1ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 22 accept\n\1counter drop/' ${table} > n3.nft
            rules n3.nft > n3
            if diff -u ${pkgs.writeText "artex-rules" (lib.concatLines rules)} n3 > n3.diff; then
              echo "artex-eval: seed n3 (an sshd accept in input) did not change the rule list" >&2
              exit 1
            fi
            grep -qx '+input: ip saddr 10.234.0.2 ip daddr 192.168.10.113 tcp dport 22 accept' n3.diff
            echo "seed n3 red:"
            cat n3.diff
            echo ${lib.escapeShellArg (lib.concatStringsSep " " (lib.attrNames cases))} > $out
          '';
        artex-rendered = pkgs.runCommand "artex-rendered" { } ''
          rendered() {
            s=$1/etc/systemd
            u=$s/system/artex.service
            bad=0
            grep '^Environment=' "$u" | sed -E 's/^Environment="?([A-Za-z_][A-Za-z0-9_]*)=.*/\1/' | sort > names
            diff -u ${pkgs.writeText "artex-env" (lib.concatLines envNames)} names || { echo "rendered: Environment names"; bad=1; }
            if grep -qE '^(EnvironmentFile|PassEnvironment)=' "$u"; then echo "rendered: EnvironmentFile or PassEnvironment"; bad=1; fi
            if [ "$(grep '^ExecStart=' "$u")" != ${lib.escapeShellArg "ExecStart=${execStart}"} ]; then echo "rendered: ExecStart"; bad=1; fi
            if find -L "$s" -name 'artex.service.d' | grep -q .; then echo "rendered: artex.service.d"; bad=1; fi
            if cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | grep -q '^DefaultEnvironment='; then echo "rendered: DefaultEnvironment"; bad=1; fi
            cat "$s"/system.conf "$s"/system.conf.d/* 2>/dev/null | sed -n 's/^ManagerEnvironment=//p' | tr ' ' '\n' | sed '/^$/d; s/=.*//' | sort > manager
            diff -u ${pkgs.writeText "artex-manager" (lib.concatLines managerNames)} manager || { echo "rendered: ManagerEnvironment names"; bad=1; }
            if [ "$(ls "$s"/system-environment-generators)" != env-generator ]; then echo "rendered: environment generators"; bad=1; fi
            return $bad
          }
          rendered ${guestEtc asus.config}
          seed() {
            if rendered "$2" > "seed-$1"; then
              echo "artex-rendered: seed $1 passed" >&2
              exit 1
            fi
            grep -qx "rendered: $3" "seed-$1"
            echo "seed $1 red: $3"
          }
          seed e3 ${
            etcOf {
              containers.artex.config.systemd.settings.Manager.DefaultEnvironment = "OPENAI_API_KEY=fixture";
            }
          } DefaultEnvironment
          seed e4 ${
            etcOf {
              containers.artex.config.systemd.packages = [
                (asus.pkgs.writeTextDir "etc/systemd/system/artex.service.d/override.conf" "[Service]\nEnvironment=OPENAI_API_KEY=fixture\n")
              ];
            }
          } artex.service.d
          seed unit-environment ${
            etcOf {
              containers.artex.config.systemd.services.artex.environment.OPENAI_API_KEY = "fixture";
            }
          } "Environment names"
          touch $out
        '';
        artex-vm = import ../tests/artex-vm.nix { inherit pkgs; };
      };
    };
}
