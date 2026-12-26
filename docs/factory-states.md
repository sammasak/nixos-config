# Factory state machines

Four machines describe the dark factory: a work item, a worker slot, a delivery, and an improvement to the factory
itself. Part F adds a fifth, the driver pane, and Part G counts what fits none of them (#2098). Nothing here is a new engine. A state is a fact you can read from GitHub or a host. No new state is stored.
The one store that exists is the exporter's `deployed.json`: since-times, breach marks, dwell and breach counters.
Losing it resets `factory_state_breaches_total` and dwell. The picker (`pkgs/factory-pick/factory_pick.py`) keeps
nothing. The picker, the exporter (`pkgs/factory-outcomes/factory_outcomes.py`), the deploy timer
(`pkgs/deploy-due/deploy_due.py`) and the coordinator move items. This page says what each must do and marks what
the code does not do yet.

Read at nixos-config `afd83877` and skills `5232cad`. Every name is in the code at those commits, or is marked
**MISSING**. Part E lists each gap as one future issue. The plan this follows is #1939. The unassigned and skew
series and their alerts came later, with #2054; the pool branch with no PR and its alert with #2091.

Words: *picker* is `factory-pick.timer` on lenovo, every five minutes. *Slot* is a dev guest (`dev1`, `dev2`) on a
host with no power window or with its window lifted; asus is left out, msi counts today. *Coordinator* is the
interactive session. *Timer* is `deploy-<host>.timer`. A limit marked *choice* is a number picked here, not a
measurement.

**How to read a table.** Read the rows from the top. The first fact that fits is the state. So every item, slot and
delivery is in exactly one state.

## A. Work item (an issue with its PR)

The picker links a PR to issue N by `Closes`, `Fixes`, `Resolves` or `Refs #N` in its body, or by its head
`pool/<repo>-<N>`, when the issue is open. The exporter links only by GitHub's own closing reference.

```mermaid
stateDiagram-v2
  [*] --> untriaged: issue opened
  [*] --> unlinked: PR opened with no issue
  unlinked --> review: issue linked in the body
  untriaged --> ready: Triage ready
  untriaged --> hold: any other Triage class
  untriaged --> review: PR opened by hand with Closes
  ready --> running: Slot and Job implement
  running --> review: Done PR
  running --> ready: Timeout at 90 min, or slot emptied with no closing line
  running --> hold: Unparsed, or 3 claims with no result
  review --> mergeable: grade 9 or 10 on head
  review --> fix: grade under 9 on head
  review --> hold: third grade, newest on head under 9
  review --> merged_not_live: prose or pin PR merged under rule 2
  review --> untriaged: PR closed unmerged
  fix --> review: new head
  mergeable --> fix: conflict, red check or failed proof
  mergeable --> review: new head that is not one merge of main
  mergeable --> merged_not_live: gh pr merge, deploy repo
  mergeable --> completed: gh pr merge, other repo
  merged_not_live --> completed: reading on every scheduled host, or Live PASS none
  hold --> ready: reason gone
  hold --> dropped: Drop line
  completed --> [*]
  dropped --> [*]
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| dropped (archived) | Issue closed as not planned, or PR closed unmerged, with one `Drop: <reason>` line | nobody | none; never reopened | none | MISSING: no count by reason |
| merged_not_live | PR merged in the deploy repo, a file of it one a host's closure can read (not docs, tests, check modules or allow files, #2026); a scheduled host has no reading; the newest `Live:` line is not `none` | timer, then coordinator | Part C. A reading on every scheduled host. A text-only PR: `Live: PASS (<sha>) none`. `Live: FAIL` keeps it here until a later PASS or a merged revert; today the exporter drops it at FAIL: MISSING | 90 min from merge | EXISTS: `factory_state_items{state="merged_not_live"}`, alerts `FactoryStateOverLimit` (about 195 min), `FactoryNotLiveOnHost` |
| completed (archived) | Closed by its merge, and not the row above | nobody | none; never reopened | none | EXISTS for the deploy repo only: `factory:verified_deliveries:count24h`, alert `FactoryNoDelivery`. Other repos: MISSING |
| hold | Open, with a stop label on the issue or its PR. Reason: the class label, an `Unparsed:` or `Held:` line, or a `Blocked-by: #<n>` line. A hold with none of these is a defect | coordinator | `Unparsed:` ends only with a valid closing line after the claim; a relabel is undone on the next pass. `Held:` and the rest: remove the stop label, add `agent:pool-ready`. `duplicate`, `wontfix`: the coordinator closes with `Drop:` | 7 days; `needs-owner` 24 h (choice); `duplicate`, `wontfix` 24 h (choice); `epic`, `tracking` none | EXISTS: `factory_state_items{state="hold"}` for `agent:pool-hold` on the issue. Another stop label alone, a label on a PR, a hold with no reason, `needs-owner` over its limit: MISSING |
| unlinked | Open PR by the owner account that links no open issue | coordinator | A linking word in the body, or a hand review under rule 2. The picker gives it no job | 15 min (choice) | EXISTS in part: the exporter counts it as item `repo!N`. No alert: MISSING |
| mergeable | Counted grade 9 or 10 on the head; GitHub says `MERGEABLE`; no failed check and no `prove/pr-plus-main` failure on the head. Rule 2 also lets a grade survive one merge of main; no code reads that: MISSING | coordinator | `gh pr merge` after `scripts/prove-pr.py`. A new head: back to review | 30 min | EXISTS: alert `FactoryPrReadyToMerge` at 15 min; `factory_state_unassigned_items{state="mergeable"}` equals the count, as no slot merges. The exporter ignores checks and the proof: MISSING |
| fix | Newest counted grade on the head under 9. Or 9 and up with `CONFLICTING`, a failed check, or a proof failure while main is green | the fixing slot. For the second sentence the picker gives no job, so the coordinator: MISSING | A new head closed by `Done: PR #<n> (head <sha>)`, to review. A third counted grade on any head, newest under 9: the next pass adds `agent:pool-parked`, a hold | 60 min; `Timeout:` at 90 | EXISTS: `factory_state_oldest_seconds{state="fix"}`, `factory_state_unassigned_items{state="fix"}`, alert `FactoryStateUnassigned` (60 min beside a free fix slot). Over-limit alert MISSING |
| review | Open linked PR, no counted grade on its head | picker, then the reviewing slot | `Grade: N/10 (head <sha>)` inside a `Job: review` claim by a slot that never implemented or fixed it. A prose-only or pin PR merges with no grade (rule 2). Closed unmerged: the issue reads by its labels again | 45 min | EXISTS: alert `FactoryStateOverLimit` at about 105 min; `factory_state_unassigned_items{state="review"}`, alert `FactoryStateUnassigned` (45 min beside a free review slot). A review claim has no timeout: MISSING, #1941 |
| running | `agent:pool-running`, no open linked PR | the claimed slot, then the picker | `Done: PR #<n> (head <40 hex>)` to review; the picker removes the label. `Timeout: <slot>` at 90 min, or a slot emptied with no closing line: back to ready. `Unparsed: <slot>`, or `Held: N claims ended with no result` after 3: hold. `Done: none` is `Unparsed:` until #1941 | 75 min (xs 45, m 120); picker acts at 90 | EXISTS: `factory_state_oldest_seconds{state="running"}`, `factory_state_breaches_total`. A pushed `pool/` branch ahead of main with no PR (any state) at its tip: `factory_pool_branches_without_pr`, `factory_pool_branch_without_pr_oldest_seconds`, alert `FactoryBranchWithoutPr` (30 min); the coordinator opens the PR. Over-limit alert MISSING |
| ready | `agent:pool-ready` | picker | `Slot: <host>-<slot>` with `Job: implement`; the picker swaps the label to running | 15 min | EXISTS: `factory_state_items{state="ready"}`, `factory_state_unassigned_items{state="ready"}`, alerts `FactoryReadyUnclaimed`, `FactoryStateUnassigned` (15 min beside a free implement slot) |
| untriaged | Open issue, none of the above: no pool label, no stop label, no open linked PR | picker (job `triage`); the coordinator today | `Triage: <class>`: `ready` adds `agent:pool-ready`; `blocked`, `needs-owner`, `epic`, `tracking`, `question` add `agent:pool-hold` and the class; `duplicate`, `wontfix` add that label. All but `ready` are a hold | 60 min (choice) | EXISTS in part: `factory_issues{state="unlabelled"}`, which also counts issues with an open PR. Age, limit and alert: MISSING |

Who makes each move. *slots* means a picker slot does it, many at once. *single* means one actor does it, one item
at a time. Merge, deploy and the live reading are single: the picker gives no slot a job for them.

| State | Event | Next | Owner | Workers |
| --- | --- | --- | --- | --- |
| unlinked | issue linked in the body | review | coordinator | single: coordinator |
| untriaged | Triage ready | ready | picker (job `triage`); the coordinator today | single: coordinator (no slot takes `triage`) |
| untriaged | any other Triage class | hold | picker (job `triage`); the coordinator today | single: coordinator (no slot takes `triage`) |
| untriaged | PR opened by hand with Closes | review | coordinator | single: coordinator |
| ready | Slot and Job implement | running | picker | slots |
| running | Done PR | review | the claimed slot, then the picker | slots |
| running | Timeout at 90 min, or slot emptied with no closing line | ready | picker | single: picker |
| running | Unparsed, or 3 claims with no result | hold | picker | single: picker |
| review | grade 9 or 10 on head | mergeable | the reviewing slot | slots |
| review | grade under 9 on head | fix | the reviewing slot | slots |
| review | third grade, newest on head under 9 | hold | the reviewing slot, then the picker | slots |
| review | prose or pin PR merged under rule 2 | merged_not_live | coordinator | single: coordinator |
| review | PR closed unmerged | untriaged | coordinator | single: coordinator |
| fix | new head | review | the fixing slot | slots |
| mergeable | conflict, red check or failed proof | fix | coordinator | single: coordinator |
| mergeable | new head that is not one merge of main | review | coordinator | single: coordinator |
| mergeable | gh pr merge, deploy repo | merged_not_live | coordinator | single: coordinator |
| mergeable | gh pr merge, other repo | completed | coordinator | single: coordinator |
| merged_not_live | reading on every scheduled host, or Live PASS none | completed | timer, then coordinator | single: timer, then coordinator |
| hold | reason gone | ready | coordinator | single: coordinator |
| hold | Drop line | dropped | coordinator | single: coordinator |

**Assigned.** An item is assigned while a `worker_task_info` names its number: a slot's checkout on branch
`pool/<repo>-<N>`. The exporter counts the rest per state as `factory_state_unassigned_items`, with the oldest one's
age in `factory_state_unassigned_oldest_seconds`; with Prometheus unread it writes neither. The map's card reads
"Assigned n of m". Merge, deploy and the live reading are never assigned, so mergeable and merged_not_live read 0 of
m by design. `FactoryStateUnassigned` fires only for ready, review and fix, and only while
`factory_free_slots{kind}` shows a free slot of that state's kind.

`Drop:` reasons, from the skills triage prompt `triage.md`: `duplicate-of #N`, `superseded-by #N`, `landed-in #N`,
`obsolete`, `no-children`, `stale`, `no-evidence`, `rounds N`. Only the coordinator closes.

Rules that hold for every state:

- A stop label blocks every job: `agent:pool-hold`, `agent:pool-parked`, `epic`, `question`, `needs-owner`, `blocked`,
  `tracking`, `duplicate`, `wontfix`.
- `agent:pool-running` is a cache that only the picker writes. A guest writes no label.
- A running item past 90 min goes back to ready. A fix claim past 90 min gets no label; the PR is a `fix` job again on
  a later pass. Both count toward the 3-claim hold. Neither is dropped.
- A claim times out only when the picker can read the slot's host. A claim on a host that is off waits with no limit.
- A `needs-owner` hold is not a question for the owner. At 24 h the coordinator decides it (relabel or `Drop:`), or
  records a rule 3 gate with the exact command and leaves the label.
- When rule 7's count is at its limit, the picker starts no `implement` and no `fix`. Review still runs. Part C.
- **Main red.** The fact: `/var/lib/scheduled-gate/state.json` on acer says `fail` on main's head. Owner: coordinator.
  Limit 60 min (choice). Alert `FlakeCheckRed` EXISTS. While it holds no deploy starts, and a failed proof is main's
  fault, not the PR's, so it is not a fix.

Where this differs from #1939, and from the code:

1. **Parked.** #1939 has no parked state: three grades with the newest under 9 is a hold with the reason `rounds N`.
   The picker still adds `agent:pool-parked` to the PR. It counts grades on every head, so 9, 9, 8 on three heads
   parks too. The exporter lists `parked` for issues only, so its series stays 0.
2. **Conflict.** #1939 sends a conflicting PR to fix. The picker gives a 9/10 PR no job at all, so a conflicting one
   has no exit but the coordinator's hand. `FactoryPrReadyToMerge` is silent on `CONFLICTING` and `UNKNOWN`, and when
   the repo carries `agent:pool-pause` (a label that exists in no repo) or its issues were not read whole.
3. **Two grade grammars.** The picker counts a grade only inside a review claim. The exporter counts any `Grade:` line
   that names a PR commit. So one PR can be mergeable in the exporter and in review for the picker.
4. **Two link rules.** `Refs #N` and the branch name link for the picker only. In the exporter such a PR is its own
   item `repo!N`. The exporter also skips a draft PR; the picker does not.
5. **Running limit.** The exporter counts a breach at 75 min. The picker posts `Timeout:` at 90. triage.md says a
   second timeout holds as `blocked`; the picker holds after 3 claims with no result, and that hold leaves
   `agent:pool-running` on the issue.
6. **Closing line.** skills main orders `Done: none`. The picker on main reads only `Done: PR ...` or the deprecated
   `Done: <slot>` with `Next:`. Until #1941 lands, a `Done: none` becomes `Unparsed:` and a hold.
7. **Untriaged.** The slots file gives dev slots the kinds `implement`, `review` and `fix` only. So the `triage` job
   has no taker, and the coordinator labels by hand.
8. **Other repos.** A skills or herman item is completed at merge. Its pin PR in the deploy repo is a new item. Only
   `factory_pin_behind_seconds` (alert `FactoryPinBehind`, 3 days) ties the two.

## B. Worker slot

```mermaid
stateDiagram-v2
  [*] --> free
  free --> working: Slot and Job comment, worker-start in the same pass
  free --> off: host off or machine stopped
  off --> free: host read again
  working --> exiting: closing line or Timeout
  working --> dead: pane gone with no closing line
  exiting --> closing: pane exited, work dir not empty
  exiting --> free: pane exited, work dir empty
  dead --> closing: Timeout at 90 min, implement and fix only
  closing --> free: Freed
  closing --> stuck: Stuck and Unit
  stuck --> free: worker-reset by the coordinator
```

"Closed" below means the slot's latest claim has a closing line (`Done: PR ...`, `Triage: ...`) or a `Timeout:`.

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| off | The picker cannot read the host, or the machine is not `running` | power window, else coordinator | The host is read again. The picker gives it no job and times out no claim on it | none in a power window; else 15 min (choice) | MISSING |
| exiting | A pane runs `machinectl shell lukas@<slot>`; the claim is closed | picker | The picker runs `/exit` in the pane on every pass and waits 30 s. A pane that will not exit (a dialog is open) stays here | 15 min (choice), then coordinator | MISSING |
| working | A pane runs the guest shell; the claim is not closed | the slot | A closing line, or `Timeout: <slot>` at 90 min for implement and fix. After `Unparsed:` the picker never exits the pane; the coordinator does | 90 min; review and `Unparsed:` none (MISSING, #1941) | EXISTS: `factory_slots{state="busy"}` |
| stuck | No pane; `worker_work_entries` above 0; a `Stuck:` line after the latest claim | coordinator | The coordinator starts `worker-reset@<slot>` on the host. The picker does not retry | 30 min | EXISTS, by another fact: see below |
| closing | No pane; entries above 0; the claim is closed; no `Freed:` or `Stuck:` after it | picker | `ssh deploy@<host> sudo -n systemctl start` of `worker-snapshot-<slot>@<repo>-<N>`, `worker-reset@<slot>`, `worker-reset-keep@<slot>`, `container-idle-restart-<slot>`, in that order, then `Freed: <host>-<slot>`. A unit that refuses: `Stuck: <host>-<slot>` with `Unit: <unit>` | one pass; 33 min at worst | MISSING |
| dead | No pane; entries above 0; the latest claim is not closed | picker at the timeout | `Timeout:` at 90 min for implement and fix, then closing. A dead review claim has no exit; the item gets a new review job but the slot stays here | 90 min; review none (MISSING, #1941) | MISSING |
| free | None of the above: no pane, entries 0, machine `running`, the root pane holds an idle shell | picker | The picker comments `Slot: <host>-<slot>` and `Job: <kind>`, then runs `worker-start` in the pane. A failed launch leaves it free and counts as a claim with no result | 15 min beside a ready item | EXISTS: `factory_slots{state="free"}`, `factory_free_slots{kind}`, alerts `FactoryReadyUnclaimed`, `FactoryStateUnassigned` |

| State | Event | Next | Owner | Workers |
| --- | --- | --- | --- | --- |
| free | Slot and Job comment, worker-start in the same pass | working | picker | single: picker |
| free | host off or machine stopped | off | power window, else coordinator | single: coordinator |
| off | host read again | free | picker | single: picker |
| working | closing line or Timeout | exiting | the slot; the picker for Timeout | slots |
| working | pane gone with no closing line | dead | the slot | slots |
| exiting | pane exited, work dir not empty | closing | picker | single: picker |
| exiting | pane exited, work dir empty | free | picker | single: picker |
| dead | Timeout at 90 min, implement and fix only | closing | picker | single: picker |
| closing | Freed | free | picker | single: picker |
| closing | Stuck and Unit | stuck | picker | single: picker |
| stuck | worker-reset by the coordinator | free | coordinator | single: coordinator |

All slot hosts should run the same deployed sha. `factory_slot_host_deployed_info{host,sha}` names each slot host's
deploy record; `FactoryFleetSkew` fires when they name different shas for 90 min.

The exporter has three slot states and reads no `Stuck:` line. Free is 0 entries and no live task. Busy is a live task
(an item in running or fix), 15 min of CPU at 0.05 cores or more, or a guest process with the heavy-work lock open
(`worker_heavy_lock_open`: it waits for the lock or holds it, #2073; the picker reads the same series and does not
reset such a slot). Stuck is the rest, and `FactorySlotStuck` pages
on it. So a slot that reviews, or an implement slot whose PR is already open, shows as stuck when its CPU is flat.
And a slot with a `Stuck:` line and a busy guest shows as busy.

## C. Delivery (a merged change until it is live)

One delivery is one merged PR on one scheduled host its files reach. Only the deploy repository is tracked, for
merges after the exporter's `--await-since` (#2042's merge, #2073). A merged PR counts until a line settles it, on
every scheduled host, or when each of its files is hostless or under `hosts/<dir>/` on the hosts of those dirs alone
(a `hosts/<dir>/ssh_known_hosts` reaches every host: each closure reads them all). It does not count on a host
whose first deploy containing the merge kept the toplevel drvPath of the deploy just before it, both recorded in
`/var/lib/deploy/<host>.top` by `deploy-due --record`, unless it may change the deploy wrapper (`flake.nix`,
`flake.lock`, `flake-modules/deploy.nix`, the deploy-rs patch); an unknown drvPath keeps it counted.

**lenovo is not a scheduled host.** It is the deployer: no timer, deployed by hand. The picker, the exporter and the
deploy units all run there. So a merged change to the factory itself has no delivery state on the host it runs on,
and an improvement can read as delivered while the old picker still runs. MISSING.

```mermaid
stateDiagram-v2
  [*] --> merged: gh pr merge
  merged --> deployed: deploy record result=ok, mode=switch
  merged --> staged: deploy record result=ok, mode=boot
  merged --> deploy_failed: deploy record result=fail
  deploy_failed --> deployed: next timer run
  deploy_failed --> staged: next timer run, boot mode
  deploy_failed --> reverted: revert PR merged
  staged --> deployed: reboot
  deployed --> live: reading passes
  deployed --> failed_live: Live FAIL
  deployed --> reverted: no reading in the limit, revert PR merged
  failed_live --> reverted: revert PR merged
  failed_live --> live: fix deployed, Live PASS
  live --> [*]
  reverted --> [*]
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| reverted (done) | A merged PR whose body has GitHub's own line `Reverts sammasak/<repo>#<N>` | nobody | none. The revert PR is a new delivery | none | MISSING: nothing reads the line |
| live (done) | `Live: PASS (<sha>) <host>` after the newest FAIL for that host, or a pass of the PR's own `Live-check:` in `STATE/<host>.live` | nobody | none | none | EXISTS: `factory_pr_verified_live_timestamp_seconds`, `factory:merge_to_live_seconds:p50_24h` and `p90_24h` |
| failed_live | Newest line for the host is `Live: FAIL (<sha>) <host>` | coordinator | A revert PR, or a fix issue that names this PR, then a new `Live: PASS` | 60 min (choice) | MISSING: the exporter treats a FAIL as settled and stops counting it |
| staged | `STATE/<host>.boot` exists | coordinator | A reboot. `deploy-<host>-reboot` does it only for a host with no power window, once idle. msi, asus and black-pi boot it at their next wake. `deploy-<host>-reboot-pending` pages. The live check wrote `unknown` and never runs again, so after the boot only a hand `Live: PASS` line ends the delivery: MISSING | 2 h after deploy | EXISTS: alert `FactoryNotLiveOnHost` (2 h) |
| deployed | `STATE/<host>.sha` contains the merge; no `.boot` file | timer, then coordinator | The PR body line `Live-check: <name>` runs in the deploy and writes pass, fail or unknown to `STATE/<host>.live`. Or the coordinator reads it as a user would and posts the `Live:` line. A reading that needs a rare event: the coordinator causes the event, or reverts. Waiting is not an exit | 90 min from merge; alert at 2 h after deploy | EXISTS: `factory_pr_deployed_timestamp_seconds`, alert `FactoryNotLiveOnHost` |
| deploy_failed | The host's newest deploy record says `result=fail` | timer, then coordinator | The next timer run tries again. Or a revert PR | 2 runs (choice) | EXISTS: the deploy record and `deploy-<host>-failed`. No factory series: MISSING |
| merged | None of the above: merge commit on main, not in `STATE/<host>.sha` | timer; coordinator when main is red | `deploy-<host>.timer` runs `deploy-due`. It skips while the host is unreachable or unhealthy, the builder window is shut, main is red on the gate, or (every host but acer) `deploy-acer-swift.service` is failed | 90 min from merge; alert at 4 days | EXISTS: `factory_pr_merged_timestamp_seconds`, `factory_pr_awaiting_live_timestamp_seconds`, alert `FactoryNotLiveOnHost` (4 days) |

| State | Event | Next | Owner | Workers |
| --- | --- | --- | --- | --- |
| merged | deploy record result=ok, mode=switch | deployed | timer; coordinator when main is red | single: timer, then coordinator |
| merged | deploy record result=ok, mode=boot | staged | timer; coordinator when main is red | single: timer, then coordinator |
| merged | deploy record result=fail | deploy_failed | timer; coordinator when main is red | single: timer, then coordinator |
| deploy_failed | next timer run | deployed | timer, then coordinator | single: timer, then coordinator |
| deploy_failed | next timer run, boot mode | staged | timer, then coordinator | single: timer, then coordinator |
| deploy_failed | revert PR merged | reverted | coordinator | single: coordinator |
| staged | reboot | deployed | coordinator; `deploy-<host>-reboot` on a host with no power window | single: timer, then coordinator |
| deployed | reading passes | live | timer, then coordinator | single: timer, then coordinator |
| deployed | Live FAIL | failed_live | timer, then coordinator | single: timer, then coordinator |
| deployed | no reading in the limit, revert PR merged | reverted | coordinator | single: coordinator |
| failed_live | revert PR merged | reverted | coordinator | single: coordinator |
| failed_live | fix deployed, Live PASS | live | coordinator | single: coordinator |

Guards:

- **One limit.** A delivery has 90 min from merge to its reading: the exporter's `merged_not_live` limit, and what
  rule 7 counts. A daily timer cannot meet it, so the coordinator starts `deploy-<host>.service` after a merge. The
  4 day alert is the last net, not the limit.
- **WIP on merge.** CLAUDE.md rule 7: merged PRs with no live reading count; limit 2 by day. The picker holds the limit
  for new work only: it counts the PRs in `factory_pr_awaiting_live_timestamp_seconds`, with limit 2 by day and 1 at
  night, and skips `implement` and `fix`. An exporter file older than 20 min counts as at the limit. Nothing checks
  the count at `gh pr merge`: MISSING.
- **Two readings end a delivery.** The `Live: PASS` line, or a pass of the PR's own `Live-check:` in
  `STATE/<host>.live`. No code posts the line. A text-only change is settled with `Live: PASS (<sha>) none`.
- **Unknown is not a pass.** A missing, partial or `unknown` live check leaves the delivery in deployed (rule 6).
- **The proof starts by itself, and is not required.** When a herman or nixos-config head holds a counted grade of 9 or
  more, the picker runs `scripts/prove-pr.py` from a fresh clone of main in the idle Herdr workspace `prove` on acer
  (`--prove`), then posts `Prove: <host> (head <sha>)` on the PR; one proof per head, so a proof that ends with no
  verdict (a conflict, a failed fetch) is the coordinator's to rerun. prove-pr.py posts status `prove/pr-plus-main`
  on the head. The ruleset on main requires no status, and the picker and exporter do not read it: MISSING.

## D. Improvement (how the factory changes itself)

An improvement is an issue labelled `factory` (label MISSING). It rides machines A and C, with one stage before and
one after. The loop: file with a number, change, read the same number again, then keep or revert. A finding that is
not an issue is in no state; it does not exist for this machine. GitHub closes the issue at merge. This machine
reads on: an improvement is done only at kept, reverted or dropped.

The issue carries four lines (all MISSING from `protocol.tsv`, used by habit today):

- `Metric: <series or count>`. `Before: <value>, <command>`. `Check: <path of a test or check file>`.
- `After: <value>, <same command>, keep` or `After: <value>, <same command>, revert`, as a comment.

```mermaid
stateDiagram-v2
  [*] --> filed: issue with Metric, Before, Check
  filed --> held: stop label
  filed --> released: agent pool-ready
  filed --> dropped: Drop line
  held --> released: reason gone
  held --> dropped: Drop line
  released --> held: machine A ends in hold
  released --> delivered: machines A and C done
  delivered --> kept: After keep, check on main
  delivered --> reverting: After revert
  reverting --> reverted: revert PR merged
  kept --> [*]
  reverted --> [*]
  dropped --> [*]
```

| State | Fact that defines it | Who moves it | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| dropped (done) | Closed as not planned with `Drop: <reason>` | nobody | none | none | MISSING |
| reverted (done) | A merged PR with `Reverts sammasak/<repo>#<N>` naming the improvement's PR | nobody | none. A new try is a new issue | none | MISSING |
| reverting | Newest `After:` line ends in `revert` | coordinator | The revert PR merges | 24 h (choice) | MISSING |
| kept (done) | Newest `After:` line ends in `keep`, and the `Check:` path exists on main | nobody | none | none | MISSING: days from filed to kept |
| delivered | Its PR is merged and machine A reads completed. For a skills or herman issue: its pin PR is completed | coordinator, reflection agent | An `After:` comment. No reading at the limit is a breach for the coordinator: read it, cause the event, or revert | 24 h; 7 days when it needs a rare event, named in the issue | MISSING: share of improvements with an after-reading; no alert |
| held | Open, with a stop label | coordinator | The reason goes and the coordinator relabels ready. A rule 3 gate stays here as `needs-owner`, with the exact command recorded. No code releases a hold: MISSING | A's hold limits | EXISTS: `factory_state_items{state="hold"}`, not split out for improvements |
| released | Open, `agent:pool-ready` or any later state of machine A | picker | Machine A, then machine C | A and C limits | EXISTS: the A and C series |
| filed | Open, none of the above. The body has `Metric:`, `Before:` and `Check:` | coordinator | `agent:pool-ready`, a stop label, or `Drop: no-evidence` | 24 h (choice) | MISSING: `factory_improvement_state` |

| State | Event | Next | Owner | Workers |
| --- | --- | --- | --- | --- |
| filed | stop label | held | coordinator | single: coordinator |
| filed | agent pool-ready | released | coordinator | single: coordinator |
| filed | Drop line | dropped | coordinator | single: coordinator |
| held | reason gone | released | coordinator | single: coordinator |
| held | Drop line | dropped | coordinator | single: coordinator |
| released | machine A ends in hold | held | picker | slots (machine A) |
| released | machines A and C done | delivered | picker, then machine C | slots, then single: timer, then coordinator |
| delivered | After keep, check on main | kept | coordinator, reflection agent | single: coordinator |
| delivered | After revert | reverting | coordinator, reflection agent | single: coordinator |
| reverting | revert PR merged | reverted | coordinator | single: coordinator |

Guards, each written so a test can hold it:

1. **No release without a number.** A `factory` issue gets a job only when its body has `Metric:`, `Before:` with a
   value and its command, and `Check:`. There is no escape sentence. A change with no series still has a count: lines,
   labels, pages. Already in prose: triage.md drop rule 2. Not enforced: 11 of 19 sampled improvements ran without a
   named metric.
2. **Not done without the after-reading.** No `After:` line, not kept. Already in prose: CLAUDE.md rule 8 for
   performance changes, rule 6 for unknown output. Not enforced: 3 of 19 had a clear after-reading.
3. **A correction becomes a check.** `Check:` names the file of the fixture, test or Nix check that fails before and
   passes after. Kept reads it: the path exists on main. Already in prose: skills `SKILL.md` and reflect.md
   question 4. About 14 of 19 did this. Nothing enforces it: MISSING.
4. **A finding is an issue.** The coordinator files each finding of a reflection answer in the same turn. A finding
   left in an answer is lost, and nothing can count it. The reflection lists what is owed instead: see Part E.
5. **A reading comes from the exporter.** A number in `Before:` or `After:` is a query on a series or a command anyone
   can run again, not a scratch script. Three headline numbers of the 24 Dec retro were wrong for this reason.
6. **A wrong reading reopens the loop.** A `Live: FAIL` or a corrected `After:` is a new issue.

Who moves what: the reflection agent (skills `reflect.md`, every 8 h, read-only) lists. The coordinator files,
releases, reads and closes, and acts without asking the owner. The picker and the slots do the change like any other
work item. The owner is asked only for rule 3 gates.

Sample of 19 improvements, 22 to 25 Dec, classified by hand: 8 named a metric, about 10 had a before-reading with a
number, 5 have a `Live:` line, 3 have a clear after-reading. Hold was the longest stage, 4.5 to 16 h, almost always
behind an open PR on the same file.

## E. What is enforced today and what is not

Enforced today, by code:

- Claim, close, timeout, unparsed, three claims with no result, reap and free: the picker, with its check
  `checks.x86_64-linux.factory-pick`.
- A grade counts only from a slot that did not write the diff (picker).
- The WIP limit on new `implement` and `fix` work (picker).
- Deploy, staged boot, deploy record and live check per scheduled host (`deploy-due`).
- Counts, age, breaches and dwell time for ready, running, review, fix, mergeable, merged_not_live and hold (exporter).
- Alerts for review, merged_not_live, ready beside a free slot, a stuck slot, no delivery, a ready PR and main red.
- Unassigned items per state (exporter), with an alert for ready, review and fix beside a free slot of their kind;
  an alert when slot hosts' deploy records name different shas.
- Pool branches ahead of main with no PR (exporter), with an alert past 30 min.

Not enforced. Each row is one future issue. The first three give the most enforcement for the least code.

| # | Title | The check or series that makes it true | Size | Metric it moves |
| --- | --- | --- | --- | --- |
| 1 | Alert on every state past its limit | `FactoryStateOverLimit` covers ready, running, fix, mergeable and hold as well, each at twice its limit; `needs-owner` leaves the exempt set with a 24 h limit; a rule test per state | xs | `factory_state_breaches_total` with no alert goes to 0 |
| 2 | A factory issue names its metric and check before release | The picker gives no `implement` job to an issue labelled `factory` without `Metric:`, `Before:` and `Check:` lines; no escape; fixture in `scripts/test-factory-pick.py`; label and lines added to `protocol.tsv` | s | share of improvements with a before-reading (about 10 of 19) |
| 3 | One transitions table as data | A TSV of state, event, next state, writer and limit; `scripts/test-factory-pick.py` has one case per row and fails on a row with none; the exporter's `LIMITS` are read from it | m | states with no tested exit goes to 0 |
| 4 | A conflicting or red 9/10 PR gets a fix job | Picker: a PR GitHub calls `CONFLICTING`, with a failed check, or with a `prove/pr-plus-main` failure not marked main-red, is a `fix` job; `prove-pr.py` marks a main-red failure in its description; fixtures | s | `factory:done_to_merge_seconds:p90_24h` (9 to 16 h when conflicted) |
| 5 | `factory_item_state` with every state | One series per item with state and time in state, by the facts of table A: adds untriaged with its age, hold on a PR, hold with no reason, unlinked, conflicted and dropped by reason; a FAIL stays counted; `parked` removed | s | open items in no state goes to 0 |
| 6 | `factory_improvement_state` | Exporter: per `factory` issue, its state in part D and time in it, read from the label, the `Metric:`, `Before:`, `Check:`, `After:` lines and the `Reverts` line; one alert on delivered past its limit | m | share with an after-reading (3 of 19); days from filed to kept |
| 7 | One grade grammar, one link rule | The exporter counts a grade and links a PR by the picker's rules, or both read one shared function; one fixture run through both tests | s | PRs mergeable in the exporter and in review for the picker goes to 0 |
| 8 | A `Live: FAIL` stays counted until it is answered | Exporter: a FAIL keeps the PR awaiting live until a later PASS or a merged PR with the `Reverts` line | s | `factory_state_items{state="merged_not_live"}` counts failed deliveries |
| 9 | The proof is required, and it checks the WIP count | `scripts/prove-pr.py` posts failure at the rule 7 limit; the ruleset on main requires status `prove/pr-plus-main` (logged on #1195) | s | merges with no proof, or over the limit, goes to 0 |
| 10 | A hold is released when its blocker closes | Picker: `agent:pool-hold` with only `Blocked-by: #<n>` lines, all closed, becomes `agent:pool-ready`; fixture | s | hold dwell (4.5 to 16 h in the sample) |
| 11 | Every claim ends | Picker: `review` joins the 90 min timeout (part of #1941); a claim on an unread host times out too; a pane that ignores `/exit` for 3 passes gets a `Stuck:` line; fixtures | s | `factory_slots{state="stuck"}` time |
| 12 | Triage has a taker, or the job goes | Add `triage` to a slot's kinds, or delete the job and the state | xs | untriaged age |
| 13 | Rounds exhausted is a hold, not parked | Picker writes `agent:pool-hold` and `Held: rounds 3`; `agent:pool-parked` deleted | xs | one fewer label |
| 14 | The reflection asks for what is owed | skills `reflect.md`: list merged PRs with no `Live:` line, `factory` issues delivered with no `After:` line, and holds with no reason | xs | share with an after-reading |
| 15 | The slot shows every state of table B | Exporter: `factory_slots` gains off, exiting, closing and dead from the claim, closing, `Freed:` and `Stuck:` lines; a review claim is a live task | s | false `FactorySlotStuck` pages |
| 16 | A staged boot gets its live check | `deploy-due` runs the live checks of a staged deploy at the first run after the boot, when `.boot` is gone | s | deliveries left `unknown` for good goes to 0 |
| 17 | The deployer is a delivery target | The exporter counts lenovo: a merged PR awaits live there until lenovo's running rev contains it and a reading passes | s | factory changes read live on lenovo |
| 18 | An unlinked PR gets a review | Picker: an open PR by the owner account with no linked issue is a `review` job; fixture | xs | time a PR sits unlinked (105 min for #2004) |

## F. Driver pane (a Herdr agent pane outside a slot)

A driver pane is an agent of `herdr agent list` whose workspace label is not a slot's (`dev<n>`, `pi<n>`): the
coordinator, a reviewer in `~/rev/<name>`, a proof pane. `scripts/herdr-metrics.py` reads it once a minute on each Herdr
host (lenovo, acer, msi, asus), with `herdr workspace list`, the pane's last lines, and the files of
`~/rev/<name>-outbox/` outside `posted/`. Its outbox is the one whose `<name>` is the pane's name or workspace label.

```mermaid
stateDiagram-v2
  [*] --> working: agent starts
  working --> typed: text left in the input box
  typed --> working: the line runs
  working --> waiting_shell: turn ends, own shells running
  working --> done_outbox: turn ends, outbox holds a file
  working --> idle: turn ends
  working --> blocked: dialog or usage limit
  blocked --> working: answered
  waiting_shell --> working: shell ends, turn resumes
  done_outbox --> idle: outbox posted
  idle --> working: next prompt
  idle --> gone: pane closed
  gone --> [*]
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| gone | Seen by an earlier run, absent from `herdr agent list` now; reported for 1 h, then dropped | nobody | none | none | EXISTS: `herdr_driver_pane_state{state="gone"}` |
| blocked | Herdr says blocked, or the tail shows a usage limit | coordinator | An answer to the dialog; a usage limit clears at its reset | 10 min (as HerdrPaneBlocked) | EXISTS: `herdr_driver_pane_state_seconds{state="blocked"}`; alert HerdrPaneBlocked |
| typed | Working, and the input box (text between the last two rule lines) holds a line not yet submitted | whoever typed it | The running command ends and the line runs, or it is cleared | 5 min | EXISTS: alert `HerdrDriverPaneTyped` |
| working | Herdr says working | the pane | Its turn ends | none | EXISTS: `herdr_driver_pane_state{state="working"}` |
| waiting_shell | Idle or done, its status bar still counts background shells (a build, the heavy-work lock) | the pane | The shell ends and the turn resumes | 2 h (as HerdrPaneIdle with shells) | EXISTS: `herdr_driver_pane_state_seconds{state="waiting_shell"}` |
| done_outbox | Idle or done, and its outbox holds a file outside `posted/` | coordinator | The file is posted and moved to `posted/` | 15 min for the file, 30 min for the pane | EXISTS: `herdr_driver_pane_outbox_pending`, `herdr_outbox_oldest_seconds`; alerts `HerdrOutboxPending`, `HerdrDriverPaneIdle` |
| idle | Idle or done, none of the above | coordinator | A next prompt, or the pane is closed | 30 min (choice) | EXISTS: alert `HerdrDriverPaneIdle` (not the coordinator's own pane) |

A driver pane in none of these (a Herdr status the script does not know) is `unmatched`, and counts in Part G.

## G. Unmatched observations

Every writer of the factory's series counts what it reads that fits no state or transition above, as
`factory_unmatched_total{machine,kind}`, and keeps the first example of each kind in its own file under the key
`<machine>/<kind>` (field `first`). One observation counts once (the file keeps the keys it counted). Every known kind
is written at 0 until seen. `FactoryUnmatched` fires on any rise, one alert per kind, and the coordinator opens one
issue per new kind. That is how a missed failure mode is captured instead of found by the owner.

| Machine | Kind | Writer | Observation |
| --- | --- | --- | --- |
| driver_pane | pane_state | herdr-metrics, each Herdr host | A driver pane in no state of Part F |
| work_item | done_none | factory-pick | A claim closed `Done: none`: no PR, no state of Part A to go to |
| work_item | closing_unparsed | factory-pick | A closing comment outside the grammar (the picker posts `Unparsed:`) |
| work_item | grade_unparsed | factory-outcomes | A comment line with `Grade:` that is not `Grade: N/10 (head <sha>)` |
| delivery | live_unparsed | factory-outcomes | A line starting `Live:` that is not `Live: PASS\|FAIL (<sha>) <host>` |
| delivery | live_host_unknown | factory-outcomes | A `Live:` marker naming a host that is neither `none` nor a probed host |
| delivery | live_check_unknown | factory-outcomes | A `Live-check:` result in `<host>.live` that is neither pass nor fail |

The `Live:` host ends at a word boundary: `Live: PASS (3b7c7eb) black-pi, as a no-change reading` reads host
`black-pi`; before #2098 it read `black-pi,` and left the PR owed for two hours.
