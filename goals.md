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

Four topics in the owner's order, then what is off the radar and the gaps against [vision.md](vision.md). Realigned
on 1 Dec 2026 at 10:50 UTC (11:50 CET), main `db951488`, against every open issue and pull request in
sammasak/nixos-config, sammasak/devenv-platform, sammasak/skills and the fork sammasak/paddock, everything merged or
closed there since the previous realignment (30 Nov 22:45 UTC, main `5c05e850`), and the shipper, deploy and Paddock
logs on lenovo up to 11:30 CET. Anything opened, merged, closed or deployed after that is not reflected. Each open
nixos-config issue and pull request has exactly one linked entry below; other mentions are cross-references. What
shipped before is in git history and the closed issues.

## Rules of the road

- One queue, no calendar. Sections follow the owner's order. Inside a section: breaks first (an alert firing with no
  cause, a host off main, DNS), then the order of the list. An urgent break (DNS, state deleted for no reason) jumps
  everything.
- Focus (owner, 30 Nov): every pool slot works on the nixos-config cleanup (#295 and its two drives, the comment ban
  and deglue). Topic 2's pool-side work and topic 3 are stocked, not dispatched; the Paddock worker on asus continues.
  A defect that stops slots or deploys (topic 1, rows 1 and 2) is part of the cleanup's path and goes first.
- Top repos only (owner, 30 Nov 21:40 CET): work goes to nixos-config, devenv-platform and skills, plus the Paddock
  fork and agent-runtime under their own topics. No session, brief or sweep on herman, factum, nix-audit, pi-harness,
  llm-gateway, alert-bridge, rf-proto or any other repository unless the owner names it.
- Nix first (owner, 30 Nov): a module is judged by the declaration a host writes. Upstream nixpkgs modules, typed
  options and systemd primitives before scripts; a script translated into another language is a rejected PR.
- Boundary ([docs/boundary.md](docs/boundary.md)): nixos-config holds configuration and does not develop apps or
  tools. No new tool or app under `pkgs/`.
- Data and migrations (owner, 30 Nov 15:00 CET): we are the only users. State is not deleted for no reason; no guards
  or migration machinery are built, no import shims or option aliases are added, and a closing PR that touches an
  existing one removes it (docs/modernization.md, "Owner rules for closing PRs").
- The instrument (owner, 30 Nov 15:45 CET): a PR's reviewer grades the diff only, each grade names the rubric anchor it
  applies, and only an independent whole-unit regrade on main decides a unit's grade.
- Iterate, do not perfect. Only "unsafe" or "does not fix the problem" blocks a merge outside #295; other findings
  become follow-ups.
- The #295 bar (stricter, it overrides the line above for #295 PRs):
  - every host's toplevel drvPath, all six, in the PR body for base and head (`just drv-parity origin/main HEAD`); a
    PR that moves a host names it and why and is deployed and checked;
  - every reviewer finding fixed or answered in the PR;
  - an independent 9/10 on the exact head, each of the five criteria (correctness, readability, simplicity,
    reusability, maintainability) at 8 or more; the reviewer is not a subagent of the session that wrote the diff;
  - the review grades the diff (the 15:45 instrument); the unit's grade comes only from its independent regrade;
  - comment lines per touched file do not rise, and touched files have zero statix and deadnix findings.
- Pull requests ship on the session's narrow check on its own head, an independent 9/10 on that head and a clean
  merge. Diff reviews that need no build run as read-only reviewers on lenovo, not in a pool slot. The scheduled gate
  on acer (three runs a day) is the backstop; a clash costs one fix-forward PR.
- Only a reviewer started by the coordinator or monitor side counts for a merge (runbook rule since 1 Dec 08:40 CET);
  a session's own review is a pre-check. Review is sized by risk (skills#175): credentials, the pool runner, firewall
  rules and listeners get the orchestrated review.
- Briefs: a diff over about 400 changed lines is split by directory. Since #1081 (live on acer and msi from 09:35 CET
  on 1 Dec) the pool PR prompt itself asks for the input-shape table and the grep of docs and tracker rows, so a brief
  adds only the split. The first-pass ratio fell from 0.75 to 0.45 on 30 Nov; the cause read on #901 is large #295
  refactors and the comment-ban code, not stricter reviews.
- "40 min build time is crazy": a long gate is a defect (Check tuning), not a cost. "anytime a worker builds
  something it should be put into the cache".
- Work is dispatched as pool sessions (`exec-pool start`, then `exec-pool send`); the one exception is the agent
  `paddock` on asus, which needs the GPU.
- Owner gates are only what no agent can do; they are listed in full under "Only the owner can do", and elsewhere
  only as a cross-reference.

### Night mode

- Night is for shipping: "focus on shipping and not so much on small regressions during night". A red gate step is
  one queued item, not an urgent break.
