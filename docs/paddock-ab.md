# Paddock model A/B

How a model A/B on asus's Paddock runs today. The plan is nixos-config#1483; the first B arm, #1492, was reverted by #1503.

## Arms

`modules/homelab/paddock-arms.nix` holds the stable arm (model, modelSource, one sha256 per shard) and at most one
experiment. `homelab.paddock.experiment` (#1486, `modules/homelab/paddock.nix`) defaults to that file's experiment,
or null for the stable arm. acer's gateway model id, lenovo's pi-nix `MODEL` and the llm-bench labels read the same
file, and asus asserts that its served stem equals the file's, so an arm is set in that file and nowhere else.
An experiment takes `name`, `model`, `modelSource`, `sha256` (one per shard) and `contextLength` (the stable arm's
when unset). An arm's label is its served model's file stem, which Paddock reports as `gen_ai_request_model`.

`paddock-verify.service` stages each shard (a hardlink from modelSource, never a copy) and checks its sha256 before
Paddock starts; a mismatch leaves Paddock stopped with no restart loop. It runs once per arm change and at boot, not
on a Paddock restart: 110 s cold for the stable model.

## Switch and rollback

Stage the arm's GGUF under `/home/lukas/paddock-runs/models/` on asus inside its window, then merge the arm PR and
deploy from lenovo in this order: `just deploy asus-b460m && just deploy acer-swift && just deploy lenovo`. asus
serves the new model first, then acer routes `local` to it, then pi-nix expects it. asus's activation limit is
600 s (#1489, `flake-modules/hosts.nix`), since the verify runs inside the activation. A rollback reverts the arm
commit (`experiment = null`) and runs the same three deploys; both GGUFs stay staged. Write the rollback command
down before the switch and time one rollback.

## Evaluation per arm

- `perf:bench` three times (paddock#69), each committed as JSON.
- One fixed five-rung ladder through agent-run, the same five tasks on both arms.
- One long-context read past 60k tokens.
- Half a day of real use, 08:30 to 13:00.

Readings land in `docs/records/paddock/` (one JSON file per arm and date, `<arm stem>-<YYYY-MM-DD>.json`), as
comments on #1483, on the `modules/homelab/monitoring/dashboards/llm.json` dashboard per arm (its `$arm` variable
reads `gen_ai_request_model`; rows Model, Gateway, Harness and Agent-run), and in PaddockDecodeSlow
(`modules/homelab/monitoring/rules/paddock.nix`, #1491, armed after 24 half-hour traffic windows by #1494). It
fires when an arm's 30-minute p50 time per output token stays above 1.3 times the stable arm's 7-day p50 for 30
minutes, only inside asus's power window.
agent-run's result lines in acer's journal carry `"arm"` (#1490).

## Promotion

B replaces A only if all hold: its ladder passes at least A's count and either passes more or takes at least 15%
less elapsed time at equal passes; `perf:compare` exits 0; MemAvailable stays at or above 6 GiB on asus;
PaddockDecodeSlow never fired; the shard hashes verified.
MemAvailable is read in steady serving only: the minimum of `node_memory_MemAvailable_bytes` on asus over the arm's
half day, excluding the 10 minutes after any paddock.service start and any window with a build running beside the
service. On 15 Dec the stable arm itself read 6100 MiB in benches and 4363 MiB in a restart transient, so the 6 GiB
floor is provisional until the stable arm has a steady-serving reading (#1483).

Pi work against Paddock is day-only: asus, and Paddock with it, is off from 21:00 to 08:30.
