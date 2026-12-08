# Goals: one priority queue

> "my prios: 1. nixos-config 2. paddock 3. agent runtime 4. nix "k8s" (yet to be started), the rest is not on my radar right now"
>
> "we need this clean up done asap, and strictly passing!! update prios"
>
> "remember we <3 (love) nix and clean nix modules which gives clean declarations and user experience"
>
> "we only want platform / homelab / nixos-config focus"
>
> The owner, 30 Nov 2026.

Four topics in the owner's order, then hosts and deploys, check tuning, what only the owner can do, what is off the
radar and the gaps against [vision.md](vision.md). Realigned on 2 Dec 2026 at 10:50 UTC (11:50 CET), main `af851059`,
against every open issue and pull request in sammasak/nixos-config, sammasak/devenv-platform, sammasak/skills and the
fork sammasak/paddock, everything merged or closed there since 1 Dec 20:00 UTC, and the shipper, deploy and Paddock
logs on lenovo up to 11:36 CET; updated at 11:06 UTC for the merges of #1164 and #1136. Each open nixos-config issue
and pull request has one linked entry below (an epic also its progress line).

Progress, one line per epic (closed / open · effort left · blockers), counted with gh at 10:50 UTC over nixos-config,
skills and devenv-platform: issues whose body carries "Part of #N"; #1137 counts slices, #1063 its PR; effort estimated.

