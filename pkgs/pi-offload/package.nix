{
  lib,
  runCommand,
  makeWrapper,
  shellcheck,
  bash,
  git,
  jq,
  coreutils,
  util-linux,
  curl,
  openssh,
  src,
  lokiUrl ? null,
}:
runCommand "pi-offload"
  {
    nativeBuildInputs = [ makeWrapper ];
    meta.mainProgram = "pi-offload";
  }
  ''
    ${lib.getExe shellcheck} ${src}/agents/pi/offload/pi-offload
    makeWrapper ${lib.getExe bash} $out/bin/pi-offload \
      --add-flags ${src}/agents/pi/offload/pi-offload \
      --prefix PATH : ${
        lib.makeBinPath [
          git
          jq
          coreutils
          util-linux
          curl
          openssh
        ]
      } \
      --set-default PI_ROUTER_FREE ${src}/agents/pi/router-free/index.ts ${
        lib.optionalString (
          lokiUrl != null
        ) "--set-default PI_OFFLOAD_LOKI_URL ${lib.escapeShellArg lokiUrl}"
      }
  ''
