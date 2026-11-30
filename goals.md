# Goals: one priority queue

> "my prios: 1. nixos-config 2. paddock 3. agent runtime 4. nix "k8s" (yet to be started), the rest is not on my radar right now"
>
> "make sure the nixos gets done"
>
> "with best quality"
>
> "We need stronger clean code and minimal code comment enforcement"
>
> The owner, 30 Nov 2026.

Four topics in the owner's order, then what is off the radar, what is proposed to close, and the gaps against
[vision.md](vision.md). Realigned on 30 Nov 2026 (GitHub read at 11:41 UTC, 12:41 CET) against every open issue
and pull request in sammasak/nixos-config, the fork sammasak/paddock and sammasak/skills, and everything closed or
merged since 28 Nov.
Each open nixos-config issue and pull request appears exactly once below. What shipped before 30 Nov is in git
history and the closed issues.

## Rules of the road

- One queue, no calendar. Sections follow the owner's order. Inside a section: breaks first (an alert firing with no
  cause, a host off main, DNS), then the order of the list. An urgent break (DNS, data at risk) jumps everything.
- Slots go to #295 first, then Paddock, then the agent runtime. Nothing outside the four topics is started; a session
  already running on one finishes and ships. The pool claims higher priority first, so #295 sessions start at
  priority 9.
- Iterate, do not perfect. Only "unsafe" or "does not fix the problem" blocks a merge outside #295; other findings
  become follow-ups.
- The #295 bar (stricter, it overrides the line above for #295 PRs):
  - every host's toplevel drvPath, all six, in the PR body for base and head (`just drv-parity origin/main HEAD`,
    after #1012); a PR that moves a host names it and why and is deployed and checked;
  - every reviewer finding fixed or answered in the PR;
  - an independent 9/10 on the exact head, each of the five criteria (correctness, readability, simplicity,
    reusability, maintainability) at 8 or more;
  - the review ends with a whole-unit table, and only that whole-unit grade sets the unit's inventory row;
  - comment lines per touched file do not rise, and touched files have zero statix and deadnix findings.
- Pull requests ship on the session's narrow check on its own head, an independent 9/10 on that head and a clean
  merge. The scheduled gate on acer (three runs a day) is the backstop; a clash costs one fix-forward PR.
