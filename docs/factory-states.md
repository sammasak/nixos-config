# Factory state machines

Four machines describe the dark factory: a work item, a worker slot, a delivery, and an improvement to the factory
itself. Nothing here is a new engine. A state is a fact you can read from GitHub or a host. No state is stored. The
picker (`pkgs/factory-pick/factory_pick.py`), the exporter (`pkgs/factory-outcomes/factory_outcomes.py`), the deploy
timer (`pkgs/deploy-due/deploy_due.py`) and the coordinator move items. This page says what each must do and marks
what the code does not do yet.

Read at nixos-config `afd83877` and skills `5232cad`. Every name is in the code at those commits, or is marked
**MISSING**. Part E lists each gap as one future issue. The plan this follows is #1939.

Words: *picker* is `factory-pick.timer` on lenovo, every five minutes. *Slot* is a dev guest (`dev1`, `dev2`) on an
always-on host. *Coordinator* is the interactive session. *Timer* is `deploy-<host>.timer`. A limit marked *choice*
is a number picked here, not a measurement.

## A. Work item (an issue with its PR)

A PR belongs to issue N by `Closes`, `Fixes`, `Resolves` or `Refs #N` in its body, or by its head `pool/<repo>-<N>`.

```mermaid
stateDiagram-v2
  [*] --> untriaged: issue opened
  untriaged --> ready: Triage ready
  untriaged --> hold: Triage blocked, needs-owner, epic, tracking, question
  untriaged --> dropped: Triage duplicate or wontfix
  ready --> running: Slot and Job implement
  running --> review: Done PR
  running --> ready: Timeout after 90 min
  running --> hold: Unparsed, or 3 claims with no result
  review --> mergeable: grade 9 or 10 on head
  review --> fix: grade under 9 on head
  fix --> review: new head
  fix --> hold: third grade, still under 9
  mergeable --> fix: conflict or proof failure (MISSING)
  mergeable --> review: new head
  mergeable --> merged_not_live: gh pr merge, changes a host
  mergeable --> completed: gh pr merge, no host change
  merged_not_live --> completed: Live PASS on every host
  merged_not_live --> hold: Live FAIL (MISSING)
  hold --> ready: reason gone, relabel
  hold --> dropped: Drop line
  completed --> [*]
  dropped --> [*]
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| untriaged | Open issue, no `agent:pool-*` label | picker (job `triage`) | `Triage: <class>`: `ready` adds `agent:pool-ready`; `blocked`, `needs-owner`, `epic`, `tracking`, `question` add `agent:pool-hold` and the class; `duplicate`, `wontfix` add that label | 60 min (choice) | MISSING: not an exporter state, no alert. No slot takes `triage` today |
| ready | `agent:pool-ready`, no open linked PR | picker | `Slot: <host>-<slot>` with `Job: implement`; the picker adds `agent:pool-running` and removes ready | 15 min | EXISTS: `factory_state_items{state="ready"}`, alert `FactoryReadyUnclaimed` |
| running | `agent:pool-running` and the latest claim names a busy slot | that slot | `Done: PR #<n> (head <40 hex>)` to review. `Timeout: <slot>` at 90 min, back to ready once the slot is emptied. `Unparsed: <slot>` to hold. `Held: N claims ended with no result` after 3 to hold | 75 min (xs 45, m 120); picker acts at 90 | EXISTS: `factory_state_oldest_seconds{state="running"}`, `factory_state_breaches_total`. Alert MISSING |
| review | Open linked PR, no counted grade on its head | picker, then the reviewing slot | `Grade: N/10 (head <sha>)` inside a `Job: review` claim by a slot that never implemented or fixed it. 9 or 10 to mergeable, lower to fix | 45 min | EXISTS: alert `FactoryStateOverLimit` at 90 min. A review claim has no timeout: MISSING |
| fix | Newest counted grade on head under 9, fewer than 3 grades | picker, then the fixing slot | A new head, closed by `Done: PR #<n> (head <sha>)`, to review. Third grade still under 9 to hold | 60 min; picker acts at 90 | EXISTS: `factory_state_oldest_seconds{state="fix"}`. Alert MISSING |
| mergeable | Counted grade 9 or 10 on head | coordinator | `gh pr merge` after `scripts/prove-pr.py` posts status `prove/pr-plus-main` success. Status failure (a FAIL or UNKNOWN proof), or exit 8 (conflict): back to fix, MISSING. A new head: back to review | 30 min | EXISTS: alert `FactoryPrReadyToMerge` at 15 min, silent on a conflict. Conflict and proof failure: MISSING |
| merged, not live | Merged, changes a host, no live reading for a scheduled host | timer, then coordinator | Part C. `Live: PASS (<sha>) <host>` on every scheduled host to completed. `Live: FAIL (<sha>) <host>` to hold with a revert or fix issue, MISSING | 90 min per host | EXISTS: `factory_state_items{state="merged_not_live"}`, alerts `FactoryStateOverLimit` (180 min), `FactoryNotLiveOnHost` |
| hold (terminal until moved) | `agent:pool-hold` plus a reason: `blocked`, `needs-owner`, `epic`, `tracking`, `question`, or an `Unparsed:` or `Held:` line | coordinator; owner for `needs-owner` | A human removes the label and adds `agent:pool-ready`, or closes with `Drop:` | 7 days; `needs-owner`, `tracking`, `epic` exempt | EXISTS: `factory_state_items{state="hold"}`. A hold on a PR is not seen: MISSING |
| archived, completed | Closed by its merge; every host read live, or no host changed | nobody | none; never reopened | none | EXISTS: `factory:verified_deliveries:count24h`, alert `FactoryNoDelivery` |
| archived, dropped | Closed as not planned with one `Drop: <reason>` line | nobody | none; never reopened | none | MISSING: no count by reason |

