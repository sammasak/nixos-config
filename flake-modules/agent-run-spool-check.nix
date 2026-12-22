{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  agentRun = lib.findFirst (
    p: (p.meta.mainProgram or "") == "agent-run"
  ) (throw "acer-swift has no agent-run") acer.environment.systemPackages;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        agent-run-spool =
          pkgs.runCommand "agent-run-spool-test" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              python3 ${../scripts/test-agent-run-spool.py} ${lib.getExe agentRun} ${lib.head acer.sam.agents.repos} > $out || { cat $out; exit 1; }
              cat $out
            '';
      };
    };
}
