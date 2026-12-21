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
  postureOf =
    host: enable:
    let
      c = hosts.${host}.config;
      settings =
        (import ../modules/programs/cli/claude-code/mcp.nix inputs.skills {
          inherit lib;
          inherit (hosts.${host}) pkgs;
          config = c.home-manager.users.lukas;
          osConfig = c // {
            sam = c.sam // {
              claude = lib.recursiveUpdate c.sam.claude { telemetry.enable = enable; };
            };
          };
        }).programs.claude-code.settings;
    in
    {
      scrub = settings.env.CLAUDE_CODE_SUBPROCESS_ENV_SCRUB or null;
      permissions = settings.permissions or null;
      sandbox = settings.sandbox or null;
      exports = settings.env ? OTEL_EXPORTER_OTLP_ENDPOINT;
    };
  runtimePosture = {
    scrub = null;
    permissions = { };
    sandbox = null;
  };
  postureWant = {
    lenovo = {
      scrub = "0";
      permissions.defaultMode = "default";
      sandbox = null;
    };
    acer-swift = runtimePosture;
    msi-ms7758 = runtimePosture;
    asus-b460m = runtimePosture;
  };
  postureHosts = lib.attrNames postureWant;
  postureMoved = lib.filter (
    h:
    let
      on = postureOf h true;
      off = postureOf h false;
    in
    !on.exports
    || off.exports
    || removeAttrs on [ "exports" ] != postureWant.${h}
    || removeAttrs off [ "exports" ] != postureWant.${h}
  ) postureHosts;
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
        claude-telemetry-posture = pkgs.runCommand "claude-telemetry-posture" { } (
          if postureMoved == [ ] then
            "echo 'sam.claude.telemetry on and off: each host keeps its own scrub, permissions and sandbox on ${toString postureHosts}' > $out"
          else
            ''
              echo ${lib.escapeShellArg "scrub, permissions or sandbox differ from the host's own, or telemetry is not the OTLP export alone, on ${toString postureMoved}: ${
                builtins.toJSON (
                  map (h: {
                    host = h;
                    want = postureWant.${h};
                    on = postureOf h true;
                    off = postureOf h false;
                  }) postureMoved
                )
              }"} >&2
              exit 1
            ''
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