`Drop:` reasons, from the skills triage prompt `triage.md`: `duplicate-of #N`, `superseded-by #N`, `landed-in #N`,
`obsolete`, `no-children`, `stale`, `no-evidence`, `rounds N`. Only the coordinator closes.

Rules that hold for every state:

- A stop label blocks every job: `agent:pool-hold`, `agent:pool-parked`, `epic`, `question`, `needs-owner`, `blocked`,
  `tracking`, `duplicate`, `wontfix`.
- `agent:pool-running` is a cache that only the picker writes. A guest writes no label.
- A running or fix item past its limit goes back to ready. It is never dropped.
- When rule 7's count is at its limit, the picker starts no `implement` and no `fix`. Review still runs. Part C.

Where this differs from #1939, and from the code:

1. **Parked.** #1939 has no parked state: three grades with the last under 9 is a hold with the reason `rounds N`. The
   picker still adds `agent:pool-parked`, and the exporter has no such item state. This page follows #1939.
2. **Conflict.** #1939 sends a conflicting PR to fix. The picker gives a 9/10 PR no job at all, so a conflicting one
   has no exit but the coordinator's hand.
3. **Two grade grammars.** The picker counts a grade only inside a review claim. The exporter counts any `Grade:` line
   that names a PR commit. So one PR can be mergeable in the exporter and in review for the picker.
4. **Running limit.** The exporter counts a breach at 75 min. The picker posts `Timeout:` at 90. triage.md says a
   second timeout holds as `blocked`; the picker holds after 3 claims with no result.
5. **Closing line.** skills main orders `Done: none`. The picker on main reads only `Done: PR ...` or the deprecated
   `Done: <slot>` with `Next:`. Until #1941 lands, a `Done: none` becomes `Unparsed:` and a hold.
6. **Untriaged.** The slots file gives dev slots the kinds `implement`, `review` and `fix` only. So the `triage` job
   has no taker, and the coordinator labels by hand.

## B. Worker slot

