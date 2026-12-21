# Paddock Phase A, live set (E1, E2, E7), 16 Dec 12:25-13:20

Live production Paddock on asus: runner 0.1.23 (pin b898c8da), Qwen4-35B-A3B-UD-Q4_K_M, max_ctx 131072, max_batch 1,
host K/V (ram_gb 2.5), slot cache off, MTP speculative decoding on. Workload: greedy, seed 7, thinking off. Each step
waited for 20 s with no running or waiting request.

- `perf-bench-*.json`: `perf:bench` x3 (paddock fork 76415de): ~657-token prompt, TTFT 3.96 s, prefill 166 tok/s,
  decode 13.20 tok/s, VRAM 6758 MiB, runner RSS 25.0 GB, MemAvailable 5.93-5.99 GiB.
- `decodefull.jsonl`: per size, a cold haystack and its exact repeat, 128 forced tokens each.
- `ctxladder-65536.jsonl`: five needle questions on one 65k text, then an exact repeat (5/5 recall).
- `e2-phases.txt`: `nvidia-smi dmon` per phase (prefill, first decode, repeat decode).

| ctx | cold TTFT | prefill tok/s | decode after cold | repeat cached | repeat TTFT | repeat decode |
|---|---|---|---|---|---|---|
| 6923 | 39.3 s | 176 | 12.37 | 4096 | 16.5 s | 11.85 |
| 31560 | 185.2 s | 170 | 10.88 | 28672 | 16.9 s | 12.24 |
| 64301 | 384.4 s | 167 | 9.76 | 61440 | 16.8 s | 12.66 |
| 80776 | 486.9 s | 166 | 9.23 | 0 | 486.6 s | 9.23 |
| 129786 | 800.1 s | 162 | 7.77 | 126976 | 16.6 s | 12.38 |

E2: the link is Gen3 x16 under load (3290 of 3306 one-second samples; Gen1 only at idle). In both prefill and
decode, rxpci runs at a median of 12.5-15.5 GB/s, with SM 100%, 86-94 W against the 130 W cap, and the SM clock at
1950 MHz. The bus is saturated, and power and clocks are not the limit.

E7: every request since the 08:10 start is `origin="live"`. No `x-paddock-origin: batch` request was counted, and
nixos-config sets the header nowhere. So the engine's low-priority prefix class is not in use for agent-runs.
