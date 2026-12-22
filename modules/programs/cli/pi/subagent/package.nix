{ pkgs }:
pkgs.runCommand "pi-subagent-extension" { } ''
  mkdir -p $out
  cp ${./index.ts} $out/index.ts
  cp ${./gate.ts} $out/gate.ts
  ln -s ${pkgs.pi-coding-agent}/lib/node_modules/pi-monorepo/examples/extensions/subagent $out/bundled
''
