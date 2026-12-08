# Reflection on the daily report of 8 December 2026

Signed: Fable principal engineer, briefed by the lenovo coordinator. Numbers were measured by me or my two evidence agents at about 12:20 UTC on 8 Dec; commands are in the last section.

## Verdict

The parts are mostly sound, but the architecture is wrong in two ways. It has no acceptance loop: "merged" is the state the system optimises, and "used" is nobody's job but the owner's. And the platform's main product is the platform. The day was motion, not delivery.

## What the day shows

- 446 PRs merged in 14 days (M1). 116 touch `pkgs/exec-pool`; 42% of titles name the pool, coordinator, queue, quota or shipper. I found no title describing something a user would notice.
- The pool itself, 14 days: 1,172 transitions to running, 16 to succeeded, 460 to cancelled (M2). Of the last 400 tasks, 9 succeeded and 331 were cancelled (M3). I could not verify how many cancels are normal session ends.
- Deploy lag: acer 36 commits, msi 75, asus 86, black-pi 132, the oldest missing merge 29 to 156 hours old (M4).
- $4,234 API-equivalent in 14 days, $3,049 of it Opus (M5). Cost per live-verified delivery is not computed (#1195).

## Where the report is wrong or silent

- The scheduled gate on main is red: head `eba0f28a` (#1255, merged today), check `execution-pool-vm`, last green `03ce2b83` (M6). The report calls that gate "the backstop" for unverified heads and does not say it is failing. A PR merged today broke the pool's own VM test, or the test flakes. I did not find which.
- "0 requests for 14 days" is 12 days: the 14-day gateway total is 259, all on 26 Nov (M7).
- "0 of 400 on Pi" matches `exec-pool list`, but Prometheus counts 9 Pi runs in 14 days (M2). Not reconciled.
- #1208 is closed while its live acceptance is still owed.
- My brief cites a process document under docs. None exists; the rules live in `goals.md` and `CLAUDE.md`.

## The candidates

**1. exec-pool as a home-built queue and runner: simplify, freeze.** First commit 23 Nov. Fifteen days later: 19,726 lines of Rust, 39 migrations, 45 commits to a 3,003-line `queue.rs` (M8). The queue core works (median wait 9.8 s, M2). What is wrong is everything stacked on it before use: quota admission is deployed off and would park the new check tasks if switched on, the shipper runs dry, the check lane, Pi check, slot probe and `mayDeploy` are merged and off. Its own contract says "a merge is not an activation" (`docs/records/execution-pool-contract.md`). Do not replace it; a rewrite is more motion. Stop adding to it.

**2. Coordinator, in-session reviewer, 9/10 on exact head: keep the independent review, simplify the rule.** #1217 had 18 commits, 10 of them merges of main, 8 grade comments, 26.6 hours. #1285 was graded 9/10 three times in 2.4 hours (M1). Every merge of main voids the grade and buys another Opus review of an unchanged diff. The cause is many sessions writing one crate at once: 64 PRs touched `queue.rs`, and 17 touched `scripts/glue-ratchet.allow`, which is empty on main. And the grade did not stop today's red gate.

**3. Merge decoupled from deploy, deploy owner-gated: replace with a cadence.** This is the real fault. The deploy path works: 13 good deploys in 7 days, median merge-to-deploy 1.9 hours for PRs that reached a host (M4). But nothing forces it, so 28 to 52 merged PRs per host have never been deployed (M4). The gate should be on the day's deploy, not on each issue, and merging should slow when lag grows.

**4. The local lane: stop building, prove once, or park.** llm-gateway dates from 15 Oct, Pi from 16 Oct, Paddock from 21 Nov (M8). The gateway served 259 requests in 14 days, all on one day. `goals.md` records Paddock at 1.2 tokens per second; at that speed 10,000 output tokens take 2.3 hours. I did not measure the speed. The lane has had weeks of parts and no end-to-end run.

**5. Gates: keep.** Push gate median 10 minutes, p90 27 (M4). Median PR open-to-merge is 14 minutes (M1). Gates are not what stops use. The full gate takes 55 minutes at median and 118 at p90 on acer (M4), fine three times a day if someone acts on red.

**6. Sleeping hosts: keep, but plan around them.** msi and asus were up 37% of the last 7 days (M9). A fair power choice, but the check lane and the Pi lane live on hosts that are off 63% of the time, so their deploys must be scheduled at wake.

**7. Cost in long Opus sessions: replace.** Three pool sessions running now are 19 hours old (M3); p95 session age is 10 hours (M9). The coordinator's options one and two (fresh session per follow-up, Sonnet for workers and reviewers) are right.

## Five changes, in order

1. **Today:** find and fix or revert the red `execution-pool-vm` check, then deploy main to acer, then msi and asus in their window. Run the owed acceptance for #1213, #1208 and #1230.
2. **Freeze exec-pool:** no new features or migrations until each merged-off feature is on with live evidence, or removed. One writer session at a time in `pkgs/exec-pool`.
3. **One Pi proof by Friday 11 Dec:** one real issue, implemented locally, checked, merged. If it fails or takes a day, park the lane and Paddock with it.
4. **Daily deploy, and close on live evidence:** a green scheduled gate each morning triggers a deploy of acer; msi and asus follow at 08:30. An issue closes when its acceptance ran live, never on merge. The daily report leads with deploy lag and accepted items, not merged PRs.
5. **Cap sessions:** fresh session per follow-up, Sonnet for reviewers and routine workers, Opus by exception.

**Stop:** dashboards and alerts about the pipeline (7 `ExecPoolSessionStalled` are firing unanswered, M9), #295 regrades, new lanes, counting PRs.

## What only the owner can decide

- Today's deploys, and whether the coordinator may run the daily acer deploy (`mayDeploy`, #1276).
- Whether a grade survives a clean merge of main that leaves the PR's own diff unchanged.
- The Friday deadline for the local lane, and what "park" means for asus.
- The quota budget figure (#1195), and Sonnet as the default.
- Whether msi and asus keep sleeping.
- #1267 and #1281.

## Measurements

- M1: `gh pr list --state merged --search "merged:>=2026-11-24" --limit 1000 --json ...`; `gh pr view 1217 --json commits,comments` (also 1285).
- M2: Prometheus `increase(exec_pool_transitions_total[14d])` by `to`; `increase(exec_pool_run_seconds_count[14d])` by `agent`; queue wait from the agent's read.
- M3: `exec-pool list --limit 400`, counted by `status` and `agent`.
- M4: `shipping_deploy_lag_commits`, `shipping_deploy_lag_hours`, `shipping_pr_not_deployed`, `shipping_deploys`, `shipping_pr_phase_hours`, `shipping_gate_seconds`.
- M5: `sum by (model)(increase(claude_code_cost_usage_USD_total[14d]))`.
- M6: `homelab_scheduled_gate_red`.
- M7: `sum(increase(llm_gateway_requests_total[14d]))`, and the same per day.
- M8: `wc -l` under `pkgs/exec-pool/src`; `ls pkgs/exec-pool/migrations`; `git log --since=14.days --first-parent origin/main` per path; `git log --grep`.
- M9: `avg_over_time(up[7d])`; `exec_pool_session_age_seconds`; `/api/v1/alerts`.

Not verified: code quality of exec-pool, the meaning of 331 cancels, which PR broke the gate, Paddock's speed, the provider allowance, and whether booted and running systems differ.
