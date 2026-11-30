# Goals: one priority queue

The direction this queue serves: [vision.md](vision.md), its four parts: (1) a platform, (2) an agent runtime
trusted with long work, (3) a system that tells us whether it got better, (4) local inference that earns its place.
Realigned on 30 Nov 2026 against vision.md and the open and recently updated issues and pull requests in
sammasak/nixos-config (everything updated since 26 Nov), paddock, herman, devenv-platform and skills, read with
`gh api` (REST; the pool's proxy refuses GraphQL and search). What shipped before 27 Nov is in git history and the
closed issues.

## Rules of the road

- Iterate, do not perfect: each item is one small change that fixes a pain we have now. Only a finding that makes a
  change unsafe, or means it does not fix the problem, blocks a merge; the rest go on a follow-up list.
- One priority queue, no calendar. Tiers follow vision.md: breaks first (an alert firing with no cause, a host off
  main, DNS), then the runtime (part 2), then measurement (part 3), then local inference (part 4). Inside a tier,
  the item that has waited longest (oldest issue) moves up, so no topic starves. An urgent break (DNS, data at
  risk) jumps the queue.
- The modernization under [#295](https://github.com/sammasak/nixos-config/issues/295) is the top tier until its
  inventory reads done. Breaks (DNS, data at risk, a host off main) still jump it; everything else in the queue keeps
  its order below it.
- No dedicated benchmarks. Ship behind a switch scoped to one host, slot or model and compare on the running system.
- Every queued item names its issue or pull request, the host it needs and one line of "done when".
- Pull requests ship on the session's narrow check on its own head, an independent 9/10 review of that head and a
  textually clean merge; nobody re-runs a merge check on current main. The scheduled gate on acer (three runs a day)
  is the backstop, and a clash between two clean merges costs one fix-forward pull request.
- Review is sized by risk (skills#175): only credentials, the pool runner, firewall rules and listeners get the
  orchestrated review.
- "40 min build time is crazy": a gate that long is a defect to fix (Check tuning), not a cost to accept.
  "anytime a worker builds something it should be put into the cache".
- Work is dispatched as pool sessions (`exec-pool start`, then `exec-pool send`), never to Herdr panes. The one
  exception is the agent `paddock` on asus, which needs the GPU.
- Prefer upstream nixpkgs modules and built-in features over home-made services.
- Paddock upstream work runs as two tracks on the fork: track 1, Nix support then plain devenv
  (paddock#32, "NOT OUR DEVENV-PLATFORM since this isnt ours!"); track 2, MoE served from SSD (paddock#33). Every
  fork PR is reviewed by the rubric in paddock#22; branches are cut from upstream main and kept up to date with it.
  Nothing is opened on truespar/paddock.
- Owner gates: only what no agent can do (physical access, a real-terminal sudo, money, an account-level
  credential, an approval the owner reserved). Those are in the last section and nowhere else.

### Night mode

- Night is for shipping: "focus on shipping and not so much on small regressions during night". A red gate step is
  one queued item, not an urgent break.
- msi and asus are off 21:00 to 08:30 CET and are never woken; acer and lenovo keep working the queue at night.
- acer deploys are batched at night (about 02:30 or 07:30 CET), when slots are fewest: a deploy build beside four
  busy slots caused eight memory kills on 26 Nov (#827).

## Modernization (#295)

The charter is the coordinator's comment of 30 Nov on #295; the inventory there is the record. Working rules:

- Small PRs, one module or one cohesive group each; sessions in flight touch disjoint paths.
- "Strictly passing": a refactor PR shows every host's toplevel drvPath unchanged between base and head, listing
  each host and both paths' hashes. A PR that changes a drvPath names every changed host and why, and is deployed
  and checked like any other change. The session's narrow check and an independent 9/10 on the exact head, as always.
- No new framework or abstraction without a demonstrated benefit written in the PR: flake-parts, a dendritic
  layout and the like are judged on the inventory's evidence, not adopted by default.
- Each merged PR updates its inventory row on #295 (grade, remaining deficiencies).

## Queue, in pick-up order

| # | Issue or PR | Host | Done when | Serves |
|---|-------------|------|-----------|--------|
| 1 | [#295](https://github.com/sammasak/nixos-config/issues/295) modernization | acer, msi by day | every module has an independent 9/10 or better review, hosts read as a short list of capabilities, the folder layout and conventions are documented in one page | 1, a platform |
| 2 | Owed deploys (below), [#949](https://github.com/sammasak/nixos-config/pull/949) | msi, asus | msi-ms7758 and asus-b460m run current main with a clean post-deploy check; then asus's RGB lights read off after its next 21:00 power-off | 1, the platform runs what main says |
| 3 | [#14](https://github.com/sammasak/nixos-config/issues/14) | lenovo | AdGuard's scoped DNS ports (#878) answer a tailnet query and refuse one from outside; then close it. Oldest open issue (3 Oct) | "DNS stays up" |
| 4 | [#646](https://github.com/sammasak/nixos-config/issues/646) finding 8 | acer | a finished session whose branch has no pull request is flagged on the pool's session report | 2, agents stay visible |
| 5 | [#646](https://github.com/sammasak/nixos-config/issues/646) finding 9 | acer | the v0.1 acceptance script runs in a VM and prints PASS, FAIL or UNTESTED per criterion | 2, a runtime trusted with long work |
| 6 | [#898](https://github.com/sammasak/nixos-config/issues/898) | acer | devenv's state is kept per slot across turns, so a turn's first warm-up is warm (the 30 Nov reading: the Nix caches alone did not move it); or #898 closes with that note | 2, long work on any slot |
| 7 | [#903](https://github.com/sammasak/nixos-config/issues/903), [#827](https://github.com/sammasak/nixos-config/issues/827) | acer | memory pressure lands on the slot that grows, not on the shared 9 GiB slice; kills per busy hour on acer fall (10 in the night of 26 to 27 Nov) | 2, long work survives |
| 8 | draft PR [#972](https://github.com/sammasak/nixos-config/pull/972), [#971](https://github.com/sammasak/nixos-config/issues/971) | acer | a Codex session parks and resumes the same native session on another slot through a live canary, with the checkpoint criterion of 29 Nov settled on #971 | 2, work continues on any host |
| 9 | [#624](https://github.com/sammasak/nixos-config/issues/624) | none | each firing alert has a delivered receipt with its cause; the investigations of 27 and 28 Nov that ended "no report after 180 minutes" get a reason | 3, alerts are few and say what to do |
| 10 | [#625](https://github.com/sammasak/nixos-config/issues/625) | acer | Shunt kept or removed on acer pool1 from its per-arm cost and turn series (the 2 Dec decision) | 3, judged on the running system |
| 11 | [#806](https://github.com/sammasak/nixos-config/issues/806) | acer | report, SQL and dashboard agree on the deployed generation for unpriced, mixed and zero-priced sessions (#955); the ledger reads per model and agent | 3, where money went |
| 12 | [#835](https://github.com/sammasak/nixos-config/issues/835), draft PR [#918](https://github.com/sammasak/nixos-config/pull/918) | acer | the full gate stays well under 40 min (25.8 on 29 Nov, 123 on 27 Nov) and every worker build lands in the cache; #918 fits acer's budget or is closed | 3, no long test rituals |
| 13 | [#837](https://github.com/sammasak/nixos-config/issues/837) | acer | the next scheduled run records `step=check-tuning result=pass` and Check tuning below is refreshed from its table; then close | 3, where time went |
| 14 | [#966](https://github.com/sammasak/nixos-config/issues/966) | acer | the first test-changing pool session records its selected runtime check (head, backend, host, minutes) or marks it owed; source shipped in #970 | 3, no long test rituals |
| 15 | draft PR [#969](https://github.com/sammasak/nixos-config/pull/969), [#965](https://github.com/sammasak/nixos-config/issues/965), [#967](https://github.com/sammasak/nixos-config/issues/967) | acer | `post-deploy-check-nspawn` builds on an admitted builder with all five assertions, a red control and cleanup, and its cost beside the VM check; else the draft closes and the VM check stays | 3, cheaper checks |
| 16 | skills [#180](https://github.com/sammasak/skills/issues/180), [#181](https://github.com/sammasak/skills/issues/181) | none | their acceptance lists read done after skills PR 184, and both close | 3, scoped test work |
| 17 | [#874](https://github.com/sammasak/nixos-config/issues/874) phase C, [#807](https://github.com/sammasak/nixos-config/issues/807) | asus | Paddock serves real Pi work: the GPU repro, baseline runs, then 20 local-lane tasks at a local share of 50 percent or more | 4, local models useful to the fleet |
| 18 | paddock [#23](https://github.com/sammasak/paddock/issues/23) (track [#32](https://github.com/sammasak/paddock/issues/32)) | acer | flake packages on a branch from upstream main, built on acer with hashes matching asus's, the CUDA pack rebuilt bit-identical | 4, fit for upstream |
| 19 | paddock PR [35](https://github.com/sammasak/paddock/pull/35), PR [38](https://github.com/sammasak/paddock/pull/38) (track [#33](https://github.com/sammasak/paddock/issues/33)) | acer | PR 35's 8/10 findings fixed to 9/10 under rubric #22; PR 38's red engine test (677 pass, 1 fail) green or dropped | 4, MoE from SSD, fit for upstream |
| 20 | paddock PR [34](https://github.com/sammasak/paddock/pull/34), [#37](https://github.com/sammasak/paddock/issues/37) | acer | the shared-expert fix stands alone on upstream v0.1.22 under rubric #22; the fork's active branches are reconciled with v0.1.22 (Inkling 2 Mini: no path on the RTX 3070, stopped) | 4, fit for upstream |

Closed on 30 Nov: [#879](https://github.com/sammasak/nixos-config/issues/879) (PR #976),
[#626](https://github.com/sammasak/nixos-config/issues/626) (the 300K window rejected in #875) and
[#825](https://github.com/sammasak/nixos-config/issues/825) (main `ccd37f0a` passed the full gate on 29 Nov).

Housekeeping, outside the queue: pi-harness [#26](https://github.com/sammasak/pi-harness/issues/26) closes once its
pin is confirmed at devenv-platform main 358f2c28; devenv-platform [#155](https://github.com/sammasak/devenv-platform/issues/155)
once a Loki reading shows no text fields; skills [#104](https://github.com/sammasak/skills/issues/104) and
[#128](https://github.com/sammasak/skills/issues/128) once a slot's review uses the shipped prompts.

### Not now, because

- [#968](https://github.com/sammasak/nixos-config/issues/968) (CUDA test on asus): gated on #965 and the nspawn pilot (15), and needs a free asus window.
- [#964](https://github.com/sammasak/nixos-config/issues/964): a tracker; its slices are queue 14, 15 and 16.
- [#973](https://github.com/sammasak/nixos-config/issues/973) (NixOS Facter) and devenv-platform #156 to #166: orchestration research; vision.md names no container orchestrator.
- devenv-platform [#171](https://github.com/sammasak/devenv-platform/issues/171): reuse of native test evidence in a devenv consumer; its own text picks it only after queue 14, 15 and 16 and on a consumer's friction.
- [#838](https://github.com/sammasak/nixos-config/issues/838) (122B, then 397B on asus): after Paddock serves real work (17).
- [#834](https://github.com/sammasak/nixos-config/issues/834), skills [#167](https://github.com/sammasak/skills/issues/167), [#168](https://github.com/sammasak/skills/issues/168): Shunt pilots for Codex and Pi; only after queue 10 decides Shunt.
- [#600](https://github.com/sammasak/nixos-config/issues/600), [#491](https://github.com/sammasak/nixos-config/issues/491): milestone and epic; their work is queue 9 to 13 and 17.
- paddock PRs [1](https://github.com/sammasak/paddock/pull/1), [2](https://github.com/sammasak/paddock/pull/2), [3](https://github.com/sammasak/paddock/pull/3), issues #24 to #31: the next steps of the two tracks, after 18 to 20.
- llm-gateway [#69](https://github.com/sammasak/llm-gateway/issues/69): request id in a header, blocked.
- skills [#176](https://github.com/sammasak/skills/issues/176): a wording fix with no runtime effect.
- devenv-platform [#129](https://github.com/sammasak/devenv-platform/issues/129): step A merged, no pain seen since.
- herman is parked for the platform sprint: #1, #3, #7, #9, #10, #11, #14, #15, #21, #22, #25, #27, #29, #30, #85, #88.

## Shipped last week (27 to 29 Nov)

- Pool runtime: one-shot `gh`, bounded drain waits, past wakes refused, unknown cost (#950, #952, #954, #955, #961).
- Alert receipts: ntfy publishes logged and shipped; a red fixed by a newer green is no fail (#956, #960, #963).
- Gates: ruff in the fast set, Check tuning's table, runtime-assertion selection, main green again (#957 to #959, #970, #974).
- Shunt: `shunt-metrics --worker` reads trashed homes (#962).
- herman: the changelog gate's unmarked amendments (herman PR 90). skills: PR 184 (PR 169 is in the owner list).

## Owed deploys and reads

Order: msi and asus by day in their power window (08:30 to 21:00 CET), acer batched at night, lenovo when its pool
or coordinator changes need it. A deploy of asus restarts `paddock.service` and resets the GPU power limit, so no
asus deploy while the agent `paddock` measures.

| Host | Running | Owed |
|------|---------|------|
| msi-ms7758 | `3ae473ac` (26 Nov) | a deploy of current main the next time it is on by day |
| asus-b460m | `47278019` (26 Nov) | a deploy of current main the next time it is on by day, then the RGB power-off check of #949 (lights off after its 21:00 power-off) |
| acer-swift | the pool runner of 26 Nov (per coordinator, not read here) | current main at the next night batch |
| lenovo | `0bd1b958` (per coordinator, 26 Nov, not read here) | nothing queued that needs it |

## Quality gate for a local-model task

All machine-checked, under 5 minutes, and it never takes the model's word:

1. A check prepared by a hosted agent fails on the base and passes on the head, run by the gate.
2. The check file is byte-identical to the prepared one.
3. The diff touches only the files in scope and at most 60 changed lines.
4. The repository's fast lints pass.
5. One cheap hosted review that may only say "unsafe" or "does not fix the problem".

Fail: one retry with the check's output. Second fail: a hosted agent finishes it and the task counts as rescued.
A model keeps the lane while its local share holds 50 percent or more after 20 tasks. `scripts/local-lane.py`
runs it; llm-gateway's and herman's pre-push gates can still refuse Pi's own push (a `pool/*` skip is the owner's
call). The next lane tasks are picked under #807 when asus serves a local model again (queue 17).

## Check tuning

Owner, 25 Nov: "keep count of how we can fine tune testing so that we can have some small and fast checks applied and
only run long gates even less often". Per-step seconds sit in Loki's `{job="platform",kind="gate-step"}` records;
`scripts/check-tuning.py` reads them and the scheduled gate writes its table (#959). "Caught" means a fix commit or
pull request names the check as what failed. The full gate runs only as the scheduled gate (acer, three runs
a day, when main moved) or `just full-gate`; `scripts/pool_merge_check.py` picks a session's narrow checks
from its changed paths.

Scheduled gate runs since the last realignment: 27 Nov 03:20 CET pass on `4fc17399` in 7401 s; 29 Nov red on
`16b40fcb` in 3393 s on `fleet-contract-test` alone (fixed by #974); 29 Nov pass on `ccd37f0a` in 1540 s, with a
manual `just full-gate` of the same head in 1516 s.

| Check or step | Typical minutes | Real defects caught (commit or PR) | Depends on |
|---|---|---|---|
| Whole scheduled gate | 25.8 on 29 Nov; 123 on 27 Nov 03:20; 26.0 mean over 7 runs to 26 Nov | #759, #795, #814, #828, #855, #885; the five reds of 26 Nov 18:20 (#931, #936, #938, #939, #942); #974 | everything |
| lint-comments, lint-shell, deploy-rs-pins | seconds | lint-comments 9d7cec2a (#800); shellcheck d947c2a2 (#795) | `.nix`, `.sh`, `.py`; devenv and flake locks |
| fmt-check | 10 s | 747a1f71 (#684) | every `.nix` |
| secrets-verify | 0 s | none traced | `secrets/` |
| nixos-push-eval (`nix flake show`) | 2.3 mean (7 d to 26 Nov) | 24cb9892 (#797) | every flake output's attribute set |
| gate probe | 4.2 mean (7 d to 26 Nov) | none traced | every host |
| nixos-flake-check | 14.7 mean, 64.6 worst (7 d to 26 Nov) | `execution-pool-vm` (#795); ruff E501 (#787, #931); `legacyPackages` (#828); a failed output listing (#856) | every check and every x86 host |
| workers-eval-test | 2.1 mean | #781, #736, #914 | gate probe, `modules/workers/` |
| seventh-host-test | 3.2 mean | the AdGuard anchor (#885) | hosts.nix, fleet.nix, every host |
| test-fleet-contract | under 1 with a realized probe; 11.5 beside a flake-show | rule tests' series labels (#947); the journal fixture's ntfy port (#974) | the probe, `modules/core/fleet.nix`, journal fixtures |
| scorecard-test | 1.5 to 6.8 | the bare `"factum"` (#942) | `pkgs/scorecard/`, module sources |
| `nix build .#exec-pool` | 6 to 14 | `tests/queue.rs` (#935) | `pkgs/exec-pool/` |
| shunt-metrics-test | 0.5 (28 s on 29 Nov) | df0f5007 (#759) | probe, `scripts/shunt-metrics.py` |
| shipping-metrics-test | 1 s on 29 Nov | none traced | `scripts/shipping-metrics.py` |
| ollama-gpu-test | 0.03 | asus's MemoryMax (#855) | `hosts/asus-b460m/`, the ollama module |
| deploy-recipes-test | 0.03 | the installed `exec-pool-drain` (#863) | Justfile, flake.lock |
| The other tests in `tests` (devenv.nix) | 3.8 summed | measurement and qa-push (#936, #938), codex-egress (#939) | most read the gate probe |
| grafana-dashboards | 2.6 mean | #814 | black-pi's dashboards and rules |
| execution-pool-vm | 6.1 to 11.7 | `execution-pool-vm` (#795) | `modules/workers/`, `pkgs/exec-pool/` |
| pool-merge-check: host evaluation | 57 s mean, 441 min in 24 h (to 26 Nov) | lenovo's sam.memory budget (#794, #799) | the host's modules and `hosts/<dir>/` |
| A deploy of acer | about 50 with four slots busy | none traced | acer's closure, slot load |

The slowest, with the cut for each: (1) host evaluation, repeated by the probe, the flake check, seventh-host and
workers-eval: one shared evaluation (#924's tree-keyed record skips a tree already evaluated); (2) the flake check
under slot load: the gate alone on acer, cargo under the lock (#876); (3) a deploy of acer beside busy slots: night
batches. A cache saves at most the building, about 22 % of a gate; evaluation is more than half.

### Escapes still without a narrow check

| Escape | Smallest check that would catch it |
|---|---|
| #777: every pane turn on acer failed with a herdr parse error | one session turn through a pane on a slot before the merge |
| #912: `pkgs/scheduled-gate` failed ruff E501 at build, stopping acer's and msi's deploys (fixed by #931; ruff now in the push fast set, #957) | a PR touching `pkgs/<name>` builds that package as its narrow check |
| #926: exec-pool's `tests/queue.rs` stopped acer's deploy (fixed by #935); the PR ran `cargo test --bin exec-pool` only | the same rule: `nix build .#exec-pool` runs every test target |

Rule for every session: a reply states the minutes of each check it ran and what any failure caught. An escape gets
a row above and a narrow check, not a longer gate.

## Hosts and slots

Placement order: acer, then msi, asus last (it carries ollama, Paddock and the GPU). At night only acer and lenovo
take work.

| Host | Slots | Note |
|------|-------|------|
| acer-swift | `pool1` to `pool4` | Shunt on `pool1`; `pool4` light (1G reserve, CPUWeight 100 against 200, CPUQuota 200%), the slice 9G; offers claude and pi, and codex on the owner's ChatGPT login |
| msi-ms7758 | `pool1` to `pool4` | offers claude; off 21:00 to 08:30 |
| asus-b460m | none | ollama (one resident model, 130 W cap), `paddock.service`, agent `paddock`; off 21:00 to 08:30 |

Pool4's price: keep it while acer's 24 h throttle increase stays within half again of the three-slot day and the
memory kills fall below 26 Nov's bursts (`sum(increase(node_cpu_core_throttles_total{node="acer-swift"}[24h]))`,
`max_over_time(homelab:node:hwmon_temp_max_celsius{node="acer-swift"}[24h])`, `exec_pool_memory_kills_total`);
otherwise drop it (`slots = 3`, `light.slots = 0`).

No slot holds a GitHub key: slots push through acer's GitHub sidecar and private clones go through the proxy.

## Horizon (direction only, no work scheduled)

- The pool as a coding platform: any repository, guest users (vision.md).
- The app platform, epic [#557](https://github.com/sammasak/nixos-config/issues/557): next step is to register one real app. Apps in the registry today: 0.

## Only the owner can do

- skills PR [169](https://github.com/sammasak/skills/pull/169): awaiting the owner's approval. GitHub shows it
  merged on 28 Nov 11:40 UTC under the sammasak account; the owner's approval of that merge is not recorded.
- [#653](https://github.com/sammasak/nixos-config/issues/653) slice 4: per-task tokens need a GitHub App and its key, an account-level credential.
- [#645](https://github.com/sammasak/nixos-config/issues/645): booting the gaming entries on asus and msi is physical; accepted untested.
- [#601](https://github.com/sammasak/nixos-config/issues/601), draft PR [#616](https://github.com/sammasak/nixos-config/pull/616): the kernel fix needs a physical reboot of black-pi.
- [#474](https://github.com/sammasak/nixos-config/issues/474): naked-pi is offline; powering it on is physical, then the issue's copy step precedes its deploy.
- Pi in msi slots: msi as a recipient of `claude/*.yaml` and in the `gateway-api` listener's `from` is a secrets change.
- Claude usage: the weekly limit stopped the #879 investigation on 29 Nov; more headroom is money.
