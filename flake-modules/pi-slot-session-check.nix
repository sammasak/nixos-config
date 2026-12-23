{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  exports =
    slot:
    let
      guest = acer.containers.${slot}.config;
      env = lib.filterAttrs (n: _: lib.hasPrefix "PI_" n || lib.hasPrefix "PICODE_" n) (
        guest.environment.variables
        // guest.home-manager.users.${acer.services.devEnvironments.user}.home.sessionVariables
      );
    in
    lib.concatStringsSep "\n" (
      lib.mapAttrsToList (n: v: "export ${n}=${lib.escapeShellArg (toString v)}") env
    );
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        pi-slot-session =
          let
            stub = pkgs.writeText "stub.mjs" ''
              import { createServer } from "node:http";
              import { writeFileSync } from "node:fs";
              const chunk = (delta, finish) =>
                "data: " + JSON.stringify({ choices: [{ index: 0, delta, finish_reason: finish }] }) + "\n\n";
              const server = createServer((req, res) => {
                let raw = "";
                req.on("data", (c) => (raw += c));
                req.on("end", () => {
                  const body = JSON.parse(raw || "{}");
                  if (body.stream) {
                    res.writeHead(200, { "content-type": "text/event-stream" });
                    res.end(chunk({ role: "assistant", content: "done" }, null) + chunk({}, "stop") + "data: [DONE]\n\n");
                    return;
                  }
                  const reply = body.logprobs
                    ? { choices: [{ logprobs: { content: [{ top_logprobs: [{ token: "S", logprob: 0 }] }] } }] }
                    : { choices: [{ message: { role: "assistant", content: "```python\ndef f():\n    return 1\n```" } }] };
                  res.writeHead(200, { "content-type": "application/json" });
                  res.end(JSON.stringify(reply));
                });
              });
              server.listen(0, "127.0.0.1", () => writeFileSync(process.argv[2], String(server.address().port)));
            '';
            prompt = lib.escapeShellArg "Write a python function f returning 1";
            pi = from: dir: ''
              (
                ${exports from}
                export HOME=$TMPDIR/${dir} PI_CODING_AGENT_DIR=$TMPDIR/${dir}/agent PI_OFFLINE=1 PICODE_EP=http://127.0.0.1:$port
                [ ${dir} != control ] || unset PICODE_MAX_TASK_CHARS
                mkdir -p $PI_CODING_AGENT_DIR/extensions $TMPDIR/${dir}/task
                ln -s ${../modules/home/pi-harness/pi-harness.bundle.mjs} $PI_CODING_AGENT_DIR/extensions/pi-harness.ts
                echo '{"providers":{"homelab":{"baseUrl":"http://127.0.0.1:'"$port"'/v1","apiKey":"none","api":"openai-completions","models":[{"id":"local","name":"local","contextWindow":32768,"maxTokens":4096}]}}}' > $PI_CODING_AGENT_DIR/models.json
                cd $TMPDIR/${dir}/task && timeout 120 pi --model homelab/local -p ${prompt} < /dev/null
              )
            '';
            slot = name: ''
              ${pi name name}
              if ! find $TMPDIR/${name}/agent/sessions -name '*.jsonl' -exec cat {} + 2>/dev/null \
                | jq -se --arg p ${prompt} 'def said($r; $t): any(.[]; .type == "message" and .message.role == $r and any(.message.content[]?; .text == $t)); said("user"; $p) and said("assistant"; "done")' > /dev/null; then
                echo "pi-slot-session: ${name}: no session under $TMPDIR/${name}/agent/sessions holds the prompt and the gateway's reply" >&2
                ok=0
              fi
              if [ -n "$(ls -A $TMPDIR/${name}/task)" ]; then
                echo "pi-slot-session: ${name}: pi left files in the task cwd: $(ls -A $TMPDIR/${name}/task)" >&2
                ok=0
              fi
            '';
          in
          pkgs.runCommand "pi-slot-session"
            {
              nativeBuildInputs = [
                pkgs.nodejs_24
                pkgs.pi-coding-agent
                pkgs.jq
              ];
            }
            ''
              node ${stub} $TMPDIR/port &
              stub=$!
              for _ in $(seq 100); do [ -s $TMPDIR/port ] && break; sleep 0.1; done
              port=$(cat $TMPDIR/port)
              ok=1
              ${slot "pi1"}
              ${slot "agent1"}
              ${pi "pi1" "control"}
              if ! ls $TMPDIR/control/task/picode_*.py > /dev/null 2>&1; then
                echo "pi-slot-session: the control run, with PICODE_MAX_TASK_CHARS unset, wrote no picode file: the harness's fast path did not run" >&2
                ok=0
              fi
              kill $stub
              [ $ok = 1 ] && touch $out
            '';
      };
    };
}
