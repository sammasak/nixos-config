{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  agentRun = lib.findFirst (
    p: (p.meta.mainProgram or "") == "agent-run"
  ) (throw "acer-swift has no agent-run") acer.environment.systemPackages;
  repo =
    lib.findFirst (r: lib.elem r acer.sam.agents.repos)
      (throw "no ticketChecks repository is in sam.agents.repos")
      (lib.attrNames acer.sam.agents.ticketChecks);
  check = lib.head (lib.attrNames acer.sam.agents.ticketChecks.${repo});
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        agent-run-spool =
          pkgs.runCommand "agent-run-spool-test" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              python3 ${../scripts/test-agent-run-spool.py} ${lib.getExe agentRun} ${
                lib.escapeShellArgs [
                  repo
                  check
                ]
              } > $out || { cat $out; exit 1; }
              cat $out
            '';
      };
    };
}
