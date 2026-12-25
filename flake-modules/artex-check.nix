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
            echo ${lib.escapeShellArg (lib.concatStringsSep " " (lib.attrNames cases))} > $out
          '';
        artex-vm = import ../tests/artex-vm.nix { inherit pkgs; };
      };
    };
}