- [#295](https://github.com/sammasak/nixos-config/issues/295) cleanup: 3 / 18 · 6 L, 7 M, 5 S · owed deploys; the 11:20 CET gate result; the epic closed by #1136, to reopen
- [#1060](https://github.com/sammasak/nixos-config/issues/1060) comment ban: 2 / 19 · 1 L, 12 M, 6 S · #1075 needs a ruleset (Needs the owner)
- [#1061](https://github.com/sammasak/nixos-config/issues/1061) deglue: 2 / 7 · 1 L, 4 M, 2 S · #1112 row 27 (Needs the owner)
- [#646](https://github.com/sammasak/nixos-config/issues/646) agent runtime: 2 / 15 · 4 L, 7 M, 4 S · #1039 and #653 slice 4 (Needs the owner)
- [#1137](https://github.com/sammasak/nixos-config/issues/1137) shipper: 9 / 4 slices (0 to 7 and 11 merged; 8 briefed; 9, 10, 12 open) · 4 M · the submitter grants gate on #1137
- [#1063](https://github.com/sammasak/nixos-config/issues/1063) acer slice and lenovo nights: 0 / 1 (PR 1165) · 1 M · none
- Paddock track 2: 4 / 5 (paddock#30, #31, #52, #53, #55) · 1 M, 4 S · paddock#55 (Needs the owner)
- Paddock track 1: 0 / 3 (paddock#23, #24, #25) · 3 S · paddock#23's upstream question (Needs the owner)

## Rules of the road

- Objective (owner, 8 Dec, [#1195](https://github.com/sammasak/nixos-config/issues/1195#issuecomment-7518169535)):
  verified, useful outcomes per unit of model capacity. Not worker utilisation, not merged PRs; a merged PR is
  supporting evidence. Idle capacity is acceptable when meaningful work is blocked.
- Main red: the red gate is fixed first and unrelated merges pause until main is green. A PR touching exec-pool needs
  `nix build .#checks.x86_64-linux.execution-pool-vm` with rc=0 recorded on its head before merge.
- Platform freeze (owner, 8 Dec): finish the acceptance criteria of #1195, #1208, #1213 and #1230; per capability
  (shipper, model-free checks, quota handling, native execution lanes) decide activate, correct, defer or retire. No new
  dashboards, orchestration abstractions or speculative features unless a demonstrated operational blocker needs them.
  Once stable, workers go to real homelab improvements, upstream contributions and approved projects.
- Local model lane (owner, 8 Dec): by Friday 11 Dec, one end-to-end fixture and one useful implementation task through
  the local Pi lane, checking model routing, no hosted fallback, correctness, throughput and hosted token use; on a
  failure the lane's development is parked and the reason documented. Paddock and SSD-backed MoE upstream work is separate.
- Models and tokens (owner, 8 Dec): Sonnet or Codex by default for implementation and reviews; frontier models only for
  hard reasoning; a fresh session at each task boundary; deterministic tooling for status, checks, waiting and routine
  operations; one reviewer per head, not multi-reviewer rounds, unless the work is `risk:high`; coordinator overhead
  is cut as hard as worker overhead; tokens per verified delivery are measured.
- Closing: an operational issue is never closed without live evidence; one a merge keyword closed is reopened.
- Reports lead with verified outcomes, remaining blockers and deployed revisions.
- One queue, no calendar. Sections follow the owner's order. Inside a section: breaks first (an alert firing with no
  cause, a host off main, DNS), then the order of the list. An urgent break (DNS, state deleted for no reason) jumps
  everything.
- Focus (owner, 30 Nov): pool slots work on the nixos-config cleanup (#295, the comment ban and deglue) and on the
  shipper (#1137); the Paddock worker on asus continues.
- Top repos only (owner, 30 Nov): nixos-config, devenv-platform and skills, plus the Paddock fork and agent-runtime
  under their own topics. Nothing for herman, factum, nix-audit, pi-harness, llm-gateway, alert-bridge, rf-proto or
  any other repository unless the owner names it.
- Nix first (owner, 30 Nov): a module is judged by the declaration a host writes. Upstream nixpkgs modules, typed
  options and systemd primitives before scripts; a script translated into another language is a rejected PR.
- Boundary ([docs/boundary.md](docs/boundary.md)): nixos-config holds configuration and does not develop apps or
  tools. No new tool or app under `pkgs/`.
- Data and migrations (owner, 30 Nov): we are the only users. State is not deleted for no reason; no guards,
  migration machinery, import shims or option aliases; a closing PR that touches an existing one removes it.
- Minimal diffs (owner, 1 Dec): a PR changes what its issue needs and nothing else.
- Chat (owner, 1 Dec): replies are three lines with links to the issues and PRs; progress is one line per epic,
  "closed / open · effort left · blockers" (the list above).
- Merge faster (owner, 1 Dec, 21:25 CET):
  - an independent 9/10 on the exact head is merged in the same pass; no messages to a session after its 9 unless
    the PR is CONFLICTING;
  - after a moved head the review is a delta review from the last graded head;
  - an ADR number clash between open PRs is not a finding (numbers are settled at merge); a clash with a file on
    main is;
  - a stale PR body is never blocking (coordinator, 2 Dec 11:25 CET);
  - three rounds under 9 label a PR `agent:pool-parked` for the coordinator.
- Sequencing (owner, 1 Dec; skills PR 210): the one-at-a-time rule for parity evaluations and narrow checks is
  removed. Builds (cargo, flake checks, VM tests, e2e) stay one at a time per host under the heavy lock. Until #1161
  lands, a push evaluation that fails on acer continues on msi (coordinator, 2 Dec 11:25 CET).
- The #295 bar (stricter, for #295 PRs):
  - every host's toplevel drvPath, all six, in the PR body for base and head (`just drv-parity origin/main HEAD`); a
    PR that moves a host names it and why and is deployed and checked;
  - every reviewer finding fixed or answered in the PR;
  - an independent 9/10 on the exact head, each of correctness, readability, simplicity, reusability and
    maintainability at 8 or more; the reviewer is started by the coordinator or monitor side, never by the writing
    session; it grades the diff, and a unit's grade comes only from its independent regrade on main;
  - comment lines per touched file do not rise; touched files have zero statix and deadnix findings.
- Outside #295, only "unsafe" or "does not fix the problem" blocks a merge; other findings become follow-ups.
- Evidence before review: the lenovo-evidence runner posts an "Evidence (lenovo runner)" comment per head (narrow
  checks with rc, parity movers), and a reviewer is started only on that line.
- Briefs: a diff over about 400 changed lines is split by directory; a PR says "Closes #N" for its issue. Issue
  labels: `agent:pool-ready` (one session may take it), `agent:pool-running`, `agent:pool-parked` (three rounds under
  9), `agent:pool-hold` (never merged by the pool).
- "40 min build time is crazy": a long gate is a defect (Check tuning). Every worker build lands in the cache.
- Work is dispatched as pool sessions (`exec-pool start`, then `exec-pool send`); exceptions: the agent `paddock` on
  asus (GPU), and the Herdr agents `lenovo-light` and `lenovo-evidence` on lenovo.
- Every monitor pass covers all agent surfaces: pool slots, lenovo Herdr agents, and the Herdr agents on other hosts
  (asus `paddock`). An idle or done host-bound agent on an up host with a queued row that needs that host and is not
  blocked gets that row in the same pass; an idle agent or empty slot with nothing unblocked is not a defect. Host-bound
  rows go first when msi and asus come up at 08:30 CET. Host-bound agents push their branches before 21:00 CET.

### Night mode

- Night is for shipping: "focus on shipping and not so much on small regressions during night". A red gate step is
  one queued item, not an urgent break.
- msi and asus are off 21:00 to 08:30 CET and are never woken. lenovo works at night (owner, 1 Dec): today as the two
  Herdr agents above; the declared form is PR 1165 (topic 3, row 3).
- acer: three sessions by day; at night two, a third only while about 10 GiB stays available (#1063). acer deploys
  follow the daily gated deploy (Hosts and deploys).

## 1. nixos-config

End goal: "One modular NixOS configuration. A machine gets a role by turning on a module." (vision.md, part 1), and
under [#295](https://github.com/sammasak/nixos-config/issues/295) every module earns an independent 9/10. The record
is [docs/modernization.md](docs/modernization.md): inventory, lanes, start order, "Unit to done".

Unit count (tracker batch 3 in docs/modernization.md, unchanged on main `af851059`; no batch 4 yet): **confirmed 4,
in closing 20, reviewed 31 of 181**.

Three drives under #295:

- **Closings**: one unit's deficiency rows closed per PR, then an independent regrade. One issue per directory.
  Since 1 Dec 20:00 UTC: workers WC-D2 to WC-D7 (#1138, #1147, #1156, #1158, #1167), monitoring MS-1 to MS-3 (#1134), fleet FL-D3 (#1136).
- **Comment ban** ([#1060](https://github.com/sammasak/nixos-config/issues/1060)): on in nixos-config since #1100 and
  #1103; what is left is deletion, directory by directory. Part 5, modules/core, merged in #1135. Lines left: not
  re-read today (3970 at `f81c3066` on 1 Dec).
- **Deglue** ([#1061](https://github.com/sammasak/nixos-config/issues/1061)): Bash and Python glue, imperative
  configuration and workarounds replaced by upstream modules, typed options and systemd primitives. Rows merged: 1,
  2, 5, 8, 9, 12, 14, 17, 18 (#1144), 22, 24, 30, 31, 32 and part of 20; 19 and 26 kept. The glue ratchet is on
  (#1150, closing #1116); #1160 tests the relay's rotated token.

Next, in order:

| # | Issue or PR | Next action (size) |
|---|-------------|-----------|
| 1 | [#825](https://github.com/sammasak/nixos-config/issues/825) ScheduledGateRed and [#826](https://github.com/sammasak/nixos-config/issues/826) RetroDueStepFailsRepeat: the 19:20 and 03:20 CET gates failed at seventh-host-test (#1154, a KeyError on lenovo's flake name), fixed by #1159 at 08:12 UTC. The 11:20 CET gate was still running at 12:06 CET; result unknown. #1136's merge at 11:04 UTC closed the epic #295 through its closing wording | read the gate record; if green close both; reopen #295 (S) |
| 2 | Owed deploys (Hosts and deploys): acer and msi for #1163, #1158, #1166, #1164, #1136; asus for #1158, #1136; lenovo for #1136 | acer and msi in the next batch, asus with Paddock idle, lenovo with dry-activate first and AdGuard checked (S) |
| 3 | Stalled #295 PRs: [#1109](https://github.com/sammasak/nixos-config/pull/1109) alloy AO-3, AO-4, JC-1 (head `66df44f9`, MERGEABLE, no evidence or grade on it yet; last 6/10 on `71ffa6b2`: ADR numbers clash with main, stale evidence); [#1133](https://github.com/sammasak/nixos-config/pull/1133) no-suspend NS-1, NS-2, WD-3, WD-4 (head `93048e72`, `agent:pool-parked`, CONFLICTING; last 7/10 on it: ADR 0069 clashes with main, body not current). #1109 says "Closes #295's ... rows", which would close #295 again: reword to "Refs #295" | #1109: evidence, then a delta review; #1133: merge main, renumber the ADR, delta review (S each) |
| 4 | [#1139](https://github.com/sammasak/nixos-config/pull/1139) for [#1083](https://github.com/sammasak/nixos-config/issues/1083) prepareDirs lock (head `e12d507a`, parked; last 8/10 on it: no blocker, two criteria at 8; now CONFLICTING) | merge main, delta review; a stale body no longer blocks (S) |
| 5 | Comment ban, nixos-config: [#1110](https://github.com/sammasak/nixos-config/issues/1110) by directory (scripts, pkgs, modules/homelab, monitoring, then the rest) | the next directory brief, baseline lowered in each PR (M each) |
| 6 | Comment ban, excuse issues and the other repos: [#1082](https://github.com/sammasak/nixos-config/issues/1082) (`agent:pool-running`), [#1074](https://github.com/sammasak/nixos-config/issues/1074), [#1075](https://github.com/sammasak/nixos-config/issues/1075) (`agent:pool-hold`: a ruleset, Needs the owner); skills [#186](https://github.com/sammasak/skills/issues/186) to [#198](https://github.com/sammasak/skills/issues/198) and [#202](https://github.com/sammasak/skills/issues/202); devenv-platform [#174](https://github.com/sammasak/devenv-platform/issues/174) | one brief per issue; #174 its own sweep, then the ban there (M) |
| 7 | Deglue, smallest risk first: [#1153](https://github.com/sammasak/nixos-config/issues/1153) a grown rename escapes the glue ratchet; [#1111](https://github.com/sammasak/nixos-config/issues/1111) spent tooling (rows 4, 10, 11, 29, 35); [#1114](https://github.com/sammasak/nixos-config/issues/1114) modules/core (rows 13, 34; row 34 needs a read on msi and asus); [#1112](https://github.com/sammasak/nixos-config/issues/1112) modules/homelab and pkgs (rows 3, 6, 23, 27, 37); [#1113](https://github.com/sammasak/nixos-config/issues/1113) modules/workers (rows 7, 15, 16, 21, 25, 28, 36); skills [#209](https://github.com/sammasak/skills/issues/209) `/deglue` skill | #1153 first (S), then one PR per issue at the #295 bar with upstream source lines and parity (M each) |
| 8 | Closings by directory: [#1117](https://github.com/sammasak/nixos-config/issues/1117) modules/core, [#1118](https://github.com/sammasak/nixos-config/issues/1118) modules/homelab, [#1119](https://github.com/sammasak/nixos-config/issues/1119) monitoring, [#1120](https://github.com/sammasak/nixos-config/issues/1120) modules/workers (WC rows running), [#1121](https://github.com/sammasak/nixos-config/issues/1121) programs and home, [#1122](https://github.com/sammasak/nixos-config/issues/1122) desktop and themes, [#1123](https://github.com/sammasak/nixos-config/issues/1123) roles and rf-lab, [#1124](https://github.com/sammasak/nixos-config/issues/1124) hardware and embedded, [#1125](https://github.com/sammasak/nixos-config/issues/1125) hosts/asus-b460m (deploy in its window, Paddock idle), [#1126](https://github.com/sammasak/nixos-config/issues/1126) flake-modules, [#1127](https://github.com/sammasak/nixos-config/issues/1127) docs | every row merged at the #295 bar, then the directory's units regraded (L for modules/homelab and workers, M otherwise) |
| 9 | [#1128](https://github.com/sammasak/nixos-config/issues/1128) regrades: the 20 units in closing and the unreviewed ones, by reviewers that did not review the closing PRs | posted on #295; tracker batch 4 with the new count (M) |

Kept beside #295 because each PR leans on them:

| # | Issue | Next action (size) |
|---|-------|-----------|
| 10 | [#835](https://github.com/sammasak/nixos-config/issues/835) gate speed. Draft [#918](https://github.com/sammasak/nixos-config/pull/918) is not ours and untouched | the full gate well under 40 min; worker builds land in the cache (L) |
| 11 | [#837](https://github.com/sammasak/nixos-config/issues/837) check tuning | a scheduled run records `step=check-tuning result=pass`, the table below refreshed; then close (S) |
| 12 | [#624](https://github.com/sammasak/nixos-config/issues/624) actionable alerts | every firing alert has a delivered receipt with its cause (M) |
| 13 | [#14](https://github.com/sammasak/nixos-config/issues/14) AdGuard scoped DNS ports | a tailnet client gets an answer and a source outside LAN and tailnet is refused; then close (S) |

## 2. paddock

End goal: Paddock on asus serves real work for the fleet's agents, and its SSD-backed MoE streaming is good enough
to contribute upstream (vision.md, part 4). Fork sammasak/paddock, upstream truespar/paddock, rubric
[paddock#22](https://github.com/sammasak/paddock/issues/22). Paddock work never waits on upstream: changes go as
stacked fork PRs, and nothing is filed on truespar/paddock without the owner's go
([paddock#55](https://github.com/sammasak/paddock/issues/55)).

State. `paddock.service` runs the T2 stack merged by fork PR 54 into `asus/biggest-moe` (`6797ce74`, 1 Dec), pinned by
nixos-config #1102. Fork PRs 56 (T2-5 v7), 60 (T2-6 host-RAM tier) and 61 (the
[paddock#53](https://github.com/sammasak/paddock/issues/53) fix) were merged into their stack bases at 20:23 UTC on
1 Dec at 9/10 with GPU gates passed on their heads; `asus/biggest-moe` still points at `6797ce74`, so they are not in
the branch or the pin. Root cause of #53: the serial lane captures the whole prefill as a CUDA graph and the K-split
scratch plane cannot grow inside a capture; PR 61 runs the first pass eagerly when capture fails. Speed on the disk
lane: 1.2 tok/s, with the tier 7.5 cold and 11.7 warm, against 22.2 host-mapped (1 Dec readings).

Next, in order:

| # | Issue or PR | Next action (size) |
|---|-------------|-----------|
| 1 | Integrate the stack tip (PR 61, `729871c`) into `asus/biggest-moe`, then a pin PR in nixos-config; closes [paddock#30](https://github.com/sammasak/paddock/issues/30), [paddock#31](https://github.com/sammasak/paddock/issues/31) and #53 | open the fork integration PR, 9/10, pin PR, deploy asus with Paddock idle, check from acer (M) |
| 2 | [paddock#52](https://github.com/sammasak/paddock/issues/52) LIST-class disk prefill is not bit-identical to host-mapped | fixed or bounded by a measured tolerance, with a GPU gate on the head (M) |
| 3 | Track 1: PR [44](https://github.com/sammasak/paddock/pull/44) (T1-1, [paddock#23](https://github.com/sammasak/paddock/issues/23); the pack's `--rebuild` determinism check failed on msi), PR [57](https://github.com/sammasak/paddock/pull/57) (T1-2, [paddock#24](https://github.com/sammasak/paddock/issues/24); the msi rerun at `fe44356`: result unknown), PR [59](https://github.com/sammasak/paddock/pull/59) (T1-3, [paddock#25](https://github.com/sammasak/paddock/issues/25)) | read 57's rerun; the pack bit-reproducible or the cause on #23; 57 and 59 at 9/10 (S each) |
| 4 | Upstream-ready chain for #55: PRs [35](https://github.com/sammasak/paddock/pull/35), [43](https://github.com/sammasak/paddock/pull/43), [48](https://github.com/sammasak/paddock/pull/48), [49](https://github.com/sammasak/paddock/pull/49), [50](https://github.com/sammasak/paddock/pull/50), with [34](https://github.com/sammasak/paddock/pull/34) and [46](https://github.com/sammasak/paddock/pull/46); PR [51](https://github.com/sammasak/paddock/pull/51) is superseded by 56 | each kept at 9/10 on a single commit; close 51 with a pointer to 56 (S) |
| 5 | [#874](https://github.com/sammasak/nixos-config/issues/874) phase C | Paddock serves real Pi work; the four-agent result posted (M) |
| 6 | [#807](https://github.com/sammasak/nixos-config/issues/807) local-model lane | 20 lane tasks on Paddock at a local share of 50 percent or more (M) |
| 7 | [#838](https://github.com/sammasak/nixos-config/issues/838) biggest MoE (122B, then 397B) | after 5 and 6 (L) |

Trackers: [paddock#33](https://github.com/sammasak/paddock/issues/33) (track 2) and
[paddock#32](https://github.com/sammasak/paddock/issues/32) (track 1). Not now: fork drafts
[1](https://github.com/sammasak/paddock/pull/1), [2](https://github.com/sammasak/paddock/pull/2),
[3](https://github.com/sammasak/paddock/pull/3) and [38](https://github.com/sammasak/paddock/pull/38). Comment ban:
estimate only on the fork.

### Quality gate for a local-model task

All machine-checked, under 5 minutes, never taking the model's word: (1) a check prepared by a hosted agent fails on
the base and passes on the head; (2) the check file is byte-identical to the prepared one; (3) only in-scope files, at
most 60 changed lines; (4) the repository's fast lints pass; (5) one cheap hosted review that may only say "unsafe"
or "does not fix the problem". Fail: one retry with the check's output; a second fail is rescued by a hosted agent. A
model keeps the lane while its local share holds 50 percent or more after 20 tasks. `scripts/local-lane.py` runs it.

## 3. agent runtime

End goal: the execution pool, its sessions and the Herdr surface can be trusted with long work: one queue, slots
without credentials, work that stops and continues on any host with its state in git (vision.md, part 2). Epic
[#646](https://github.com/sammasak/nixos-config/issues/646).

| # | Issue or PR | Next action (size) |
|---|-------------|-----------|
| 1 | [#1161](https://github.com/sammasak/nixos-config/issues/1161) push evaluation on acer: median 141 s to 341 s after 21:00 UTC on 1 Dec, 14 failures in a day (readings on [#900](https://github.com/sammasak/nixos-config/issues/900) and [#901](https://github.com/sammasak/nixos-config/issues/901)); `agent:pool-running`. [#1145](https://github.com/sammasak/nixos-config/pull/1145) counted evaluation lane is parked (last 7/10 on `a2253ba0`: the slice cap is not backed by any host's RAM budget) | the session's PR passes the push evaluation on acer with three sessions, median and failures before and after in its body (M) |
| 2 | [#1137](https://github.com/sammasak/nixos-config/issues/1137) shipper. Merged: slice 0 #1143, 1 #1149, 2 #1157, 3 #1151, 4 #1152, 5 #1155, 6 #1163, 7 #1166 (daemon, no unit starts it yet), plus #1162. Slice 11 #1164 merged at 10:55 UTC (9/10 on `aec6a6bd`). Owner's go for the merge stage: its comment of 1 Dec 20:18 UTC | slice 8, the Nix unit with each stage `off | dry-run | on` (brief sent 11:36 CET, M); then 9, 10, the merge train 12 (M each); a dry-run day agreeing with the monitor on 15 parks |
| 3 | [#1063](https://github.com/sammasak/nixos-config/issues/1063) acer's 9 GiB slice, with [#903](https://github.com/sammasak/nixos-config/issues/903) and [#827](https://github.com/sammasak/nixos-config/issues/827) (kills are one `nix` process at 4.5 to 6.9 GiB). [#1165](https://github.com/sammasak/nixos-config/pull/1165) lenovo lends two slots at night (head `c8f17439`, secret re-keyed in its commit; 6/10 round 1: hand-written unit list, a mkForce on swap, coordinator sessions die before pool slots) | fix the round-1 findings, delta review, merge, deploy lenovo with dry-activate first (M) |
| 4 | [#1011](https://github.com/sammasak/nixos-config/issues/1011) a session restarted from a PR branch pushes to it | fast-forward push to the PR's branch, never force, with a test (S) |
| 5 | [#1129](https://github.com/sammasak/nixos-config/issues/1129) queue control: hold, reprioritise, aging against priority, requeue from the last head | the smallest of the four first (M) |
| 6 | [#1005](https://github.com/sammasak/nixos-config/issues/1005) a slot quarantined by a foreign session (acer pool4; not re-read today); [#1004](https://github.com/sammasak/nixos-config/issues/1004) a second reset at a drain fails (msi pool2's reset failed mid-reset again at the 10:21 CET deploy) | the alert names the session; a second reset succeeds or refuses cleanly (M) |
| 7 | [#1130](https://github.com/sammasak/nixos-config/issues/1130) v0.1 acceptance script | runs in a VM and prints PASS, FAIL or UNTESTED per criterion (M) |
| 8 | [#653](https://github.com/sammasak/nixos-config/issues/653) slices 1 to 3 | the push filter on for msi after one passed and one refused push on acer (M) |
| 9 | [#625](https://github.com/sammasak/nixos-config/issues/625) Shunt | kept or removed on acer pool1 from a full 24 h per-arm window (S) |
| 10 | [#806](https://github.com/sammasak/nixos-config/issues/806) ledger | verified deliveries and tokens per verified delivery per agent and model; shipper slice 10 feeds it (M) |
| 11 | [#971](https://github.com/sammasak/nixos-config/issues/971) Codex native resume (draft [#972](https://github.com/sammasak/nixos-config/pull/972), not ours, untouched) | the harness exposes a whole-tree shutdown result, or the issue waits on upstream Codex (L) |
| 12 | [#1039](https://github.com/sammasak/nixos-config/issues/1039) the app move to sammasak/agent-runtime (heavy lock first) | slots reach that repository (Needs the owner); then boundary plan A (L) |

## 4. nix "k8s"

Not started. Missing input: the owner's scope, one line on what nix "k8s" means beside vision.md's "Services run as
plain systemd units and nspawn containers. No container orchestrator." Inputs that stay unread until then:
[#973](https://github.com/sammasak/nixos-config/issues/973) (NixOS Facter hardware facts) and devenv-platform's
research epic [#156](https://github.com/sammasak/devenv-platform/issues/156) (#157 to #166).

## Check tuning

Owner, 25 Nov: "keep count of how we can fine tune testing so that we can have some small and fast checks applied and
only run long gates even less often". Per-step seconds are in Loki's `{job="platform",kind="gate-step"}`;
`scripts/check-tuning.py` reads them and the scheduled gate writes its table (#959). "Caught" means a fix commit or PR
names the check. The full gate runs only as the scheduled gate (acer, three a day when main moved) or
`just full-gate`; `scripts/pool_merge_check.py` picks a session's narrow checks from its changed paths.

Runs: 27 Nov pass on `4fc17399` in 7401 s; 29 Nov red on `16b40fcb` in 3393 s (`fleet-contract-test`, fixed by #974);
29 Nov pass on `ccd37f0a` in 1540 s; 30 Nov 11:20 CET red on `fb40fbbc` in 2051 s (fixed by #1019); 30 Nov 19:20 CET
red on `dc758f16` in 3614 s; 1 Dec 03:20 CET red on `ae472765` in 6717 s; 1 Dec `e5181fe0` red in 48 min on
`workers-eval-test` (fixed by #1094); 1 Dec `db951488` pass, 11:20 to 12:09 CET; 1 Dec 19:20 and 2 Dec 03:20 CET red
on `seventh-host-test` (#1154, fixed by #1159); 2 Dec 11:20 CET still running at 12:06 CET.

| Check or step | Typical minutes | Real defects caught (commit or PR) | Depends on |
|---|---|---|---|
| Whole scheduled gate | 25.7 on 29 Nov; 123 on 27 Nov; 49 on 1 Dec | #759, #795, #814, #828, #855, #885, #931, #936, #938, #939, #942, #974, #1094, #1159 | everything |
| lint-comments, lint-shell, deploy-rs-pins | seconds | lint-comments 9d7cec2a (#800); shellcheck d947c2a2 (#795) | `.nix`, `.sh`, `.py`; locks |
| comment-ban (platform, since #1100) | seconds | not yet counted | every tracked code file |
| lint-glue-ratchet (#1150) | seconds | not yet counted | `.py`, `.sh`, shebang scripts, glue in `.nix` |
| fmt-check | 10 s | 747a1f71 (#684) | every `.nix` |
| secrets-verify | 0 s | none traced | `secrets/` |
| nixos-push-eval (`nix flake show`) | acer median 2.4, then 5.7 after 21:00 UTC on 1 Dec, 14 failures in a day (#1161); msi steady | 24cb9892 (#797) | every flake output |
| pre-push, Nix PRs (fast set) | 1.9 to 3.7 | none traced | the pushed tree |
| pre-push, hardware and monitoring PRs | 117 to 225 s | none traced | the pushed tree, the tests naming its paths |
| pre-push, docs-only | 8 to 14 s | test-pool-merge-check red on main (#1034) | the tests whose scripts/test-* names a changed doc |
| gate probe | 4.2 mean | none traced | every host |
| nixos-flake-check | 14.7 mean, 64.6 worst (to 26 Nov) | #795, #787, #931, #828, #856 | every check and x86 host |
| workers-eval-test | 2.1 mean; 8.37 on #1200 | #781, #736, #914, #1200 (shipper peer allowlist) | gate probe, `modules/workers/` |
| seventh-host-test | 3.2 mean | #885, #1159 | hosts.nix, fleet.nix, every host |
| fleet-types, fleet-gaming checks (PR 1132) | fleet-types 0.1; fleet-gaming 0.2 cached, about 2 cold | PR 1132's explicit-null derivation (review round 1) | fleet.nix; asus's gaming entry |
| test-fleet-contract | under 1 with a realized probe; 3.6 on PR 1132's head | #947, #974, PR 1132 | probe, fleet.nix, journal fixtures, the listener address:port scan of every tracked file |
| scorecard-test | 1.5 to 6.8 | #942 | `pkgs/scorecard/`, module sources |
| `nix build .#exec-pool` and exec-pool-test | 6 to 14; exec-pool-test 8.6 on #1143 | #935 | `pkgs/exec-pool/` |
| quota submitter-role regression | 0.07 warm | #1195: legal CLI quota assignments rejected by the database submission whitelist; fixture verifies strict metadata, defaults and idempotency | task serialization and migration 34 |
| quota denied-claim lock regression | 0.20 warm initial failure | #1195: denied candidates retained account locks across the scan; a real runner-role mixed-account fixture also caught denial-audit column privileges | queue claim savepoint and migration 34 ACL |
| quota option descriptions | 0.03 warm | #1195: normal push caught missing nested quota option descriptions; focused readability check covers every exported leaf | declarative quota module |
| shunt-metrics-test | 0.5 | df0f5007 (#759) | probe, `scripts/shunt-metrics.py` |
| shipping-metrics-test | 1 s | none traced | `scripts/shipping-metrics.py` |
| ollama-gpu-test | 0.03 | #855 | `hosts/asus-b460m/`, ollama module |
| deploy-recipes-test | 0.03 | #863 | Justfile, flake.lock |
| Other tests in `tests` (devenv.nix) | 3.8 summed | #936, #938, #939 | most read the gate probe |
| grafana-dashboards | 2.6 mean | #814 | black-pi's dashboards and rules |
| execution-pool-vm | 6.1 to 11.7 | #795 | `modules/workers/`, `pkgs/exec-pool/` |
| pool-merge-check host evaluation | 57 s mean | #794, #799 | the host's modules |
| drv-parity (#1012, per #295 PR) | 100 to 114 s per cold tree on acer, 4.25 GB peak | not yet counted | every host |
| A deploy of acer | about 4 to 50, by slot load; 20 on 2 Dec | none traced | acer's closure, slot load |

Cuts, slowest first: (1) host evaluation repeated by the probe, flake check, seventh-host and workers-eval: one shared
evaluation (#924's tree-keyed record); (2) push evaluations sharing acer's slot memory: a counted lane (#1161);
(3) the flake check under slot load: the gate alone on acer; (4) an acer deploy beside busy slots: night batches.

| Escape | Smallest check that would catch it |
|---|---|
| #777: every pane turn on acer failed with a herdr parse error | one session turn through a pane on a slot before the merge |
| #912: `pkgs/scheduled-gate` failed ruff at build (fixed by #931, ruff in the fast set #957) | a PR touching `pkgs/<name>` builds that package |
| #926: `tests/queue.rs` stopped acer's deploy (fixed by #935) | `nix build .#exec-pool` runs every test target |
| #980: `dev-env-reset-vm` marked UNTESTED, first booted by the 11:20 CET gate on 30 Nov, red | a PR changing `dev-env-reset@` boots `dev-env-reset-vm` on a KVM host before the merge |
| #988, #1000: readability-test red on the 11:20 CET gate on 30 Nov | a PR touching `docs/` or a `sam.*`/`homelab.*` option runs `scripts/test-readability.py` (about 3 min) |
| PR 1109 head 7d1f4a35: two alerts on otelcol counters that exist only after a drop; `grafana-dashboards` red (`still missing after 120 s`), caught by review before the merge; the pre-push owed it | the session runs `just pool-merge-check`, whose `RULE_CHECKS` already builds grafana-dashboards for a rules change; `--runtime-plan` alone selects runtime assertions only |
| #1016: test-pool-merge-check red on main for four hours, found by a docs push | a PR changing a file a scripts/test-* reads runs that test on push (#1034) |
| #1032: `workers-eval-test` read acer's own Codex login (fixed by #1094) | the test runs against an empty login directory |
| #1154: PR 1132 keyed `storeCachePorts` by hostName; seventh-host-test red on two gates (fixed by #1159) | a PR changing fleet.nix runs seventh-host-test before the merge |
| acer's deploy of `84272fab` failed at activation (exit 4) on migration 0032's role (fixed by #1162) | a PR adding an exec-pool migration applies it on a copy of acer's database before the merge |

Rule: a reply states the minutes of each check it ran and what any failure caught. An escape gets a row and a narrow
check, not a longer gate.

## Hosts and deploys

Placement by role (owner, 7 Dec, #1215): acer = hosted sessions; msi = builds and checks with no model (the check lane,
`exec-pool check --requires host-msi-ms7758`, CLAUDE.md's gate section); asus =
Paddock and Pi agents; lenovo at night. Until #1208 is live, msi's four slots still take claude. Paddock is its own
track with its own slot, not ranked under nixos-config work: `exec-pool` makes a sammasak/paddock task require
`paddock` unless `--no-gpu`. Once #1221's slot reserved for it is live, such a task queues for it while asus is off,
as long as asus was seen in the last 4 days; until then it is refused.

A deploy of asus can restart
`paddock.service` and resets the GPU power limit: none while the agent `paddock` measures. `paddock.service` answers
only acer, so it is checked from acer or on asus itself.

Daily gated deploy (owner, 8 Dec): once a scheduled gate is green on main's head, `just deploy acer-swift` from lenovo
goes first; then the running generation, migrations and service health are verified (docs/shipping.md,
verify-service), then the other hosts in their up windows, daily, with the existing tooling. Routine deploys need no
per-deploy owner approval when existing safety constraints hold (dry-activate first on lenovo, Paddock idle for asus,
AdGuard checked). `mayDeploy` (#1276) is chat-order only, not a cadence. Owner gates, unchanged: physical access,
spending money, a real-terminal sudo, secrets recipients, gateway credentials, a production migration, a manual host
wake, an upstream submission and destructive operations. Never, by anyone: force-push and hook bypass (--no-verify, SKIP=).

From lenovo's deploy log of 2 Dec. Owed: merges after a host's head whose parity moves it (shipper log movers).

| Host | Slots | Deployed | Owed |
|------|-------|----------|------|
| acer-swift | `pool1` to `pool4`; hosted sessions: claude, pi, codex | 2 Dec 10:17 CET, `393c2f11` (the 08:30 deploy of `84272fab` failed, fixed by #1162) | #1163, #1158, #1166, #1164, #1136 |
| msi-ms7758 | `pool1` to `pool4`; claude until #1208 (builds and checks, no model) | 2 Dec 10:21 CET, `393c2f11` | #1163, #1158, #1166, #1164, #1136 |
| asus-b460m | none yet; PR 1221 adds the Pi lane's slot (`agent:pi-ready`, [#1209](https://github.com/sammasak/nixos-config/issues/1209)) and a slot reserved for sammasak/paddock (#1215); ollama (130 W cap), `paddock.service` on the #1102 pin, agent `paddock` | 2 Dec 08:19 CET, `84272fab` | #1158, #1136, when Paddock is idle |
| lenovo | coordinator, AdGuard; Herdr agents `lenovo-light` and `lenovo-evidence` | 2 Dec 08:31 CET, `84272fab` (AdGuard answering before and after) | #1136 (dry-activate first, AdGuard checked); #1165 when merged |
| black-pi | monitoring | 2 Dec 10:22 CET, `393c2f11` | nothing |
| naked-pi | none | powered off | #1053 and earlier, behind [#474](https://github.com/sammasak/nixos-config/issues/474); not owed while off |

Post-deploy readings still owed (none in the deploy log): #1045's watchdog check on acer; #1065's steps on lenovo,
acer, msi, asus and black-pi; #1067's `systemctl is-active alloy` per journal host; #1069's restore check on acer
(timers listed, last runs success); #1080's authentik units on acer.

A #295 PR whose parity is the same on every host owes no deploy. No slot holds a GitHub key: slots push through
acer's GitHub sidecar.

## Needs the owner

- #1075: add a ruleset on `main` in sammasak/nixos-config requiring a status check that a host-side runner posts for
  the PR head (the scheduled gate's `nixos:qa` or a fast-set job on acer), and name that host; or close #1075 and
  keep the regex guard.
- Nix "k8s": state its scope in one line (topic 4).
- paddock#55: say go to file the T2-1 to T2-4 chain on truespar/paddock.
- paddock#23: ask upstream whether it wants a Nix flake, or say we ask.
- #1137 (comment of 2 Dec 09:35 UTC): grant the submitter role the shipper ledger rights proposed there.
- #1039: give pool slots access to sammasak/agent-runtime (account permission).
- #653 slice 4: create the GitHub App for per-task tokens and its key.
- #1112 row 27: yes or no on removing the ADR-024 rebuild-trigger deploy grant.
- Physical: power naked-pi on (#474); reboot black-pi for the kernel fix (#601); #645's gaming boot entry.
- Pi in msi slots: msi as a recipient of `claude/*.yaml` and in the `gateway-api` listener's `from` (secrets).
- Claude usage: more headroom is money.

## Off the radar (owner, 30 Nov)

Nothing here is started; a session already running on one finishes and ships.

- Other repositories: herman, factum, nix-audit, pi-harness, llm-gateway, alert-bridge, rf-proto.
- Horizon: [#557](https://github.com/sammasak/nixos-config/issues/557) app platform, planning only. The pool as a
  coding platform for any repository and guest users (vision.md, Horizon).
- NixOS integration testing: [#964](https://github.com/sammasak/nixos-config/issues/964) tracker,
  [#966](https://github.com/sammasak/nixos-config/issues/966),
  [#965](https://github.com/sammasak/nixos-config/issues/965) and
  [#967](https://github.com/sammasak/nixos-config/issues/967) (behind draft
  [#969](https://github.com/sammasak/nixos-config/pull/969), not ours, untouched),
  [#968](https://github.com/sammasak/nixos-config/issues/968) (CUDA test on asus);
  [devenv-platform#171](https://github.com/sammasak/devenv-platform/issues/171); skills
  [#180](https://github.com/sammasak/skills/issues/180), [#181](https://github.com/sammasak/skills/issues/181).
- Shunt pilots: [#834](https://github.com/sammasak/nixos-config/issues/834), skills
  [#167](https://github.com/sammasak/skills/issues/167), [#168](https://github.com/sammasak/skills/issues/168): only
  after #625 decides Shunt.
- Physical: [#645](https://github.com/sammasak/nixos-config/issues/645) (gaming boot entries),
  [#601](https://github.com/sammasak/nixos-config/issues/601) (black-pi kernel fix, draft
  [#616](https://github.com/sammasak/nixos-config/pull/616), not ours, untouched).
- skills: [#104](https://github.com/sammasak/skills/issues/104), [#128](https://github.com/sammasak/skills/issues/128),
  [#176](https://github.com/sammasak/skills/issues/176). devenv-platform:
  [#129](https://github.com/sammasak/devenv-platform/issues/129),
  [#155](https://github.com/sammasak/devenv-platform/issues/155); #157 to #166 are topic 4's input.

## Closed since 1 Dec 20:00 UTC

- nixos-config, merged after the previous realignment (#1146): #1147, #1144, #997 and #1148, #1140, #1149, #1152,
  #1151, #1155, #1156, #1135, #1150, #1157, #1134, #1159, #1160, #1162, #1163, #1158, #1167, #1166, #1164, #1136; before it #1141,
  #1142, #1143, #1138. Issues closed: #1115, #1076, #1085, #1116, #1154, and #295 by #1136 (to reopen).
- skills: #210 merged. devenv-platform: nothing. paddock: PRs 56, 60, 61 merged into their stack bases.

## Gaps

Vision statements or findings with no ticket, each with a proposed title:

1. skills has no devenv-platform wiring for the comment ban: "skills: wire devenv-platform and enable
   platform.commentBan with its baseline".
2. "The pool module and the Paddock work are things others can use" (What done looks like): "exec-pool: a module
   someone else can switch on, with options, defaults, assertions and an example" (partly #295, modules/workers).
3. `rf-lab-boundary`: nix-eval-jobs exceeds its 4096 MiB budget and falls back: "rf-lab-boundary check fits its
   memory budget".

Conflicts: #838 and #968 read as benchmark or proof runs against "No dedicated benchmarks" (#838 is the owner's own
request); #645 serves no part of vision.md; #973 and devenv-platform#156 must stay facts and placement, not an
orchestrator.
