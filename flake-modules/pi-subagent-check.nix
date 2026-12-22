{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pi-subagent =
          let
            src = ../modules/programs/cli/pi/subagent;
            monorepo = "${pkgs.pi-coding-agent}/lib/node_modules/pi-monorepo";
            extension = import ../modules/programs/cli/pi/subagent/package.nix { inherit pkgs; };
          in
          pkgs.runCommand "pi-subagent"
            {
              nativeBuildInputs = [
                pkgs.nodejs_24
                pkgs.pi-coding-agent
                pkgs.jq
              ];
            }
            ''
              cp ${src}/*.ts .
              PI_AGENT_LOOP=${monorepo}/node_modules/@earendil-works/pi-agent-core/dist/agent-loop.js \
                node --test gate.test.ts sequential.test.ts

              export HOME=$TMPDIR/home PI_CODING_AGENT_DIR=$TMPDIR/home/agent PI_OFFLINE=1 PI_SKIP_VERSION_CHECK=1 PI_TELEMETRY=0
              mkdir -p $PI_CODING_AGENT_DIR/extensions/subagent
              ln -s ${extension}/index.ts $PI_CODING_AGENT_DIR/extensions/subagent/index.ts
              ln -s ${extension}/gate.ts $PI_CODING_AGENT_DIR/extensions/subagent/gate.ts
              ln -s ${extension}/bundled $PI_CODING_AGENT_DIR/extensions/subagent/bundled
              ln -s ${src}/probe $PI_CODING_AGENT_DIR/extensions/probe
              echo '{"providers":{"homelab":{"baseUrl":"http://127.0.0.1:9/v1","apiKey":"none","api":"openai-completions","models":[{"id":"local","name":"local","contextWindow":32768,"maxTokens":4096}]}}}' > $PI_CODING_AGENT_DIR/models.json
              echo '{"defaultProvider":"homelab","defaultModel":"local"}' > $PI_CODING_AGENT_DIR/settings.json
              PI_PROBE_OUT=$TMPDIR/probe.json pi -p hi < /dev/null
              jq -e '(.all | index("subagent")) and ((.active | index("subagent")) | not)' $TMPDIR/probe.json
              touch $out
            '';
      };
    };
}