- msi and asus are off 21:00 to 08:30 CET and are never woken; acer and lenovo keep working at night.
- acer runs two pool sessions at night and three by day, never four: three sessions and one `nix eval` do not fit
  its shared 9 GiB at night (three kernel kills on 30 Nov, #1063).
- acer deploys are batched (about 02:30 or 07:30 CET, or the morning batch after 08:30): a deploy build beside busy
  slots caused eight memory kills on 26 Nov (#827). The Pis and lenovo deploy at night when nothing else deploys.

## 1. nixos-config

End goal: "One modular NixOS configuration. A machine gets a role by turning on a module." (vision.md, part 1), and
under [#295](https://github.com/sammasak/nixos-config/issues/295) every module earns an independent 9/10. The record
is [docs/modernization.md](docs/modernization.md) (the same text is the body of #295): inventory, lanes A to D, start
order. Not repeated here. The platform side (devenv-platform, skills) is in this topic where it serves the cleanup.

Unit to done (docs/modernization.md, "Unit to done"): a read-only whole-unit review on main, by a reviewer that
did not review the PR, grades a unit and lists its deficiencies; they become plan rows; PRs close the rows; an
independent regrade on main marks the unit done only at an overall of 9 or more with no criterion under 8.

Count (docs/modernization.md, "Count", tracker batch 3 at `61348304`, still true at `db951488`): **confirmed 4**
(modules/homelab/monitoring/lib.nix, modules/core/kernel-hardening.nix, modules/homelab/monitoring/dashboards.nix,
modules/core/resource-hygiene.nix), **in closing 20**, **reviewed 31 of 181**. The earlier "confirmed 5 of 178" is
the count before batch 3 (#1086): PR 1054 changed flake-modules/resource-hygiene-check.nix after R12 graded it 9, so
that grade no longer grades its head and the unit is in closing; and the total moved from 178 to 181 (#1068 deleted
two units, five new units have no review yet). Of the PRs merged since `61348304`, none touches a confirmed unit,
and the reviewed units they touch (fleet.nix by #1073, authentik.nix by #1080, workers/default.nix by #1077) were
already in closing; ntfy.nix and tailscale.nix have no independent review yet, so the numbers stand.

Three drives run under #295:

- **Closings**: one unit's deficiency rows closed per PR, then an independent regrade.
- **Comment ban** ([#1060](https://github.com/sammasak/nixos-config/issues/1060); owner, 30 Nov): every comment is a
  tautology, an excuse, stale or a decision record. Tautology and stale are deleted; an excuse is deleted and its
  hack gets an issue (label `comment-excuse`); a decision record moves to `docs/adr/`. The central lint is merged in
  devenv-platform (#173: `platform.commentBan`, a git hook and a task, with the estimate command) and the
  `/delete-comment` skill is aligned with it (skills#199). The ban is not yet enabled in nixos-config: that is the
  enabling PR (row 5). nixos-config held 4424 comment lines at `61348304`; 4152 remain once #1084 merges (#1084's
  estimate table, and #1060's comment 7304467726 of 1 Dec 07:46 UTC).
- **Deglue** ([#1061](https://github.com/sammasak/nixos-config/issues/1061); owner, 30 Nov): unnecessary Bash and
  Python glue, imperative configuration, duplication and workarounds go, replaced by upstream modules, typed options
  and systemd primitives. The inventory (39 rows) expects about 4,400 lines removed; about 27,000 lines of apps
  leave for agent-runtime instead. Ratchet baseline: 11,671 glue lines under `scripts/` and `pkgs/`, 30
  `writeShellScript`, 57 `writeShellApplication`, 3 inline-shell Exec lines; all four only go down. Rows 19 and 26
  were judged keep, row 20 moves to plan B4 (#1061, 1 Dec).

What merged or closed since the previous realignment is under "Closed since the last realignment".

Next, in order:

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 0 | [#825](https://github.com/sammasak/nixos-config/issues/825) ScheduledGateRed, with [#826](https://github.com/sammasak/nixos-config/issues/826) (RetroDueStepFailsRepeat): the full gate on `e5181fe0` (acer, 09:39 to 10:27 CET, 48 min) was red on one step, `workers-eval-test`. Cause: #1032's acer openai row expects 503, but the test's local Caddy read acer's own Codex login and answered 200. #1094 (merged 11:17 CET) points the test at an empty login directory; #1078 keeps a red step's line in the journal. The scheduled run started at 11:20 CET (head not read) | a scheduled run on main green, `workers-eval-test` included; then close both |
| 1 | [#1090](https://github.com/sammasak/nixos-config/issues/1090) a guest's user manager (user@1000) killed for memory is never restarted, and the next host deploy fails at container reload and rolls back (acer pool1 and pool4: failed deploys at 08:45 and 08:47 CET on 1 Dec; worked around by starting user@1000 by hand). A session is on it | the fix in modules/workers merged, upstream systemd directives first, with a test that kills the user manager in a guest and reloads the container; acer and msi deployed with it |
| 2 | [#1093](https://github.com/sammasak/nixos-config/issues/1093) four of eight slots quarantined (acer pool1 and pool4, msi pool3 and pool4): the reset's unpushed-work scan reads uv's cache checkout as unpushed work. Fix [#1096](https://github.com/sammasak/nixos-config/pull/1096), head `ffa26940`: 9/10 at 10:49 UTC, then 8/10 at 10:53 UTC on the same head (blocking: its body's per-slot release status; non-blocking: `~/.cache/wt` worktrees are now skipped by the scan, to be filed as an issue) | #1096 at an independent 9/10 on its head, merged and deployed to acer and msi; each slot still quarantined released by removing its marker and one reset that succeeds |
| 3 | Owed deploys (details under Hosts and deploys): lenovo #1073, #1080 and #1087; asus #1080 | lenovo deployed with dry-activate first and AdGuard answering before and after, then the udev trigger and an `ethtool -k` reading; asus deployed when Paddock is idle; post-deploy readings recorded |
| 4 | Comment ban, nixos-config PR 1 by directory: #1077 merged (modules/workers, six ADRs); part 2 [#1084](https://github.com/sammasak/nixos-config/pull/1084) modules/workers/core.nix (21 ADRs; head `1e067311`, conflicting since #1086; last grade 8/10 on the earlier head `a4a285fa`, blocking: parity not stated); then the other directories | each part merged at an independent 9/10; #1060's lines-shed table current |
| 5 | Comment ban, the enabling PR (no PR yet): bumps devenv-platform, enables `platform.commentBan` with its baseline, removes `lint_ratchet` comments mode and `nix-comment-lint.sh`, and replaces the five-kinds policy in CLAUDE.md | merged at the #295 bar; the hook refuses a new comment |
| 6 | Comment ban, skills and devenv-platform: skills batches 1 to 4 merged (skills#200, #201, #203, #204); left: `.archived/`, `skills/`, `agents/`, `.githooks/`, `task-modules/` and the rest. [skills#205](https://github.com/sammasak/skills/issues/205): `skills:test:tasks:agent-orchestration` red on main (two dispatch fixtures cite paths outside the role's budget). devenv-platform's own sweep not started | each sweep merged; skills#205 fixed; the excuse issues below stocked |
| 7 | Deglue (#1061), smallest risk first; merged #1064, #1068, #1070, #1071, #1080, #1087. Now [#1095](https://github.com/sammasak/nixos-config/pull/1095) row 32, the native-otel-relay config from a sops template (9/10 and 7/10 on `3f021040`). Then row 35 (Rust toolchain from the inputs), row 18 (shunt activation script, with its ShuntCollectorStale change), row 3 (`exec-pool-legacy-sessions.nix`, released on 1 Dec: the five kept trees are discardable), the glue ratchet and the `/deglue` skill | each PR merged at the #295 bar with upstream source lines, the declaration before and after, and parity; the ratchet committed; #1061's table current |
| 8 | Closings in review: [#1088](https://github.com/sammasak/nixos-config/pull/1088) fleet FL-D6 and FL-D5 (9/10 on `5c04895e`, then conflicting; moves lenovo, acer, msi and asus); [#1092](https://github.com/sammasak/nixos-config/pull/1092) monitoring, one owner for the Loki port, domain, sites and enable (the restart of [#1052](https://github.com/sammasak/nixos-config/pull/1052); 8/10 on `880b101b`, conflicting) | each merged at the #295 bar and deployed where it moves a host; #1052 closed with a pointer to #1092 |
| 9 | Closings stocked: RH2-3 (role base wired once); alloy-otlp PR 2 (AO-3 drop alerts, AO-4 comments); fleet after #1088 (FL-D1, FL-D4, FL-D7 to FL-D9; FL-D3 with A5 as its own daytime PR; pair rules become Nix assertions, never JSON); workers/core; RD-T | each merged at the #295 bar and regraded |
| 10 | Independent regrades of the 20 units in closing, first those closed overnight: laptop.nix and no-suspend.nix (#1065), alloy-otlp.nix, edge.nix and fleet.nix (#1067), open-webui.nix and llm-gateway.nix (#1069), base.nix, the two hardware units and hosts/black-pi (#1053, #1054) | posted on #295 by reviewers that did not review the closing PRs; a unit at 9+ with no criterion under 8 is confirmed; tracker batch 4 with the new count |

Excuse issues from the comment pass, label `comment-excuse`, stocked behind rows 4 to 7, smallest first: nixos-config
[#1074](https://github.com/sammasak/nixos-config/issues/1074) (bwrap /proc rewrite),
[#1075](https://github.com/sammasak/nixos-config/issues/1075) (pre-push gate enforced outside the command text),
[#1076](https://github.com/sammasak/nixos-config/issues/1076) (nix-build lane argument parsing),
[#1082](https://github.com/sammasak/nixos-config/issues/1082) (records shipper's group-writable directory),
[#1083](https://github.com/sammasak/nixos-config/issues/1083) (prepareDirs goes on without its lock) and
[#1085](https://github.com/sammasak/nixos-config/issues/1085) (terminal socket path duplicated); skills
[#186](https://github.com/sammasak/skills/issues/186) to [#198](https://github.com/sammasak/skills/issues/198) and
[#202](https://github.com/sammasak/skills/issues/202) (hooks before coord, then evals).

Kept beside #295 because each PR leans on them:

| # | Issue | Done when |
|---|-------|-----------|
| 11 | [#835](https://github.com/sammasak/nixos-config/issues/835) gate speed: acer slots waited 18140 s in one day behind the scheduled gate; [#1091](https://github.com/sammasak/nixos-config/pull/1091) stops a slot's evaluation waiting out the gate (8/10 on `265e1e7f`, blocking: ADR 0005 stale). Draft [#918](https://github.com/sammasak/nixos-config/pull/918) is not ours and untouched | #1091 merged and deployed to acer; the full gate stays well under 40 min and worker builds land in the cache; runs: 30 Nov 19:20 CET 3614 s, 1 Dec 03:20 CET 6717 s, 1 Dec `e5181fe0` 48 min |
| 12 | [#837](https://github.com/sammasak/nixos-config/issues/837) check tuning | a scheduled run on acer records `step=check-tuning result=pass` and the table below is refreshed; then close |
| 13 | [#624](https://github.com/sammasak/nixos-config/issues/624) actionable alerts | every firing alert has a delivered receipt with its cause; receipts proven on 27 Nov (#960) |
| 14 | [#14](https://github.com/sammasak/nixos-config/issues/14) AdGuard scoped DNS ports (oldest, 3 Oct) | a tailnet client gets an answer and a source outside LAN and tailnet is refused; then close |

## 2. paddock

End goal: Paddock on asus serves real work for the fleet's agents, and its SSD-backed MoE streaming is good enough
to contribute upstream (vision.md, "4. Local inference that earns its place"). Fork sammasak/paddock, upstream
truespar/paddock. Every fork PR is graded by the rubric [paddock#22](https://github.com/sammasak/paddock/issues/22);
branches are cut from upstream main. Rule of work: nothing is filed on truespar/paddock before the owner has been
told.

State at the read time. The four strict GPU gates passed on `03338f9` (09:20 CET, 1 Dec). Track 2:
[48](https://github.com/sammasak/paddock/pull/48) (T2-3, 9/10 on `3d26f69`, upstream-ready after a squash),
[49](https://github.com/sammasak/paddock/pull/49) (T2-4, 9/10 on `b0566f3`, merge-only: no caller yet) and
[50](https://github.com/sammasak/paddock/pull/50) (9/10 on `03338f9`; needs 43, 48 and 49 first and a squash).
[44](https://github.com/sammasak/paddock/pull/44) (T1-1, the flake) is 9/10 on `3810e37` and not upstream-ready
(three findings; its builds are still at `8a8366d`). [51](https://github.com/sammasak/paddock/pull/51) (T2-5) is 8/10
on `7a59e06`: its GPU gate first hit an out-of-memory error in the reference arm; at the 11:18 CET rerun the host arm
passed and the compare failed on one short prompt, so the worker sets the tolerance from measurement (head
`ba8bfb65` at the read). Integration branch `integrate/t2-stack` takes option (a): the stack side for the disk files,
the fork's slot-cache sizing kept. Ready to offer upstream once the owner has been told (48 too, once squashed):
[34](https://github.com/sammasak/paddock/pull/34), [35](https://github.com/sammasak/paddock/pull/35),
[43](https://github.com/sammasak/paddock/pull/43) and [46](https://github.com/sammasak/paddock/pull/46). Comment ban:
estimate only (79,431 comment lines are upstream's, 115 are ours); no deletion and no ban on the fork.

Next, in order:

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 1 | PR 51's strict GPU gate ([paddock#30](https://github.com/sammasak/paddock/issues/30)) | the gate passes on the exact head inside a GPU window of at most 25 min; PR 51 regraded 9/10 on that head; `paddock.service` back and answering from acer |
| 2 | `integrate/t2-stack` (option a) | the strict gates pass on that branch; only then the service switches to it, and it answers from acer |
| 3 | Upstream shape of 48, 49, 50 and 44 | 48 squashed; 50 squashed after 43, 48 and 49; 44's three findings fixed and its builds redone at its head |
| 4 | [paddock#45](https://github.com/sammasak/paddock/issues/45) wrong numerics after the width-narrowing retry | closed with the 30 Nov GPU run that showed it fixed by PR 46 (`02143db`) |
| 5 | [#874](https://github.com/sammasak/nixos-config/issues/874) phase C | Paddock serves real Pi work; the four-agent result is posted |
| 6 | [#807](https://github.com/sammasak/nixos-config/issues/807) local-model lane | 20 lane tasks on Paddock at a local share of 50 percent or more (gate below) |
| 7 | [#838](https://github.com/sammasak/nixos-config/issues/838) biggest MoE (122B, then 397B) | after 5 and 6 |

Trackers: [paddock#33](https://github.com/sammasak/paddock/issues/33) (track 2: T2-1 to T2-4 are
[#26](https://github.com/sammasak/paddock/issues/26) to [#29](https://github.com/sammasak/paddock/issues/29)) and
[paddock#32](https://github.com/sammasak/paddock/issues/32) (track 1: T1-1 is
[#23](https://github.com/sammasak/paddock/issues/23)). Not now: T1-2, T1-3
([#24](https://github.com/sammasak/paddock/issues/24), [#25](https://github.com/sammasak/paddock/issues/25)), T2-6
([#31](https://github.com/sammasak/paddock/issues/31)), fork draft PRs [1](https://github.com/sammasak/paddock/pull/1),
[2](https://github.com/sammasak/paddock/pull/2), [3](https://github.com/sammasak/paddock/pull/3) and
[38](https://github.com/sammasak/paddock/pull/38).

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

Stocked, not dispatched, while every slot is on topic 1. The two pool defects that stop slots and deploys today
(#1090, #1093) are topic 1, rows 1 and 2.

| # | Issue or PR | Done when |
|---|-------------|-----------|
| 1 | [#1063](https://github.com/sammasak/nixos-config/issues/1063) three sessions do not fit acer's 9 GiB slice (held by rule: two at night, three by day); with [#903](https://github.com/sammasak/nixos-config/issues/903) and [#827](https://github.com/sammasak/nixos-config/issues/827) | a declared night slot count of two on acer, or per-slot limits so the session that grows is the one killed; no kill of a neighbour over a night |
| 2 | [#1006](https://github.com/sammasak/nixos-config/issues/1006) unpushed work lost at a slot reset; fix [#1079](https://github.com/sammasak/nixos-config/pull/1079) (8/10 on `0bc26f02`, no blocker, five items sent) | every path that resets a slot first pushes the tree to the session's wip ref or refuses, with a test on the lost-work case; merged and deployed |
| 3 | [#1011](https://github.com/sammasak/nixos-config/issues/1011) a session restarted from a PR branch cannot push to it (it cost superseding PRs on 30 Nov and 1 Dec) | a session started from an open PR's head pushes to that PR's branch (fast-forward only, never force), with a test |
| 4 | Queue control (no ticket, see Gaps): no hold, no reprioritise, aging outranks a fresh higher priority, a requeue restarts from main | filed and sized; the smallest of the four shipped first |
| 5 | [#997](https://github.com/sammasak/nixos-config/pull/997) (8/10 on `0933fff6`, head now `5199c1e7`) | a pushed session with no PR is flagged on the session report; merged and deployed |
| 6 | [#1004](https://github.com/sammasak/nixos-config/issues/1004) msi `dev-env-reset@pool2` failed after the stop at a drain | the second reset at a drain succeeds or is refused without failing the unit |
| 7 | [#1005](https://github.com/sammasak/nixos-config/issues/1005) acer pool1 quarantined by a foreign session's process | the alert names the session, and the slot comes back by its runbook |
| 8 | [#646](https://github.com/sammasak/nixos-config/issues/646) finding 9 | the v0.1 acceptance script runs in a VM and prints PASS, FAIL or UNTESTED per criterion |
| 9 | [#653](https://github.com/sammasak/nixos-config/issues/653) slices 1 to 3 | the push filter is on for msi after one passed and one refused push on acer (slice 4 is the owner's) |
| 10 | [#625](https://github.com/sammasak/nixos-config/issues/625) Shunt | kept or removed on acer pool1 from a full 24 h per-arm window |
| 11 | [#806](https://github.com/sammasak/nixos-config/issues/806) ledger | merged changes and cost per merged change read per agent and model |
| 12 | [#971](https://github.com/sammasak/nixos-config/issues/971) Codex native resume (draft [#972](https://github.com/sammasak/nixos-config/pull/972), not ours, untouched) | the harness exposes a whole-tree shutdown result, or the issue waits on upstream Codex |

The move of apps and tools out of nixos-config into sammasak/agent-runtime (boundary plan A, the heavy lock first)
is parked on [#1039](https://github.com/sammasak/nixos-config/issues/1039): pool slots cannot reach that repository.

## 4. nix "k8s"

not started, no scope yet

vision.md says "Services run as plain systemd units and nspawn containers. No container orchestrator." The first
step when the topic opens: a one-page note on what nix "k8s" means within that line (declarative placement of units
across hosts). Its inputs already exist and stay unread until then:
[#973](https://github.com/sammasak/nixos-config/issues/973) (NixOS Facter hardware facts) and the research backlog
under devenv-platform's epic [#156](https://github.com/sammasak/devenv-platform/issues/156) (#157 to #166: closure
executor on systemd, closure distribution, scheduling, node pools, networking, rollout).

## Check tuning

Owner, 25 Nov: "keep count of how we can fine tune testing so that we can have some small and fast checks applied and
only run long gates even less often". Per-step seconds are in Loki's `{job="platform",kind="gate-step"}`;
`scripts/check-tuning.py` reads them and the scheduled gate writes its table (#959). "Caught" means a fix commit or PR
names the check. The full gate runs only as the scheduled gate (acer, three a day when main moved) or
`just full-gate`; `scripts/pool_merge_check.py` picks a session's narrow checks from its changed paths.

Runs: 27 Nov pass on `4fc17399` in 7401 s; 29 Nov red on `16b40fcb` in 3393 s (`fleet-contract-test`, fixed by #974);
29 Nov pass on `ccd37f0a` in 1540 s. 30 Nov: #991 cut the checks' evaluation from 1208 s to 699 s (one run on msi);
30 Nov 19:20 CET red on `dc758f16` in 3614 s and 1 Dec 03:20 CET red on `ae472765` in 6717 s (#825, topic 1 row 0),
both the gate record's `seconds=` (Loki `{kind="gate"}`); the scheduled-gate unit's journal gives 3625 s and 6737 s,
its wall time with setup.
30 Nov 11:20 CET red on `fb40fbbc` in 2051 s, two steps (diagnosis on #825): nixos-flake-check's
`dev-env-reset-vm`, a real regression from #980 (a refusal that leaves the unit inactive reads `ExecMainStatus` 0,
not 75); readability-test, from #988 (host counts in docs/modernization.md) and #1000 (the `homelab.ntfy.port`
removal stub has no description). #1019 fixes all three (merged 14:39 CET); its `dev-env-reset-vm` is owed to the
19:20 CET scheduled run. 30 Nov, an escape: #1016 re-indented flake-modules/journal-collector-check.nix, and
scripts/test-pool-merge-check.py, which matched the names at 8 spaces, failed on main from 13:20 CET until #1034 (17:24
CET); every goals.md push in between was refused by the pre-push hook.

| Check or step | Typical minutes | Real defects caught (commit or PR) | Depends on |
|---|---|---|---|
| Whole scheduled gate | 25.7 on 29 Nov; 123 on 27 Nov; 26.0 mean over 7 runs to 26 Nov | #759, #795, #814, #828, #855, #885, #931, #936, #938, #939, #942, #974 | everything |
| lint-comments, lint-shell, deploy-rs-pins | seconds | lint-comments 9d7cec2a (#800); shellcheck d947c2a2 (#795) | `.nix`, `.sh`, `.py`; locks |
| fmt-check | 10 s | 747a1f71 (#684) | every `.nix` |
| secrets-verify | 0 s | none traced | `secrets/` |
| nixos-push-eval (`nix flake show`) | 2.3 mean | 24cb9892 (#797) | every flake output |
| pre-push, Nix PRs (fast set) | 1.9 to 3.7 | none traced | the pushed tree |
| pre-push, hardware and monitoring PRs | 117 to 225 s | none traced | the pushed tree, the tests naming its paths |
| pre-push, docs-only | 8 to 14 s | test-pool-merge-check red on main (#1034) | the tests whose scripts/test-* names a changed doc |
| gate probe | 4.2 mean | none traced | every host |
| nixos-flake-check | 14.7 mean, 64.6 worst (to 26 Nov) | #795, #787, #931, #828, #856 | every check and x86 host |
| workers-eval-test | 2.1 mean | #781, #736, #914 | gate probe, `modules/workers/` |
| seventh-host-test | 3.2 mean | #885 | hosts.nix, fleet.nix, every host |
| fleet-types, fleet-gaming checks (PR 1132) | fleet-types 0.1 (fleet.nix alone); fleet-gaming 0.2 cached, about 2 cold (asus evaluated) | PR 1132's explicit-null derivation (review round 1) | fleet.nix; asus's gaming entry |
| test-fleet-contract | under 1 with a realized probe; 3.6 on PR 1132's head | #947, #974, PR 1132 (a Loki port literal in a check seed; its own missing import) | probe, fleet.nix, journal fixtures; since PR 1132 also the listener address:port scan of every tracked file, which left the lints lane, so a docs-only push no longer runs it and the scheduled gate catches such a doc |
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
| PR 1109 head 7d1f4a35: two alerts on otelcol counters that exist only after a drop; `grafana-dashboards` red (`still missing after 120 s`), caught by review before the merge; the pre-push owed it | a PR touching `modules/homelab/monitoring/rules` builds `.#checks.x86_64-linux.grafana-dashboards` (about 5 min) |
| #1016: test-pool-merge-check red on main for four hours, found by a docs push | a PR changing a file a scripts/test-* reads runs that test on push (#1034) |

Rule: a reply states the minutes of each check it ran and what any failure caught. An escape gets a row and a narrow
check, not a longer gate.

## Hosts and deploys

Placement: acer, then msi, asus last (ollama, Paddock, GPU). At night only acer and lenovo take work. A deploy of
asus can restart `paddock.service` and resets the GPU power limit: none while the agent `paddock` measures.
`paddock.service` answers only acer (its listener's `from`), so it is checked from acer or on asus itself.

| Host | Slots | Deployed | Owed |
|------|-------|----------|------|
| acer-swift | `pool1` to `pool4`, of which `pool1` and `pool4` are quarantined (#1093); claude, pi, codex | 1 Dec 09:35 CET, main `e5181fe0` | no merged PR since moves acer; post-deploy readings below |
| msi-ms7758 | `pool1` to `pool4`, of which `pool3` and `pool4` are quarantined (#1093); claude; off 21:00 to 08:30 | 1 Dec 09:39 CET, main `e5181fe0` | nothing |
| asus-b460m | none; ollama (130 W cap), `paddock.service`, agent `paddock` | 1 Dec 09:21 CET, main `61348304`, after the GPU gates | #1080 (drops a duplicate `install -d` in paddock.nix), when Paddock is idle |
| lenovo | coordinator, AdGuard | 1 Dec 08:32 CET, main `61348304` | #1073 (ntfy firewall scope), #1080 (tailscale sysctls), #1087 (tailscale UDP GRO `.link`): dry-activate first, AdGuard checked before and after, then `udevadm trigger --action=add --subsystem-match=net` and an `ethtool -k` reading on its NICs |
| black-pi | monitoring | 1 Dec 06:06 CET, main `44012a01` | nothing (no PR merged since moves it) |
| naked-pi | none | powered off; left off until the owner powers it on | #1053 and earlier, behind [#474](https://github.com/sammasak/nixos-config/issues/474); not counted as owed work while off |

### Deploy ledger

1 Dec, times CET, from the deploy batch log and the shipper log on lenovo (`~/.cache/deploy-batch-1201.md`,
`~/.cache/pool-shipper-1125.md`). "Confirmed" means deploy-rs confirmed and the post-deploy check passed; it is not a
service-level end-to-end check.

| Host | Time (CET) | Main | Carried (merged PRs that move the host, since its previous deploy) | Result |
|---|---|---|---|---|
| black-pi | 06:06 | `44012a01` | #1065, #1067 (alloy) | confirmed |
| lenovo | 08:32 | `61348304` | #1064, #1065, #1067 | confirmed; dry-activate showed no DNS unit; AdGuard answered after |
| msi-ms7758 | 08:35 | `61348304` | #1053, #1064, #1065, #1067, #1070 | confirmed |
| acer-swift | 08:45, 08:47 | `61348304` | #1064, #1065, #1067, #1069, #1070 | failed twice at the reload of `container@pool1` and `pool4`, rolled back (#1090) |
| asus-b460m | 09:21 | `61348304` | #1053, #1064, #1065, #1067 | confirmed; `paddock.service` and ollama active, not restarted by the deploy |
| acer-swift | 09:23 | `7a737dd8` | the same, plus #1080 | confirmed, after user@1000 was started by hand in pool1 and pool4 |
| acer-swift | 09:35 | `e5181fe0` | #1081 | confirmed |
| msi-ms7758 | 09:39 | `e5181fe0` | #1081 | confirmed |

Post-deploy readings still owed: #1045's watchdog check on acer; #1065's steps 1 to 6 on lenovo, steps 1 and 2 and
`cpu-power-tuning` on acer, step 1 on msi, asus and black-pi; #1067 per journal host `systemctl is-active alloy` and
its journal without permission errors; #1069 one run of each backup with its restore check on acer; #1080 the
authentik units active on acer after their restart; #1087's `ethtool -k` on lenovo after its deploy.

A #295 PR whose parity is the same on every host owes no deploy. No slot holds a GitHub key: slots push through
acer's GitHub sidecar.

## Only the owner can do

- #1039: giving pool slots reach to sammasak/agent-runtime is an account permission.
- #653 slice 4: per-task tokens need a GitHub App and its key.
- #645, #601, #474: physical (placed under Off the radar). naked-pi stays off until the owner powers it on.
- Pi in msi slots: msi as a recipient of `claude/*.yaml` and in the `gateway-api` listener's `from` is a secrets change.
- Claude usage: more headroom is money.

## Off the radar (owner, 30 Nov)

Nothing here is started; a session already running on one finishes and ships.

- Other repositories: herman, factum, nix-audit, pi-harness, llm-gateway, alert-bridge, rf-proto. The seven
  comment-ban briefs for them and the Pi context-guard brief were dropped on 30 Nov.
- Horizon: [#557](https://github.com/sammasak/nixos-config/issues/557) app platform, planning only; its unused
  registry stack left with deglue (#1068) and a first real app brings back what it needs. The pool as a coding
  platform for any repository and guest users (vision.md, Horizon).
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
  [#616](https://github.com/sammasak/nixos-config/pull/616), not ours, untouched, needs a reboot), #474 (naked-pi is
  off).
- skills: [#104](https://github.com/sammasak/skills/issues/104), [#128](https://github.com/sammasak/skills/issues/128)
  (close once a slot's review uses the shipped prompts); [#176](https://github.com/sammasak/skills/issues/176)
  (wording only). devenv-platform: [#129](https://github.com/sammasak/devenv-platform/issues/129),
  [#155](https://github.com/sammasak/devenv-platform/issues/155); the orchestration research #157 to #166 is
  topic 4's input.

## Closed since the last realignment

From 30 Nov 22:45 UTC to the read time.

- nixos-config, merged: #1066 (the realignment), #1067 (alloy, one instance per host), #1065 (laptop closing 2),
  #1069 (one restore-checked SQLite backup), #1068 (app-manifest stack deleted), #1070 and #1071 (deglue), #1072
  (msi imports shunt-metrics again), #1073 (ntfy B20), #1077 (comment ban part 1, modules/workers), #1078 (a red
  step's line survives), #1080 (deglue: authentik `RuntimeDirectory`, two duplicates), #1081 (pool PR prompt: input
  shapes and docs grep), #1086 (#295 tracker batch 3), #1087 (deglue: tailscale UDP GRO by a `.link` drop-in),
  #1089 (push eval skipped when only unread files changed, #900), #1094 (`workers-eval-test` reads an empty login
  directory, #825).
- nixos-config, superseded: #1046, #1057 and #1059. GitHub records them as merged, because their commits went in
  with #1065, #1067 and #1069.
- nixos-config, closed unmerged: #1056 and #1058 (old-policy comment sweeps; the comment ban's parts take their
  files).
- devenv-platform: #173 merged (central comment ban); #172 recorded as merged through #173.
- skills: #199 (`/delete-comment` aligned with the merged module), #200, #201, #203 and #204 (comment sweep batches
  1 to 4) merged.
- paddock: nothing merged or closed. No issue was closed in the four repositories.

## Gaps

Vision statements or findings with no ticket, each with a proposed title:

1. Queue control (topic 3, row 4), four findings from 30 Nov: "exec-pool: hold a host at N running sessions";
   "exec-pool: change a queued row's priority"; "exec-pool: a fresh priority that must run next is not outranked by
   aged rows"; "exec-pool: an automatic requeue of a session with a PR continues from the PR head, not from main".
2. #1089's two non-blocking follow-ups: "push eval: a test for the never-downgrade guard" and "gate record: an owed
   fast gate marks an inferred evaluation".
3. The comment ban has no hook in skills, which has no devenv-platform wiring: "skills: wire devenv-platform and
   enable platform.commentBan with its baseline". devenv-platform's own sweep has neither PR nor issue:
   "devenv-platform: comment ban PR 1 for its own tree".
4. Topic 4 has no scope ticket, and "No container orchestrator" (vision.md part 1) may conflict with "k8s": "nix
   k8s: one-page scope of placement without an orchestrator".
5. "The pool module and the Paddock work are things others can use" (What done looks like): "exec-pool: a module
   someone else can switch on, with options, defaults, assertions and an example" (partly #295, modules/workers).
6. `rf-lab-boundary`: nix-eval-jobs exceeds its 4096 MiB budget and falls back: "rf-lab-boundary check fits its
   memory budget".
7. The first-pass review ratio is read only over the last 20 PRs (#901): "shipping metrics: first-pass ratio per PR
   size".

The earlier gap "a review by a subagent of the writing session was accepted as independent" is now a runbook rule
(Rules of the road), and the pool-guest user-manager defect has its ticket (#1090).

Conflicts: #838 and #968 read as benchmark or proof runs against "No dedicated benchmarks" (#838 is the owner's own
request); #645 serves no part of vision.md; #973 and devenv-platform#156 must stay facts and placement, not an
orchestrator.
