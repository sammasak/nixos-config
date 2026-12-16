{
  config,
  lib,
  inputs,
  ...
}:
let
  hosts = config.flake.nixosConfigurations;
  inherit (hosts.lenovo.config) sam;
  optional = [
    "shunt-check-read.sh"
    "shunt-check-bash-read.sh"
    "shunt-spill-output.sh"
    "emit-work-ref.sh"
    "emit-skill-use.sh"
  ];
  lacking = builtins.path {
    name = "skills-without-optional-hooks";
    path = inputs.skills;
    filter = p: _: !lib.elem (baseNameOf p) optional;
  };
  settingsOf =
    skills: claude:
    lib.getAttrs [ "hooks" "env" ]
      (import ../modules/programs/cli/claude-code/mcp.nix skills {
        inherit lib;
        inherit (hosts.lenovo) pkgs;
        config = hosts.lenovo.config.home-manager.users.lukas;
        osConfig = hosts.lenovo.config // {
          sam = sam // {
            claude = lib.recursiveUpdate sam.claude claude;
          };
        };
      }).programs.claude-code.settings;
  bulkReader = skills: {
    off = settingsOf skills { bulkReader.enable = false; };
    on = settingsOf skills {
      bulkReader = {
        enable = true;
        minTokens = 9000;
        model = "sonnet";
      };
    };
    noSpill = settingsOf skills {
      bulkReader = {
        enable = true;
        spillOutput = false;
      };
    };
  };
  telemetry = skills: {
    on = settingsOf skills { telemetry.enable = true; };
    off = settingsOf skills { telemetry.enable = false; };
  };
  acer =
    (hosts.acer-swift.extendModules {
      modules = [
        (
          { lib, ... }:
          {
            services.devEnvironments.instances = lib.mkForce {
              probe = { };
              other = { };
            };
            services.devEnvironments.guestModules = [
              (
                { devEnvironment, ... }:
                {
                  sam.claude.bulkReader.enable = lib.mkForce (devEnvironment.name == "probe");
                }
              )
            ];
          }
        )
      ];
    }).config;
  guestOf =
    c: lib.getAttrs [ "hooks" "env" ] c.home-manager.users.lukas.programs.claude-code.settings;
  run =
    pkgs: name: test: values:
    pkgs.runCommand name { nativeBuildInputs = [ pkgs.python3 ]; } ''
      cp ${../scripts/gate_probe.py} gate_probe.py
      PYTHONPATH=$PWD python3 ${test} ${pkgs.writeText "${name}.json" (builtins.toJSON values)} > $out
      cat $out
    '';
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        bulk-reader-lenovo = run pkgs "bulk-reader-lenovo" ../scripts/test-bulk-reader-hooks.py (
          bulkReader inputs.skills
          // {
            skills = "${inputs.skills}";
            lacking = bulkReader lacking;
          }
        );
        harness-telemetry-lenovo =
          run pkgs "harness-telemetry-lenovo" ../scripts/test-harness-telemetry.py
            (
              telemetry inputs.skills
              // {
                skills = "${inputs.skills}";
                lacking = telemetry lacking;
              }
            );
        bulk-reader-guest-acer-swift =
          run pkgs "bulk-reader-guest-acer-swift" ../scripts/test-bulk-reader-hooks.py
            {
              skills = "${inputs.skills}";
              guestOn = guestOf acer.containers.probe.config;
              guestOff = guestOf acer.containers.other.config;
            };
      };
    };
}
