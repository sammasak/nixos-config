PR body for #1706, paddock#87 R1: the VRAM expert hot tier goes from `moe_offload.vram_gb` 0.65 to 1.05.

**Runner cap.** On qwen4exp with max_ctx 131072, the KV plan's leftover limits the slot cache to 1.02 GiB, which is 13 slots per layer. 1.05 reaches that cap: 1.01 GiB is seated, and 1.25 and 1.45 load the same cache. The service's `vram_budget` is 7500 MiB.

**Pi-shaped set** (4 prompts of 350 to 1559 tokens; 21 Dec, 130 W cap):

| vram_gb | slots per layer | TTFT mean (s) | decode (tok/s) | slot hit | GPU peak (MiB) |
|---|---|---|---|---|---|
| 0.65 (live before) | 8 | 4.88-4.92 | 17.74-18.06 | 24-27% | 6907 |
| 0.85 | 10 | 4.92 | 19.58 | 34.1% | 7049 |
| 1.05 | 13 | 5.08 | 20.60 | 38.0% | 7273 |
| 1.25 / 1.45 | 13 (capped) | 5.04 / 5.09 | 20.67 / 20.82 | 38-39% | 7273 |

**Long context** (22 Dec, the service's runner, pack and TOML with only `vram_gb` changed; max_tokens 64; no CUDA errors in any run):

| vram_gb | prompt tokens | TTFT (s) | decode (tok/s) | slot hit | GPU peak (MiB) |
|---|---|---|---|---|---|
| 1.05 | 29,764 | 175.5 | 22.7 | 8.9% | 7283 |
| 0.85 | 29,764 | 170.3 | 21.0 | 7.3% | 7059 |
| 1.05 | 119,228 | 712.2 | 21.9 | 2.6% | 7279 |

At 1.05 the peak stays at 7283 MiB at both 30K and 119K, which is 217 MiB under the 7500 MiB budget. Prefill scratch does not grow with context, so 1.05 stays. A 144,270-token prompt was refused before prefill (`context_length_exceeded`, max_ctx 131072). There was no time for the 0.85 near-full run; at 30K, 0.85 is 3% faster to first token and 8% slower to decode. During the 119K prefill, power peaked at one 132.2 W sample with a 118.5 W mean; the limit stayed at 130 W.

**Owed:** the rule 8 after-reading on the deployed service: `python3 -I bench.py http://192.168.10.113:11540 after-1.05`.
