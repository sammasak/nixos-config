_: {
  x86Checks.pi-subagent =
    { pkgs, ... }:
    pkgs.runCommand "pi-subagent" { nativeBuildInputs = [ pkgs.nodejs_24 ]; } ''
      test -f ${pkgs.pi-coding-agent}/lib/node_modules/pi-monorepo/examples/extensions/subagent/index.ts
      cp ${../modules/programs/cli/pi/subagent}/*.ts .
      node --test gate.test.ts
      touch $out
    '';
}