```mermaid
stateDiagram-v2
  [*] --> free
  free --> claimed: Slot and Job comment
  claimed --> working: pane runs the guest shell
  claimed --> free: launch failed
  working --> closing: closing line, then /exit
  working --> closing: Timeout after 90 min
  closing --> free: Freed
  closing --> stuck: Stuck and Unit
  stuck --> free: worker-reset by the coordinator
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| free | No pane runs `machinectl shell lukas@<slot>`; machine `running`; `worker_work_entries` is 0; the root pane holds an idle shell | picker | The picker comments `Slot: <host>-<slot>` and `Job: <kind>` on the item | 15 min beside a ready item | EXISTS: `factory_slots{state="free"}`, alert `FactoryReadyUnclaimed` |
| claimed | The claim comment is the slot's latest; no pane runs the guest shell yet | picker | The picker runs `worker-start` in the pane through `herdr pane run`. A failed launch leaves the slot free and counts as a claim with no result | one pass (5 min) | MISSING |
| working | A pane runs `machinectl shell lukas@<slot>`; the claim has no closing line | the slot | A closing line (`Done: PR ...`, `Triage: ...`), then the picker runs `/exit` in the pane and waits 30 s. `Timeout: <slot>` at 90 min for implement and fix | 90 min; review none (MISSING) | EXISTS: `factory_slots{state="busy"}` |
| closing | Closing line seen, pane exited, `worker_work_entries` above 0, no `Freed:` or `Stuck:` after the claim | picker | `ssh deploy@<host> sudo -n systemctl start` of `worker-snapshot-<slot>@<repo>-<N>`, `worker-reset@<slot>`, `worker-reset-keep@<slot>`, `container-idle-restart-<slot>`, in that order, then `Freed: <host>-<slot>`. A unit that refuses: `Stuck: <host>-<slot>` with `Unit: <unit>` | one pass; 33 min at worst | MISSING: the exporter shows it as busy or stuck |
| stuck | A `Stuck:` line after the claim, or entries in the work dir with no live task and CPU under 0.05 cores | coordinator | The coordinator starts `worker-reset@<slot>` on the host. The picker does not retry | 30 min | EXISTS: `factory_slots{state="stuck"}`, alert `FactorySlotStuck` |

Two cases sit outside the table. A machine that is not `running` is skipped and has no state: MISSING. After an
`Unparsed:` line the picker never exits the pane, so the slot stays working until the coordinator exits it; a slot
that reviews shows as stuck in the exporter, because only running and fix items count as a live task.

## C. Delivery (a merged change until it is live)

One delivery is one merged PR on one scheduled host. Only the deploy repository is tracked, for merges since the
exporter's `--live-since`. Another repository must be pinned first (`factory_pin_behind_seconds`, alert
`FactoryPinBehind` at 3 days).

```mermaid
stateDiagram-v2
  [*] --> merged: gh pr merge, WIP under its limit
  merged --> deployed: deploy record result=ok
  merged --> staged: systemd or kernel changed
  merged --> deploy_failed: deploy record result=fail
  deploy_failed --> deployed: next timer run
  deploy_failed --> reverted: revert PR merged
  staged --> deployed: reboot
  deployed --> live: Live PASS
  deployed --> failed_live: Live FAIL
  failed_live --> reverted: revert PR merged
  failed_live --> live: fix deployed, Live PASS
  live --> [*]
  reverted --> [*]
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| merged | Merge commit on main; the host's `STATE/<host>.sha` does not contain it | timer | `deploy-<host>.timer` runs `deploy-due`: main differs from the host's sha and the gate is not red. Skipped while the host is unhealthy, unreachable or busy | next timer run; 4 days hard | EXISTS: `factory_pr_merged_timestamp_seconds`, `factory_pr_awaiting_live_timestamp_seconds`, alert `FactoryNotLiveOnHost` (4 days) |
| staged for boot | `STATE/<host>.boot` exists; record says `mode=boot` | coordinator | `deploy-<host>-reboot-pending` pages. `deploy-<host>-reboot` reboots once the host is idle. The live check stays unknown until then | 2 h after deploy | EXISTS: alert `FactoryNotLiveOnHost` (2 h) |
| deploy failed | Deploy record `result=fail`; `STATE/<host>.sha` unchanged | timer, then coordinator | The next timer run tries again. Or a revert PR (a new work item) | 2 runs (choice) | EXISTS: the deploy record and `deploy-<host>-failed`. No factory series: MISSING |
| deployed on h | Deploy record `result=ok`; `STATE/<host>.sha` contains the merge | timer, then coordinator | The PR body line `Live-check: <name>` runs after the deploy and writes pass, fail or unknown to `STATE/<host>.live`. Or the coordinator reads it as a user would and posts `Live: PASS (<sha>) <host>` or `Live: FAIL (<sha>) <host>` | 90 min; alert at 2 h | EXISTS: `factory_pr_deployed_timestamp_seconds`, alert `FactoryNotLiveOnHost` |
| live on h (done) | A `Live: PASS (<sha>) <host>` line after the newest FAIL for that host | nobody | none | none | EXISTS: `factory_pr_verified_live_timestamp_seconds`, `factory:merge_to_live_seconds:p50_24h` and `p90_24h` |
| failed live | Newest line is `Live: FAIL (<sha>) <host>` | coordinator | A revert PR, or a fix issue that names this PR, then a new `Live: PASS` | 60 min (choice) | MISSING: the exporter treats a FAIL as settled and stops counting it |
| reverted (done) | A merged PR that reverts the merge commit | nobody | none | none | MISSING |

Guards:

