PR body for #1706, paddock#87 R1: the VRAM expert hot tier goes from `moe_offload.vram_gb` 0.65 to **0.85**.

**Why 0.85, not 1.05.** At 1.05 the first token comes 5.5% later at 30K tokens, which is over the 5% prefill-regression limit. At 0.85 it is 2.2% later, for 10% more decode at 30K. At 1.05 and above, the KV plan's leftover caps the slot cache at 1.02 GiB, which is 13 slots per layer, so 1.25 and 1.45 load the same cache as 1.05. The service's `vram_budget` is 7500 MiB.

**Pi-shaped set** (4 prompts of 350 to 1559 tokens; 21 Dec, 130 W cap):

| vram_gb | slots per layer | TTFT mean (s) | decode (tok/s) | slot hit | GPU peak (MiB) |
|---|---|---|---|---|---|
| 0.65 (live before) | 8 | 4.88-4.92 | 17.74-18.06 | 24-27% | 6907 |
| **0.85** | **10** | **4.92** | **19.58** | **34.1%** | **7049** |
| 1.05 | 13 | 5.08 | 20.60 | 38.0% | 7273 |
| 1.25 / 1.45 | 13 (capped) | 5.04 / 5.09 | 20.67 / 20.82 | 38-39% | 7273 |

**Long context** (the service's runner, pack and TOML with only `vram_gb` changed; max_tokens 64; no CUDA errors in any run; the power limit stayed at 130 W, with single samples up to 132 W):

| vram_gb | prompt tokens | TTFT (s) | vs 0.65 | decode (tok/s) | GPU peak (MiB) | date |
|---|---|---|---|---|---|---|
| 0.65 | 29,764 | 166.7 | base | 19.0 | 6899 | 22 Dec 11:47 |
| **0.85** | 29,764 | **170.3** | **+2.2%** | **21.0** | **7059** | 22 Dec 09:17 |
| 1.05 | 29,764 | 175.5 / 175.8 | +5.3% / +5.5% | 22.7 | 7283 | 22 Dec 09:14 / 12:01 |
| 0.65 | 119,228 | 679.9 | base | 19.0 | 6899 | 22 Dec 11:47 |
| 1.05 | 119,228 | 712.2 | +4.8% | 21.9 | 7279 | 22 Dec 09:21 |

- **Drift control:** 1.05 at 30K gave 175.5 s at 09:14 and 175.8 s at 12:01, 0.2% apart, so runs from different windows compare.
- **0.85 at 119K:** not measured. At 30K, 0.85 costs less than half of 1.05's TTFT increase, and 1.05's cost does not grow with context (5.5% at 30K, 4.8% at 119K), so 0.85 at 119K should land near +2%.
- **VRAM:** the peak stays flat from 30K to 119K, so prefill scratch is not the limit.
- **Refused prompt:** a 144,270-token prompt was refused before prefill (`context_length_exceeded`, max_ctx 131072).

**Rule 8 after-reading, owed after deploy** (on asus, `~/paddock-runs/w/vram87`):
- the short set: `python3 -I bench.py http://192.168.10.113:11540 after-0.85`;
- the 30K prompt: `python3 -I bench.py http://192.168.10.113:11540 after-0.85-30k prompts-30k.json 64`.

119K is left out of the live reading: at `max_batch=1`, its 12-minute prefill would block the fleet.
