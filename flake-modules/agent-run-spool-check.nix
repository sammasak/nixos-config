{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  agentRun = lib.findFirst (
    p: (p.meta.mainProgram or "") == "agent-run"
  ) (throw "acer-swift has no agent-run") acer.environment.systemPackages;
  inherit (acer.sam.agents) ticketChecks;
  approved = lib.filter (r: lib.elem r acer.sam.agents.repos) (lib.attrNames ticketChecks);
  firstCheck = r: lib.head (lib.attrNames ticketChecks.${r});
  args =
    assert lib.assertMsg (
      lib.length approved >= 2
    ) "two ticketChecks repositories must be in sam.agents.repos";
    map (r: [
      r
      (firstCheck r)
    ]) (lib.take 2 approved);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        agent-run-spool =
          pkgs.runCommand "agent-run-spool-test" { nativeBuildInputs = [ pkgs.python3 ]; }
            ''
              python3 ${../scripts/test-agent-run-spool.py} ${lib.getExe agentRun} ${lib.escapeShellArgs (lib.concatLists args)} > $out || { cat $out; exit 1; }
              cat $out
            '';
      };
    };
}