- **WIP on merge.** CLAUDE.md rule 7: merged host-changing PRs with no live reading count; limit 2 by day. The picker
  holds the limit for new work only: it counts the PRs in `factory_pr_awaiting_live_timestamp_seconds`, with limit 2 by
  day and 1 at night, and skips `implement` and `fix`. An exporter file older than 20 min counts as at the limit.
  Nothing checks the count at `gh pr merge`: MISSING.
- **Only a line ends a delivery.** The exit to done is the `Live:` line. Today the exporter also takes a pass in
  `STATE/<host>.live` with no line, and no code posts the line. A text-only change is settled with
  `Live: PASS (<sha>) none`.
- **Unknown is not a pass.** A missing, partial or `unknown` live check leaves the delivery in deployed (rule 6).

## D. Improvement (how the factory changes itself)

An improvement is a work item about the factory. It rides machines A and C, with one stage before and one after. The
loop is: observe, file with a number, change, read the same number again, then keep or revert.

```mermaid
stateDiagram-v2
  [*] --> observed
  observed --> filed: issue with Metric, Before, Check
  observed --> dropped: no recorded failure
  filed --> held: Blocked-by
  filed --> released: relabelled ready
  held --> released: blocker closed
  released --> delivered: machines A and C
  delivered --> read: After line, same command
  read --> kept: metric moved, check on main
  read --> reverted: metric worse or flat
  read --> observed: reading was wrong
  kept --> [*]
  reverted --> [*]
  dropped --> [*]
```

| State | Fact that defines it | Who moves it | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| observed | A finding in a reflection answer, an alert, a review comment, an owner correction or a `Live: FAIL` | reflection agent, coordinator | The coordinator files an issue. No recorded failure: `Drop: no-evidence` | 8 h, one reflection cycle | MISSING: findings filed per reflection |
| filed | Open issue labelled `factory` (label MISSING) whose body has `Metric:`, `Before:` and `Check:` lines (MISSING from `protocol.tsv`, used by habit) | coordinator | `agent:pool-ready`, or `agent:pool-hold` with `Blocked-by: #<n>` | 24 h (choice) | MISSING: `factory_improvement_state` |
| held | `agent:pool-hold` and a `Blocked-by: #<n>` line | coordinator | The blocker closes and the coordinator relabels ready. No code does this: MISSING | 7 days, then `Drop: stale` | EXISTS: `factory_state_items{state="hold"}`, not split out for improvements |
| released | `agent:pool-ready` | picker | Machine A from ready, then machine C | A and C limits | EXISTS: the A and C series |
| delivered | The PR has its `Live:` line, or changed no host | coordinator, reflection agent | An `After:` comment on the issue (MISSING from `protocol.tsv`): the same command as `Before:`, with its result | 24 h; 7 days when it needs a rare event, named in the issue | MISSING: share of improvements with an after-reading |
| kept (done) | `After:` shows the metric moved the right way and the check is on main | nobody | none | none | MISSING: days from observed to read |
| reverted (done) | `After:` shows no gain, and a revert PR merged | coordinator | none | none | MISSING |
| dropped (done) | Closed with `Drop: <reason>` | coordinator | none | none | MISSING |

Guards, each written so a test can hold it:

1. **No release without a number.** A `factory` issue gets `agent:pool-ready` only when its body has a `Metric:` line
   and a `Before:` line with a value and the command that gave it, or the sentence `no metric: <reason>`. Already in
   prose: triage.md drop rule 2 (a recorded failure and a named metric, else `no-evidence`). Not enforced: 11 of 19
   sampled improvements ran without a named metric.
2. **Not done without the after-reading.** The issue is not kept until an `After:` line gives the same command and
   its result. Already in prose: CLAUDE.md rule 8 for performance changes, rule 6 for unknown output. Not enforced:
   3 of 19 had a clear after-reading.
3. **A correction becomes a check.** `Check:` names the fixture, test or Nix check that fails before and passes after.
   Already in prose: skills `SKILL.md` and reflect.md question 4. About 14 of 19 did this.
4. **An unfiled finding is a defect.** A finding older than one reflection cycle (8 h) with no issue is itself filed
   as a defect of the loop. No rule says this yet: MISSING in reflect.md.
5. **A reading comes from the exporter.** A number in `Before:` or `After:` is a query on a series or a command anyone
   can run again, not a scratch script. Three headline numbers of the 24 Dec retro were wrong for this reason.
6. **A wrong reading reopens the loop.** A `Live: FAIL` or a corrected `After:` is a new observation with a new issue.

