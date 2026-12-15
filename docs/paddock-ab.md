# Paddock model A/B

How a Paddock model A/B runs today. The arm label is the served model's file stem, already present as Paddock's
`gen_ai_request_model`.

## Arms

The arms file is `modules/homelab/paddock-arms.nix`. The experiment option is `homelab.paddock.experiment` (#1486),
which takes `name`, `model`, `modelSource`, `sha256` (per shard), and optional `contextLength`. It drives pi-nix's
`MODEL`, `pkgs/llm-bench/models.nix`, and the gateway toml id. A new assertion ties the gateway id to asus's served
stem.

## Verification

`paddock-verify` checks the sha256 of each shard before the hardlink. The pre-start checks run inside asus's
activation. Both GGUFs stay staged on asus (153 G free); the stale Qwen3.6 GGUF is deleted after the run.

## Switch and rollback

A switch or rollback is three deploys in order: asus, acer, lenovo.

```bash
just deploy asus-b460m && just deploy acer-swift && just deploy lenovo
```

That order puts Paddock on the new arm first, then the gateway id, then pi-nix's `MODEL`. The exact rollback command
is written down before the switch, and one rollback is timed. Both GGUFs stay staged, so the rollback only re-verifies
the stable shards.

## Per-arm evaluation

Each arm runs: `perf:bench` x3 (paddock#69), each committed as JSON under `docs/records/paddock/<arm stem>-<YYYY-MM-DD>.json`;
one fixed five-rung ladder (the same five tasks on both arms) via agent-run; one long-context read past 60k tokens;
real Pi use. B runs half a day (08:30 to 13:00). A summary comment goes on #1483.

## Where readings land

`docs/records/paddock/` for bench JSON; #1483 comments for the summary; the llm dashboard (rows: Model, Gateway,
Harness, Agent-run) with `$arm` from `gen_ai_request_model`; `PaddockDecodeSlow` alert (#1491, #1494) at 1.3x the
stable arm, gated by the power-window PromQL; `arm` in agent-run journal lines (#1490), plus `elapsed_s` and `rounds`.

## Promotion rule

Promote B only if all hold: B's ladder passes at least A's count, and either passes more or takes at least 15% less
elapsed time at equal passes; `perf:compare` exits 0; MemAvailable stays at or above 6 GiB on asus;
`PaddockDecodeSlow` never fired; the hash is verified (`paddock-verify` active, no mismatch).
MemAvailable is read in steady serving only: the minimum of `node_memory_MemAvailable_bytes` on asus over the arm's
half day, excluding the 10 minutes after any paddock.service start and any window with a build running beside the
service. On 15 Dec the stable arm itself read 6100 MiB in benches and 4363 MiB in a restart transient, so the 6 GiB
floor is provisional until the stable arm has a steady-serving reading (#1483).