- Review is sized by risk (skills#175): credentials, the pool runner, firewall rules and listeners get the
  orchestrated review.
- "40 min build time is crazy": a long gate is a defect (Check tuning), not a cost. "anytime a worker builds
  something it should be put into the cache".
- Work is dispatched as pool sessions (`exec-pool start`, then `exec-pool send`); the one exception is the agent
  `paddock` on asus, which needs the GPU.
- Upstream nixpkgs modules and built-in features before home-made services.
- Owner gates are only what no agent can do; they are listed in full under "Only the owner can do", and elsewhere
  only as a cross-reference.

### Night mode

- Night is for shipping: "focus on shipping and not so much on small regressions during night". A red gate step is
  one queued item, not an urgent break.
- msi and asus are off 21:00 to 08:30 CET and are never woken; acer and lenovo keep working at night.
- acer deploys are batched at night (about 02:30 or 07:30 CET): a deploy build beside four busy slots caused eight
  memory kills on 26 Nov (#827).

## 1. nixos-config

End goal: "One modular NixOS configuration. A machine gets a role by turning on a module." (vision.md, part 1), and
under #295 every module earns an independent 9/10. The record is
[docs/modernization.md](docs/modernization.md) (the same text is the body of
[#295](https://github.com/sammasak/nixos-config/issues/295)): inventory, lanes A to D, start order. Not repeated here.

Rows at 9 or more: **0 of 175**.

Done 30 Nov: inventory and plan [#988](https://github.com/sammasak/nixos-config/pull/988); D1
[#995](https://github.com/sammasak/nixos-config/pull/995); C1 [#1002](https://github.com/sammasak/nixos-config/pull/1002)
(carried #992, merged with it); B1 [#1000](https://github.com/sammasak/nixos-config/pull/1000); C3
[#1001](https://github.com/sammasak/nixos-config/pull/1001); A3
[#1003](https://github.com/sammasak/nixos-config/pull/1003); claude-code whole-unit row 6/10
[#998](https://github.com/sammasak/nixos-config/pull/998); D9
[#999](https://github.com/sammasak/nixos-config/pull/999) (12:05 CET); C3 follow-up
[#1010](https://github.com/sammasak/nixos-config/pull/1010) (12:11 CET, docs/shipping.md only); #295 tracker sweep rows
[#1007](https://github.com/sammasak/nixos-config/pull/1007) (12:37 CET); D11 read on #295; goals.md
[#996](https://github.com/sammasak/nixos-config/pull/996). All drvPath none, so no deploy owed.

Next, in order:

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 0 | [#825](https://github.com/sammasak/nixos-config/issues/825) ScheduledGateRed (11:20 CET run on `fb40fbbc`, reopened 30 Nov; two causes, Check tuning) | the fix PR merged and the next scheduled run passes; then close |
| 1 | [#1012](https://github.com/sammasak/nixos-config/pull/1012) parity command (PR 1; supersedes [#989](https://github.com/sammasak/nixos-config/pull/989), still open) | merged; #295 body section 5 gets the acer time (100 to 114 s per cold tree) and the exit codes |
| 2 | [#1008](https://github.com/sammasak/nixos-config/pull/1008) #295 enforcement (E rows; runs alone on the devenv.nix lint section) | comment-line ceiling per file as a ratchet, statix and deadnix hooks on touched files, CLAUDE.md comment policy shortened; baseline 3094 comment lines, 112 statix and 2 deadnix findings (main 9e422031) |
| 3 | [#1013](https://github.com/sammasak/nixos-config/pull/1013) #295 workers safety PR (from the 30 Nov whole-unit review of modules/workers/default.nix, 5/10) | the host user's private SSH key cannot be bound into an instance with no GitHub repos by the option shape, and the Anthropic, OpenAI and llm-gateway routes refuse unexpected paths with a test each; acer and msi deployed and checked |
| 3a | [#1014](https://github.com/sammasak/nixos-config/pull/1014) A1 (supersedes [#994](https://github.com/sammasak/nixos-config/pull/994), still open) and [#993](https://github.com/sammasak/nixos-config/pull/993) B6 | each merged at the #295 bar, its rows updated |
| 4 | #295 B6 follow-ups: textfile collector helper (after C2), navMetrics gate probe | the rows proposed on #295 on 30 Nov enter the tracker |
| 5 | #295 next lane rows: B2, C8 (started 30 Nov); A2, B12, C9; then A5; A13 | start order in docs/modernization.md |
| 6 | #295 claude-code rows D12, D19, D15, D20, D17, D13, D14, D16, D18 | one at a time after D9; the last triggers its whole-unit re-review |
| 7 | #295 movers A7, B3, B4, C2, D2, D4; then the solo rows A4, B11, B17, D3, D10, C10 | one at a time, each deployed and checked |
| 8 | #295 whole-unit deficiency reviews of the lowest-graded units | posted on #295: workers/default.nix 5/10 (15 rows proposed), hosts/asus-b460m 5/10, desktop scripts 4/10, shipping-check.nix 7/10; owed: their rows enter the tracker in one update |

Kept beside #295 because each #295 PR leans on them:

| # | Issue | Done when |
|---|-------|-----------|
| 9 | [#835](https://github.com/sammasak/nixos-config/issues/835) gate speed; draft [#918](https://github.com/sammasak/nixos-config/pull/918) (one nix-eval-jobs run, merged as #991: proposed to close) | the full gate stays well under 40 min and worker builds land in the cache; [#991](https://github.com/sammasak/nixos-config/pull/991) cut check evaluation from 1208 s to 699 s on msi |
| 10 | [#837](https://github.com/sammasak/nixos-config/issues/837) check tuning | a scheduled run on acer (Loki read bounded since #985, deployed 30 Nov) records `step=check-tuning result=pass` and the table below is refreshed; then close |
| 11 | [#624](https://github.com/sammasak/nixos-config/issues/624) actionable alerts | every firing alert has a delivered receipt with its cause; receipts proven on 27 Nov (#960) |
| 12 | [#14](https://github.com/sammasak/nixos-config/issues/14) AdGuard scoped DNS ports (oldest, 3 Oct) | a tailnet client gets an answer and a source outside LAN and tailnet is refused (the live ruleset was read on 30 Nov); then close |

## 2. paddock

End goal: Paddock on asus serves real work for the fleet's agents, and its SSD-backed MoE streaming is good enough
to contribute upstream (vision.md, "4. Local inference that earns its place"). Fork sammasak/paddock, upstream
truespar/paddock. Every fork PR is graded by the rubric [paddock#22](https://github.com/sammasak/paddock/issues/22);
branches are cut from upstream main. Nothing is filed upstream without telling the owner first.

Done 30 Nov: upstream v0.1.22 synced into `asus/biggest-moe` (PR 40); PR 35 (T2-1,
[paddock#26](https://github.com/sammasak/paddock/issues/26), 9/10) integrated as PR 41; PR 34 (shared-expert fix,
9/10, upstream-ready on branch `upstream/fix-shexp-rowmajor-v2`) integrated as PR 42; Inkling 2 Mini has no path
on the RTX 3070 (paddock#37); the over-window Pi stop is a Pi limitation, not Paddock's (#874, 30 Nov). In flight:
a four-agent run on asus.

Next, in order:

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 1 | [#874](https://github.com/sammasak/nixos-config/issues/874) phase C | the four-agent result is posted; Paddock serves real Pi work |
| 2 | [#807](https://github.com/sammasak/nixos-config/issues/807) local-model lane | 20 lane tasks on Paddock at a local share of 50 percent or more (gate below) |
| 3 | paddock PR [34](https://github.com/sammasak/paddock/pull/34), PR [35](https://github.com/sammasak/paddock/pull/35) | the owner is told the upstream submissions are ready (34: v2 at 2c5bf23; 35: a clean v2 replay owed, base test failures attributed) |
| 4 | [paddock#33](https://github.com/sammasak/paddock/issues/33) track 2: T2-2 [paddock#27](https://github.com/sammasak/paddock/issues/27) | the next track-2 PR at 9/10 under the rubric |
| 5 | [paddock#32](https://github.com/sammasak/paddock/issues/32) track 1: T1-1 [paddock#23](https://github.com/sammasak/paddock/issues/23) | flake packages on a branch from upstream main, built on acer with hashes matching asus's |
| 6 | [#838](https://github.com/sammasak/nixos-config/issues/838) biggest MoE (122B, then 397B) | after 1 and 2 |

Not now: T1-2 and T1-3 (paddock#24, #25), T2-3 to T2-6 (paddock#28 to #31), fork draft PRs
[1](https://github.com/sammasak/paddock/pull/1), [2](https://github.com/sammasak/paddock/pull/2),
[3](https://github.com/sammasak/paddock/pull/3) (the code T2-2 to T2-5 split out of).

### Quality gate for a local-model task

All machine-checked, under 5 minutes, never taking the model's word: (1) a check prepared by a hosted agent fails on
the base and passes on the head; (2) the check file is byte-identical to the prepared one; (3) only in-scope files, at
most 60 changed lines; (4) the repository's fast lints pass; (5) one cheap hosted review that may only say "unsafe"
or "does not fix the problem". Fail: one retry with the check's output; a second fail is rescued by a hosted agent. A
model keeps the lane while its local share holds 50 percent or more after 20 tasks. `scripts/local-lane.py` runs it.

## 3. agent runtime

End goal: the execution pool, its sessions and the Herdr surface can be trusted with long work: one queue, slots
without credentials, work that stops and continues on any host with its state in git (vision.md, "2. An agent
runtime that can be trusted with long work").

Done 30 Nov: three slots claim while the scheduled gate runs ([#990](https://github.com/sammasak/nixos-config/pull/990)),
one nix-eval-jobs run for the flake check (#991), a refused reset no longer fails the unit (#980, regressed: #825),
a stamp hit recorded as a skipped warm-up (#978); acer and msi run them since their 30 Nov deploys. In flight:
#997 (#646 finding 8).

Next, in order:

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 0 | #825 (topic 1 row 0), live on acer and msi: #980's runner reads a busy refusal as a completed reset and can claim into an unreset home | the #825 fix merged and deployed to acer and msi |
| 0a | [#1006](https://github.com/sammasak/nixos-config/issues/1006): unpushed work lost at a slot reset on 30 Nov | every path that resets a slot first pushes the tree to the session's wip ref or refuses, with a test on the lost-work case |
| 1 | [#997](https://github.com/sammasak/nixos-config/pull/997) | a pushed session with no PR is flagged on the session report; merged and deployed |
| 2 | #990 reading | the next scheduled gate on acer shows no `turn_timeout` |
| 3 | [#1004](https://github.com/sammasak/nixos-config/issues/1004): msi `dev-env-reset@pool2` failed after the stop at a drain | the second reset at a drain succeeds or is refused without failing the unit |
| 4 | [#1005](https://github.com/sammasak/nixos-config/issues/1005): acer pool1 quarantined by a foreign session's process | the alert names the session, and the slot comes back by its runbook |
| 4a | [#1011](https://github.com/sammasak/nixos-config/issues/1011): a session restarted from a PR branch cannot push to it | a session started from an open PR's head pushes to that PR's branch (fast-forward only, never force), with a test |
| 5 | [#903](https://github.com/sammasak/nixos-config/issues/903), [#827](https://github.com/sammasak/nixos-config/issues/827) | memory pressure stays in the slot that grows; the 120 s retry already works |
| 6 | [#646](https://github.com/sammasak/nixos-config/issues/646) finding 9 | the v0.1 acceptance script runs in a VM and prints PASS, FAIL or UNTESTED per criterion |
| 7 | [#653](https://github.com/sammasak/nixos-config/issues/653) slices 1 to 3 | the push filter is on for msi after one passed and one refused push on acer (slice 4 is the owner's) |
| 8 | [#625](https://github.com/sammasak/nixos-config/issues/625) Shunt | kept or removed on acer pool1 from a full 24 h per-arm window after the 30 Nov acer deploy |
| 9 | [#806](https://github.com/sammasak/nixos-config/issues/806) ledger | merged changes and cost per merged change read per agent and model |
| 10 | [#971](https://github.com/sammasak/nixos-config/issues/971) Codex native resume (draft #972) | the harness exposes a whole-tree shutdown result, or the issue waits on upstream Codex |

## 4. nix "k8s"

not started, no scope yet

vision.md says "Services run as plain systemd units and nspawn containers. No container orchestrator." The first
step when the topic opens: a one-page note on what nix "k8s" means within that line (declarative
placement of units across hosts), with [#973](https://github.com/sammasak/nixos-config/issues/973) (NixOS Facter
hardware facts) as its input.

## Check tuning

Owner, 25 Nov: "keep count of how we can fine tune testing so that we can have some small and fast checks applied and
only run long gates even less often". Per-step seconds are in Loki's `{job="platform",kind="gate-step"}`;
`scripts/check-tuning.py` reads them and the scheduled gate writes its table (#959). "Caught" means a fix commit or PR
names the check. The full gate runs only as the scheduled gate (acer, three a day when main moved) or
`just full-gate`; `scripts/pool_merge_check.py` picks a session's narrow checks from its changed paths.

Runs: 27 Nov pass on `4fc17399` in 7401 s; 29 Nov red on `16b40fcb` in 3393 s (`fleet-contract-test`, fixed by #974);
29 Nov pass on `ccd37f0a` in 1540 s. 30 Nov: #991 cut the checks' evaluation from 1208 s to 699 s (one run on msi);
30 Nov 11:20 CET red on `fb40fbbc` in 2051 s, two steps (diagnosis on #825): nixos-flake-check's
`dev-env-reset-vm`, a real regression from #980 (a refusal that leaves the unit inactive reads `ExecMainStatus` 0,
not 75); readability-test, from #988 (host counts in docs/modernization.md) and #1000 (the `homelab.ntfy.port`
removal stub has no description). Fix brief ready (#825 comment 7276925046), no PR yet.

| Check or step | Typical minutes | Real defects caught (commit or PR) | Depends on |
|---|---|---|---|
| Whole scheduled gate | 25.7 on 29 Nov; 123 on 27 Nov; 26.0 mean over 7 runs to 26 Nov | #759, #795, #814, #828, #855, #885, #931, #936, #938, #939, #942, #974 | everything |
| lint-comments, lint-shell, deploy-rs-pins | seconds | lint-comments 9d7cec2a (#800); shellcheck d947c2a2 (#795) | `.nix`, `.sh`, `.py`; locks |
| fmt-check | 10 s | 747a1f71 (#684) | every `.nix` |
| secrets-verify | 0 s | none traced | `secrets/` |
| nixos-push-eval (`nix flake show`) | 2.3 mean | 24cb9892 (#797) | every flake output |
| gate probe | 4.2 mean | none traced | every host |
| nixos-flake-check | 14.7 mean, 64.6 worst (to 26 Nov) | #795, #787, #931, #828, #856 | every check and x86 host |
| workers-eval-test | 2.1 mean | #781, #736, #914 | gate probe, `modules/workers/` |
| seventh-host-test | 3.2 mean | #885 | hosts.nix, fleet.nix, every host |
| test-fleet-contract | under 1 with a realized probe | #947, #974 | probe, fleet.nix, journal fixtures |
| scorecard-test | 1.5 to 6.8 | #942 | `pkgs/scorecard/`, module sources |
| `nix build .#exec-pool` | 6 to 14 | #935 | `pkgs/exec-pool/` |
| shunt-metrics-test | 0.5 | df0f5007 (#759) | probe, `scripts/shunt-metrics.py` |
| shipping-metrics-test | 1 s | none traced | `scripts/shipping-metrics.py` |
| ollama-gpu-test | 0.03 | #855 | `hosts/asus-b460m/`, ollama module |
| deploy-recipes-test | 0.03 | #863 | Justfile, flake.lock |
| Other tests in `tests` (devenv.nix) | 3.8 summed | #936, #938, #939 | most read the gate probe |
| grafana-dashboards | 2.6 mean | #814 | black-pi's dashboards and rules |
| execution-pool-vm | 6.1 to 11.7 | #795 | `modules/workers/`, `pkgs/exec-pool/` |
| pool-merge-check host evaluation | 57 s mean | #794, #799 | the host's modules |
| drv-parity (#1012, per #295 PR) | 100 to 114 s per cold tree on acer, 4.25 GB peak | not yet counted | every host |
| A deploy of acer | about 50 with four slots busy | none traced | acer's closure, slot load |

Cuts, slowest first: (1) host evaluation repeated by the probe, flake check, seventh-host and workers-eval: one shared
evaluation (#924's tree-keyed record); (2) the flake check under slot load: the gate alone on acer; (3) an acer deploy
beside busy slots: night batches.

| Escape | Smallest check that would catch it |
|---|---|
| #777: every pane turn on acer failed with a herdr parse error | one session turn through a pane on a slot before the merge |
| #912: `pkgs/scheduled-gate` failed ruff at build (fixed by #931, ruff in the fast set #957) | a PR touching `pkgs/<name>` builds that package |
| #926: `tests/queue.rs` stopped acer's deploy (fixed by #935) | `nix build .#exec-pool` runs every test target |
| #980: `dev-env-reset-vm` marked UNTESTED, first booted by the 11:20 CET gate on 30 Nov, red | a PR changing `dev-env-reset@` boots `dev-env-reset-vm` on a KVM host before the merge |
| #988, #1000: readability-test red on the 11:20 CET gate on 30 Nov | a PR touching `docs/` or a `sam.*`/`homelab.*` option runs `scripts/test-readability.py` (about 3 min) |

Rule: a reply states the minutes of each check it ran and what any failure caught. An escape gets a row and a narrow
check, not a longer gate.

## Hosts and deploys

Placement: acer, then msi, asus last (ollama, Paddock, GPU). At night only acer and lenovo take work. A deploy of
asus restarts `paddock.service` and resets the GPU power limit: none while the agent `paddock` measures.

| Host | Slots | Deployed | Owed |
|------|-------|----------|------|
| acer-swift | `pool1` to `pool4`; Shunt on `pool1`; `pool4` light; claude, pi, codex | 30 Nov 10:00 CET, main `226f4a93` | the #825 fix (#980 regression); `pool1` quarantined by a foreign session, so three usable |
| msi-ms7758 | `pool1` to `pool4`; claude; off 21:00 to 08:30 | 30 Nov 10:03 CET, main `226f4a93` | the #825 fix (#980 regression) |
| asus-b460m | none; ollama (130 W cap), `paddock.service`, agent `paddock` | 30 Nov 09:01 CET, with #987 | the lights read off after its next 21:00 power-off |
| lenovo | coordinator | 30 Nov 08:11 CET | nothing |
| black-pi | monitoring | 30 Nov 08:11 CET | nothing |

#295 PRs with drvPath none owe no deploy. Pool4's price: keep it while acer's 24 h throttle increase stays within half
again of the three-slot day and memory kills stay below 26 Nov's bursts; otherwise `slots = 3`, `light.slots = 0`.
No slot holds a GitHub key: slots push through acer's GitHub sidecar.

## Only the owner can do

- Upstream submission of paddock PR 34 (and later PR 35) to truespar/paddock: the owner is told first.
- #653 slice 4 (placed in topic 3): per-task tokens need a
  GitHub App and its key.
- #645, #601, #474: physical (placed under Off the radar).
- Pi in msi slots: msi as a recipient of `claude/*.yaml` and in the `gateway-api` listener's `from` is a secrets change.
- Claude usage: more headroom is money.

## Off the radar (owner, 30 Nov)

Nothing here is started; a session already running on one finishes and ships.

- Horizon: [#557](https://github.com/sammasak/nixos-config/issues/557) app platform (next step: register one real app;
  apps in the registry: 0). The pool as a coding platform for any repository and guest users (vision.md, Horizon).
- NixOS integration testing: [#964](https://github.com/sammasak/nixos-config/issues/964) tracker,
  [#966](https://github.com/sammasak/nixos-config/issues/966) (source in #970; waits for a first recorded selection),
  [#965](https://github.com/sammasak/nixos-config/issues/965) and [#967](https://github.com/sammasak/nixos-config/issues/967)
  (behind foreign draft #969; hosts lack uid-range), [#968](https://github.com/sammasak/nixos-config/issues/968) (CUDA
  test on asus, gated on #965).
- Shunt pilots: [#834](https://github.com/sammasak/nixos-config/issues/834), skills
  [#167](https://github.com/sammasak/skills/issues/167), [#168](https://github.com/sammasak/skills/issues/168): only
  after #625 decides Shunt.
- Physical: [#645](https://github.com/sammasak/nixos-config/issues/645) (gaming boot entries, accepted
  untested), [#601](https://github.com/sammasak/nixos-config/issues/601) (black-pi kernel fix, draft #616, needs a
  reboot), [#474](https://github.com/sammasak/nixos-config/issues/474) (naked-pi is offline).
- skills: [#180](https://github.com/sammasak/skills/issues/180), [#181](https://github.com/sammasak/skills/issues/181)
  (consumer pin and native walkthrough unaccepted, 29 Nov); [#104](https://github.com/sammasak/skills/issues/104),
  [#128](https://github.com/sammasak/skills/issues/128) (close once a slot's review uses the shipped prompts);
  [#176](https://github.com/sammasak/skills/issues/176) (wording only).
- herman: parked, #1, #3, #7, #9, #10, #11, #14, #15, #21, #22, #25, #27, #29, #30, #85, #88. factum, nix-audit: no
  queued work. pi-harness #26, devenv-platform #129, #155, #156 to #166, #171, llm-gateway #69: as before (not re-read
  on 30 Nov).

Draft PRs left untouched: [#969](https://github.com/sammasak/nixos-config/pull/969) (#965, #967),
[#972](https://github.com/sammasak/nixos-config/pull/972) (#971),
[#616](https://github.com/sammasak/nixos-config/pull/616) (#601); paddock draft PR
[38](https://github.com/sammasak/paddock/pull/38).

## Closed in this realignment

#898 (slot caches shipped; the remaining cold cost is counted by #978's record), #600 (superseded by vision.md part 3;
live in #624 and #806), #491 (carried by #874 and #807), paddock#37 (synced to v0.1.22; no Inkling 2 Mini path on the
RTX 3070).

## Gaps

Vision statements or findings with no ticket under topics 1 to 4, each with a proposed title:

1. Topic 4 has no scope ticket (#973 is only its input), and "No container orchestrator" (vision.md part 1) may conflict with "k8s": "nix k8s:
   one-page scope of placement without an orchestrator".
2. "The pool module and the Paddock work are things others can use" (What done looks like): "exec-pool: a module someone else can switch
   on, with options, defaults, assertions and an example" (partly #295 lane B, modules/workers).
3. "the gateway routes between local and hosted models" (part 4): no ticket seen under topic 2 (llm-gateway not
   re-read): "llm-gateway: route the local lane to Paddock on asus, fall back to hosted".

Findings filed on 30 Nov as #1004, #1005, #1006 and #1011 (topic 3).

Conflicts: #838 and #968 read as benchmark or proof runs against "No dedicated benchmarks" (#838 is the owner's own
request); #645 serves no part of vision.md; #973's "workload placement" must stay facts, not an orchestrator.