Who moves what: the reflection agent (skills `reflect.md`, every 8 h, read-only) observes and lists. The
coordinator files, releases, reads and closes, and acts without asking the owner. The picker and the slots do the
change like any other work item. The owner is asked only for rule 3 gates.

Sample of 19 improvements, 22 to 25 Dec, classified by hand: 8 named a metric, about 10 had a before-reading with a
number, 5 have a `Live:` line, 3 have a clear after-reading. Hold was the longest stage, 4.5 to 16 h, almost always
behind an open PR on the same file.

## E. What is enforced today and what is not

Enforced today, by code:

- Claim, close, timeout, unparsed, three claims with no result, reap and free: the picker, with its check
  `checks.x86_64-linux.factory-pick`.
- A grade counts only from a slot that did not write the diff (picker).
- The WIP limit on new `implement` and `fix` work (picker).
- Proof of the PR merged with main, as status `prove/pr-plus-main` (`scripts/prove-pr.py`).
- Deploy, staged boot, deploy record and live check per host (`deploy-due`).
- Counts, age, breaches and dwell time for ready, running, review, fix, mergeable, merged_not_live and hold (exporter).
- Alerts for review, merged_not_live, ready beside a free slot, a stuck slot, no delivery and a ready PR.

Not enforced. Each row is one future issue. The first three give the most enforcement for the least code.

| # | Title | The check or series that makes it true | Size | Metric it moves |
| --- | --- | --- | --- | --- |
| 1 | Alert on every state past its limit | `FactoryStateOverLimit` covers ready, running, fix, mergeable and hold as well, each at twice its limit; a rule test per state | xs | `factory_state_breaches_total` with no alert goes to 0 |
| 2 | A factory issue names its metric before release | The picker gives no `implement` job to an issue labelled `factory` without `Metric:` and `Before:` lines or `no metric: <reason>`; fixture in `scripts/test-factory-pick.py`; label and lines added to `protocol.tsv` | s | share of improvements with a before-reading (about 10 of 19) |
| 3 | One transitions table as data | A TSV of state, event, next state, writer and limit; `scripts/test-factory-pick.py` has one case per row and fails on a row with none; the exporter's `LIMITS` are read from it | m | states with no tested exit goes to 0 |
| 4 | A conflicting or proof-failed 9/10 PR gets a fix job | Picker: a PR GitHub calls `CONFLICTING`, or with status `prove/pr-plus-main` failure, is a `fix` job; fixture | s | `factory:done_to_merge_seconds:p90_24h` (9 to 16 h when conflicted) |
| 5 | `factory_item_state` with every state | One series per item with state and time in state; adds untriaged, hold on a PR, conflicted and dropped by reason; `parked` removed | s | items in no state goes to 0 |
| 6 | `factory_improvement_state` | Exporter: per `factory` issue, its state in part D and time in it, read from the label and the `Metric:`, `Before:`, `After:` lines | m | share with an after-reading (3 of 19); days from observed to read |
| 7 | One grade grammar | The exporter counts a grade by the picker's rule, or both read one shared function; one fixture run through both tests | s | PRs mergeable in the exporter and in review for the picker goes to 0 |
| 8 | A `Live: FAIL` stays counted until it is answered | Exporter: a FAIL keeps the PR awaiting live until a later PASS or a merged revert | s | `factory_state_items{state="merged_not_live"}` is honest |
| 9 | The WIP count is checked at merge | `scripts/prove-pr.py` prints the awaiting-live count and posts failure at the limit | s | merges made over the rule 7 limit goes to 0 |
| 10 | A hold is released when its blocker closes | Picker: `agent:pool-hold` with only `Blocked-by: #<n>` lines, all closed, becomes `agent:pool-ready`; fixture | s | hold dwell (4.5 to 16 h in the sample) |
| 11 | A review claim times out | Picker: `review` joins the 90 min timeout; fixture | xs | `factory_slots{state="stuck"}` |
| 12 | Triage has a taker, or the job goes | Add `triage` to a slot's kinds, or delete the job and the state | xs | untriaged age |
| 13 | Rounds exhausted is a hold, not parked | Picker writes `agent:pool-hold` and `Held: rounds 3`; `agent:pool-parked` deleted | xs | one fewer label |
| 14 | The reflection asks for what is owed | skills `reflect.md`: list merged PRs with no `Live:` line, `factory` issues with no `After:` line, and findings older than 8 h with no issue | xs | findings filed per reflection |
| 15 | The slot shows claimed and closing | Exporter: `factory_slots` gains the states claimed and closing from the claim and `Freed:` lines | s | false `FactorySlotStuck` pages |
