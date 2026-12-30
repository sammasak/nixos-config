# Factory state machines

Five machines describe the dark factory: a work item, a worker slot, a delivery, an improvement to the factory
itself, and a driver pane (part F). Nothing here is a new engine. A state is a fact you can read from GitHub or a host. No new state is stored.
The one store that exists is the exporter's `deployed.json`: since-times, breach marks, dwell and breach counters.
Losing it resets `factory_state_breaches_total` and dwell. The picker (`pkgs/factory-pick/factory_pick.py`) keeps
nothing. The picker, the exporter (`pkgs/factory-outcomes/factory_outcomes.py`), the deploy timer
(`pkgs/deploy-due/deploy_due.py`) and the coordinator move items. This page says what each must do and marks what
the code does not do yet.

Read at nixos-config `afd83877` and skills `5232cad`; the `Done: none`, stuck-retry and dropped rows were checked
again at nixos-config `371cd679` (#2159). Every name is in the code at those commits, or is marked **MISSING**. Part E lists each gap as one future issue. The plan this follows is #1939. The unassigned and skew
series and their alerts came later, with #2054; the pool branch with no PR and its alert with #2091.

Words: *picker* is `factory-pick.timer` on lenovo, every five minutes. *Slot* is a dev guest (`dev1`, `dev2`) on a
host with no power window or with its window lifted, or msi's and asus's inside their window; asus offers dev1 alone. *Coordinator* is the
interactive session. *Timer* is `deploy-<host>.timer`. A limit marked *choice* is a number picked here, not a
measurement.

**How to read a table.** Read the rows from the top. The first fact that fits is the state. So every item, slot and
delivery is in exactly one state.

## A. Work item (an issue with its PR)

The picker links a PR to issue N by `Closes`, `Fixes`, `Resolves` or `Refs #N` in its body, or by its head
`pool/<repo>-<N>`, when the issue is open. The exporter links only by GitHub's own closing reference.

```mermaid
stateDiagram-v2
  [*] --> untriaged: opened
  [*] --> unlinked: pr_opened
  unlinked --> review: linked
  unlinked --> unlinked: unlinked
  untriaged --> ready: close if triage_ready
  untriaged --> hold: close
  untriaged --> review: pr_linked
  untriaged --> hold: unparsed
  untriaged --> hold: hold
  ready --> ready: implement if paused
  ready --> running: implement
  ready --> hold: hold
  running --> review: close if done_pr
  running --> hold: close if next_hold
  running --> untriaged: close
  running --> ready: timeout
  running --> ready: ready
  running --> hold: unparsed
  running --> hold: hold
  review --> mergeable: grade if nine_or_more
  review --> hold: grade if rounds_spent
  review --> fix: grade
  review --> merged_not_live: merge if prose_or_pin
  review --> untriaged: closed
  review --> hold: unparsed
  review --> hold: hold
  fix --> review: head_pushed
  fix --> hold: park
  fix --> hold: unparsed
  fix --> fix: timeout
  fix --> hold: hold
  mergeable --> fix: conflict
  mergeable --> fix: grade
  mergeable --> review: head_pushed
  mergeable --> mergeable: prove
  mergeable --> mergeable: merge if paused
  mergeable --> merged_not_live: merge if deploy_repo
  mergeable --> completed: merge
  mergeable --> hold: unparsed
  mergeable --> hold: hold
  merged_not_live --> completed: settled
  hold --> ready: released
  hold --> dropped: drop
  completed --> [*]: archived
  dropped --> [*]: archived
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| dropped (archived) | Issue closed as not planned from hold, with one `Drop: <reason>` line | nobody | none; never reopened | none | MISSING: no count by reason |
| merged_not_live | PR merged in the deploy repo, a file of it one a host's closure can read (not docs, tests, check modules or allow files, #2026); a scheduled host has no reading; the newest `Live:` line is not `none` | timer, then coordinator | Part C. A reading on every scheduled host. A text-only PR: `Live: PASS (<sha>) none`. `Live: FAIL` keeps it here until a later PASS or a merged revert; today the exporter drops it at FAIL: MISSING | 90 min from merge | EXISTS: `factory_state_items{state="merged_not_live"}`, alerts `FactoryStateOverLimit` (about 195 min: each aged state at twice its table limit), `FactoryNotLiveOnHost` |
| completed (archived) | Closed by its merge, and not the row above | nobody | none; never reopened | none | EXISTS for the deploy repo only: `factory:verified_deliveries:count24h`, alert `FactoryNoDelivery`. Other repos: MISSING |
| hold | Open, with a stop label on the issue or its PR. Reason: the class label, an `Unparsed:` or `Held:` line, or a `Blocked-by: #<n>` line. A hold with none of these is a defect | coordinator | `Unparsed:` ends only with a valid closing line after the claim; a relabel is undone on the next pass. `Held:` and the rest: remove the stop label, add `agent:pool-ready`. `duplicate`, `wontfix`: the coordinator closes with `Drop:` | 7 days; `needs-owner` 24 h (choice); `duplicate`, `wontfix` 24 h (choice); `epic`, `tracking` none | EXISTS: `factory_state_items{state="hold"}` for `agent:pool-hold` on the issue, alert `FactoryStateOverLimit` at 14 days, exempt classes included. Another stop label alone, a label on a PR, a hold with no reason, `needs-owner` over its limit: MISSING |
| unlinked | Open PR by the owner account that links no open issue | coordinator | A linking word in the body, or a hand review under rule 2. The picker gives it no job | 15 min (choice) | EXISTS in part: the exporter counts it as item `repo!N`. No alert: MISSING |
| mergeable | Counted grade 9 or 10 on the head; GitHub says `MERGEABLE`; no failed check and no `prove/pr-plus-main` failure on the head. Rule 2 also lets a grade survive one merge of main; no code reads that: MISSING | coordinator | The coordinator's `gh pr merge`: lenovo's unit runs the picker without `--merge`, and a protected file is always the coordinator's. Under `--merge` the picker's `gh pr merge --match-head-commit`, after its `Prove:` and a `prove/pr-plus-main` success on the current main. A new head: back to review | 30 min | EXISTS: alerts `FactoryPrReadyToMerge` at 15 min, `FactoryStateOverLimit` at about 75 min; `factory_state_unassigned_items{state="mergeable"}` equals the count, as no slot merges; `factory_transition_total{machine="work-item",event="merge",by="picker"}` counts the picker's merges. A hand merge fires no event, and the exporter ignores checks and the proof: MISSING |
| fix | Newest counted grade on the head under 9. Or 9 and up with `CONFLICTING`, a failed check, or a proof failure while main is green | the fixing slot. For the second sentence the picker gives no job, so the coordinator: MISSING | A new head closed by `Done: PR #<n> (head <sha>)`, to review. A third counted grade on any head, newest under 9: the next pass adds `agent:pool-parked`, a hold | 60 min; `Timeout:` at 90 | EXISTS: `factory_state_oldest_seconds{state="fix"}`, `factory_state_unassigned_items{state="fix"}`, alert `FactoryStateUnassigned` (60 min beside a free fix slot), alert `FactoryStateOverLimit` (about 135 min) |
| review | Open linked PR, no counted grade on its head | picker, then the reviewing slot | `Grade: N/10 (head <sha>)` inside a `Job: review` claim by a slot that never implemented or fixed it. A prose-only or pin PR merges with no grade (rule 2). Closed unmerged: the issue reads by its labels again | 45 min | EXISTS: alert `FactoryStateOverLimit` at about 105 min; `factory_state_unassigned_items{state="review"}`, alert `FactoryReviewUnclaimed` (20 min unclaimed, free slot or not). A review claim has no timeout: MISSING, #1941 |
| running | `agent:pool-running`, no open linked PR | the claimed slot, then the picker | `Done: PR #<n> (head <40 hex>)` to review; the picker removes the label. `Timeout: <slot>` at 90 min, or a slot emptied with no closing line: back to ready. `Unparsed: <slot>`, or `Held: N claims ended with no result` after 3: hold. `Done: none` is accepted: the picker removes running and counts the claim fruitless, and the third fruitless claim holds it with `Held:` unless a stop label is on it | 75 min (xs 45, m 120); picker acts at 90 | EXISTS: `factory_state_oldest_seconds{state="running"}`, `factory_state_breaches_total`, alert `FactoryStateOverLimit` at about 255 min (twice the largest size limit). A pushed `pool/` branch ahead of main with no PR (any state) at its tip: `factory_pool_branches_without_pr`, `factory_pool_branch_without_pr_oldest_seconds`, alert `FactoryBranchWithoutPr` (30 min, on `factory_pool_recent_branch_without_pr_oldest_seconds`: heads under 14 days); the coordinator opens the PR |
| ready | `agent:pool-ready` | picker | `Slot: <host>-<slot>` with `Job: implement`; the picker swaps the label to running | 15 min | EXISTS: `factory_state_items{state="ready"}`, `factory_state_unassigned_items{state="ready"}`, alerts `FactoryReadyUnclaimed`, `FactoryStateUnassigned` (15 min beside a free implement slot), `FactoryStateOverLimit` (about 45 min) |
| untriaged | Open issue, none of the above: no pool label, no stop label, no open linked PR | picker (job `triage`); the coordinator today | `Triage: <class>`: `ready` adds `agent:pool-ready`; `blocked`, `needs-owner`, `epic`, `tracking`, `question` add `agent:pool-hold` and the class; `duplicate`, `wontfix` add that label. All but `ready` are a hold | 60 min (choice) | EXISTS in part: `factory_issues{state="unlabelled"}`, which also counts issues with an open PR. Age, limit and alert: MISSING |

Who makes each move. Merge, deploy and the live reading are one actor's, one item at a time: the picker gives no slot
a job for them, and under `--merge` merges one PR per repo a tick itself. Each machine's diagram and move table are
`pkgs/factory-machine/table.json`, rendered by
`python3 pkgs/factory-machine/factory_machine.py --write docs/factory-states.md`; `checks.x86_64-linux.factory-machine`
fails a hand edit.

| State | Event | Guard | Next | Owner | Bound |
| --- | --- | --- | --- | --- | --- |
| [*] | opened |  | untriaged | nobody |  |
| [*] | pr_opened |  | unlinked | nobody |  |
| unlinked | linked |  | review | coordinator |  |
| unlinked | unlinked |  | unlinked | picker | 1x |
| untriaged | close | triage_ready | ready | picker |  |
| untriaged | close |  | hold | picker |  |
| untriaged | pr_linked |  | review | coordinator |  |
| untriaged | unparsed |  | hold | picker |  |
| untriaged | hold |  | hold | picker | 3x |
| ready | implement | paused | ready | picker |  |
| ready | implement |  | running | picker | 3x |
| ready | hold |  | hold | picker | 3x |
| running | close | done_pr | review | picker |  |
| running | close | next_hold | hold | picker |  |
| running | close |  | untriaged | picker |  |
| running | timeout |  | ready | picker | 90m |
| running | ready |  | ready | picker |  |
| running | unparsed |  | hold | picker |  |
| running | hold |  | hold | picker | 3x |
| review | grade | nine_or_more | mergeable | slot |  |
| review | grade | rounds_spent | hold | slot | 3x |
| review | grade |  | fix | slot |  |
| review | merge | prose_or_pin | merged_not_live | coordinator |  |
| review | closed |  | untriaged | coordinator | 2x |
| review | unparsed |  | hold | picker |  |
| review | hold |  | hold | picker | 3x |
| fix | head_pushed |  | review | slot | 3x |
| fix | park |  | hold | picker | 3x |
| fix | unparsed |  | hold | picker |  |
| fix | timeout |  | fix | picker | 90m |
| fix | hold |  | hold | picker | 3x |
| mergeable | conflict |  | fix | coordinator |  |
| mergeable | grade |  | fix | slot |  |
| mergeable | head_pushed |  | review | coordinator | 3x |
| mergeable | prove |  | mergeable | picker | 3x |
| mergeable | merge | paused | mergeable | coordinator |  |
| mergeable | merge | deploy_repo | merged_not_live | picker |  |
| mergeable | merge |  | completed | picker |  |
| mergeable | unparsed |  | hold | picker |  |
| mergeable | hold |  | hold | picker | 3x |
| merged_not_live | settled |  | completed | timer |  |
| hold | released |  | ready | coordinator | 3x |
| hold | drop |  | dropped | coordinator |  |
| completed | archived |  | [*] | nobody |  |
| dropped | archived |  | [*] | nobody |  |

**Moves.** `opened`: an issue is opened. `pr_opened`: a PR is opened with no issue. `linked`: an issue is linked in
the PR body. `unlinked`: the picker comments `Unlinked: no open issue` on a PR with no issue, and it stays unlinked. `pr_linked`: a PR is opened by hand with `Closes`. `close`: the claim's closing line, `Triage:` on a
triage claim and `Done:` on an implement claim; with no guard it is any other Triage class (a hold), or `Done: none`
(back to untriaged). `triage_ready`: the class is `ready`. `done_pr`: `Done: PR #<n> (head <sha>)`. `next_hold`: the
old grammar, `Done: <slot>` with `Next: hold` or `Next: parked`. `implement`: `Slot:` with `Job: implement`.
`paused`: an open issue of the repository holds `agent:pool-pause`; the whole repository is paused, so no implement
starts and nothing is ready to merge.
`timeout`: an implement or fix claim, or any claim whose slot has no pane, over 90 min old with no closing line, on a
host the picker reads; running goes
back to ready, fix gets no label and is a `fix` job again. `ready`: the slot was emptied with no closing line.
`unparsed`: a closing line the picker cannot read, so `Unparsed: <slot>`. `hold`: `Held: N claims ended with no
result`, at the third. `grade`: `Grade: N/10 (head <sha>)` in a review claim; from mergeable, a later
grade under 9 on the same head. `nine_or_more`: 9 or 10 on the head, at the item's stage (**Stages.**).
`rounds_spent`: the third counted grade, the newest on the head under 9. `merge`: `gh pr merge`; the picker fires it
once its merge step succeeds, and the coordinator's hand merge is the same event, which nothing fires: MISSING. `prose_or_pin`: a
prose-only or pin PR, merged with no grade under rule 2. `deploy_repo`: the PR is in the deploy repository.
`closed`: the PR is closed unmerged. `head_pushed`: a new head; from mergeable, one that is not one merge of main.
`park`: the third grade on a fix, the last under 9: the picker adds `agent:pool-parked`. `conflict`: `CONFLICTING`, a
red check or a failed proof. `prove`: the picker starts the proof and posts `Prove: <host> (head <sha>)`; it fires
once that comment is posted, so it means a proof was started on that head and main, not that it passed (the verdict is the
`prove/pr-plus-main` status). `settled`:
a reading on every scheduled host, or `Live: PASS (<sha>) none`. `released`: the hold's reason is gone and the
coordinator relabels ready. `drop`: a `Drop: <reason>` line. `archived`: the item leaves the factory.

**Stages.** From `stages` in pkgs/factory-machine/table.json (docs/adr/0104-staged-review.md). An item's stage is its one `stage:N` label; no label, two, or a PR's lower than its closing issue's reads as 4. A grade's stage is its `Stage: N` line, 4 without one. `nine_or_more` holds for a grade of 9 or more on the head whose `Stage:` is at least the item's stage; a grade below the item's stage is no verdict.

| Stage | Name | The review's question |
| --- | --- | --- |
| 1 | working | Is it safe, and does it do its one thing? |
| 2 | integration | Stage 1, and: does it keep its contracts with the services around it? |
| 3 | quality | Stage 2, and: are the failure modes handled and the numbers real? |
| 4 | maintainability | Everything: glue, structure, docs, tests. |

**Assigned.** An item is assigned while a `worker_task_info` names its number: a slot's checkout on branch
`pool/<repo>-<N>`. The exporter counts the rest per state as `factory_state_unassigned_items`, with the oldest one's
age in `factory_state_unassigned_oldest_seconds`; with Prometheus unread it writes neither. The map's card reads
"Assigned n of m". Merge, deploy and the live reading are never assigned, so mergeable and merged_not_live read 0 of
m by design. `FactoryStateUnassigned` fires only for ready and fix, and only while `factory_free_slots{kind}` shows a free
slot of that state's kind; an unclaimed review is `FactoryReviewUnclaimed`, with or without a free slot.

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
6. **Closing line.** skills main orders `Done: none`. The picker accepts it beside `Done: PR ...` and the deprecated
   `Done: <slot>` with `Next:`: it removes running and counts the claim fruitless, and three fruitless claims hold an
   item with no stop label yet, with `Held:`.
7. **Untriaged.** The slots file gives dev slots the kinds `implement`, `review` and `fix` only. So the `triage` job
   has no taker, and the coordinator labels by hand.
8. **Other repos.** A skills or herman item is completed at merge. Its pin PR in the deploy repo is a new item. Only
   `factory_pin_behind_seconds` (alert `FactoryPinBehind`, 3 days) ties the two.
9. **Stage.** The exporter reads `stage:N` labels and `Stage: N` lines. A PR with no closing issue or more than one,
   or with a label list not read whole, reads as 4; a comment's stage is its lowest whole `Stage: N` line. The picker
   and prove-pr read neither yet, so to them every grade counts at every stage.

## B. Worker slot

```mermaid
stateDiagram-v2
  [*] --> free: created
  free --> working: implement
  free --> working: review
  free --> working: fix
  free --> working: triage
  free --> off: host_off
  off --> free: host_read
  working --> exiting: close
  working --> exiting: timeout
  working --> dead: pane_gone
  exiting --> closing: pane_exited
  exiting --> free: free
  dead --> closing: timeout
  closing --> free: free
  closing --> stuck: stuck
  stuck --> free: reset
```

"Closed" below means the slot's latest claim has a closing line (`Done: PR ...`, `Triage: ...`) or a `Timeout:`.

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| off | The picker cannot read the host, or the machine is not `running` | power window, else coordinator | The host is read again. The picker gives it no job and times out no claim on it | none in a power window; else 15 min (choice) | MISSING |
| exiting | A pane runs `machinectl shell lukas@<slot>`; the claim is closed | picker | The picker runs `/exit` in the pane on every pass and waits 30 s; a "Background work is running" dialog gets option 1 with a closing line, option 2 on a timeout (#2523). A pane that will not exit (another dialog is open) stays here | 15 min (choice), then coordinator | MISSING |
| working | A pane runs the guest shell; the claim is not closed | the slot | A closing line, or `Timeout: <slot>` at 90 min for implement and fix. After `Unparsed:` the picker never exits the pane; the coordinator does | 90 min; review and `Unparsed:` none (MISSING, #1941) | EXISTS: `factory_slots{state="busy"}` |
| stuck | No pane; `worker_work_entries` above 0; a `Stuck:` line after the latest claim | coordinator | The coordinator starts `worker-reset@<slot>` on the host. The picker retries the units once; a second `Stuck:` line ends the retries | 15 min | EXISTS, by another fact: see below |
| closing | No pane; entries above 0; the claim is closed; no `Freed:` or `Stuck:` after it | picker | `ssh deploy@<host> sudo -n systemctl start` of `worker-snapshot-<slot>@<repo>-<N>`, `worker-reset@<slot>`, `worker-reset-keep@<slot>`, `container-idle-restart-<slot>`, in that order, then `Freed: <host>-<slot>`. A unit that refuses: `Stuck: <host>-<slot>` with `Unit: <unit>` | one pass; 33 min at worst | MISSING |
| dead | No pane; entries above 0; the latest claim is not closed | picker at the timeout | `Timeout:` at 90 min for any job (review and triage too, #2176), then closing | 90 min | MISSING |
| free | None of the above: no pane, entries 0, machine `running`, the root pane holds an idle shell | picker | The picker comments `Slot: <host>-<slot>` and `Job: <kind>`, then runs `worker-start` in the pane. A failed launch leaves it free and counts as a claim with no result | 15 min beside a ready item | EXISTS: `factory_slots{state="free"}`, `factory_free_slots{kind}`, alerts `FactoryReadyUnclaimed`, `FactoryStateUnassigned` |

| State | Event | Guard | Next | Owner | Bound |
| --- | --- | --- | --- | --- | --- |
| [*] | created |  | free | nobody |  |
| free | implement |  | working | picker |  |
| free | review |  | working | picker |  |
| free | fix |  | working | picker |  |
| free | triage |  | working | picker |  |
| free | host_off |  | off | coordinator | 1x |
| off | host_read |  | free | picker |  |
| working | close |  | exiting | picker |  |
| working | timeout |  | exiting | picker | 90m |
| working | pane_gone |  | dead | slot |  |
| exiting | pane_exited |  | closing | picker |  |
| exiting | free |  | free | picker |  |
| dead | timeout |  | closing | picker | 90m |
| closing | free |  | free | picker |  |
| closing | stuck |  | stuck | picker | 2x |
| stuck | reset |  | free | coordinator |  |

**Moves.** `created`: the guest is created. `implement`: the picker comments `Slot: <host>-<slot>` and
`Job: implement`, then runs `worker-start` in the pane in the same pass. `review`: the same with `Job: review`.
`fix`: the same with `Job: fix`. `triage`: the same with `Job: triage`. `host_off`: the host is off or the machine is
not `running`. `host_read`: the host is read again. `close`: the claim's closing line. `timeout`: `Timeout: <slot>`
at 90 min, implement and fix claims, and any claim whose pane is gone. `pane_gone`: the pane is gone with no closing line. `pane_exited`: the
pane exited and the work dir is not empty. `free`: from exiting, the pane exited and the work dir is empty; from
closing, `Freed: <host>-<slot>`. `stuck`: a unit refused, so `Stuck: <host>-<slot>` with `Unit: <unit>`; after the
second the picker stops retrying. `reset`: the coordinator starts `worker-reset@<slot>`.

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
every scheduled host, or when each of its files is hostless, under `hosts/<dir>/` or `OWNED` (a module or package one
host alone imports: the picker, exporter and deploy units on lenovo, edge, assistant and Authentik on acer, #2268) on
those hosts alone
(a `hosts/<dir>/ssh_known_hosts` reaches every host: each closure reads them all). It does not count on a host
whose first deploy containing the merge kept the toplevel drvPath of the deploy just before it, both recorded in
`/var/lib/deploy/<host>.top` by `deploy-due --record`, unless it may change the deploy wrapper (`flake.nix`,
`flake.lock`, `flake-modules/deploy.nix`, the deploy-rs patch); an unknown drvPath keeps it counted.

Deploy batches (#2320): the exporter reads each `platform-deploy` journal record of a deploy (`result=ok`) as the
batch `prev..sha`. A `live=pass` reading settles every merge that deploy holds on that host. A `live=fail`
reading owes the merges in its span. A `mode=same` record settles its span. `factory_wip_batches{host}` counts the
unread batches: each deployed range that holds a merge still awaiting live there, plus one for such merges that no
deploy has brought yet. `factory_wip_batches_total` sums them as the rule 7 count. A failed journal read is a failed
source (`deploy-journal`) and leaves both counts out, and so does a failed git refresh or read of the deploy repository's
PRs.

The #2320 table: `factory_review_head_wait_seconds` (the commit time of the head the newest verdict names, to that
verdict), `factory_pr_merged_by{by=picker|coordinator}` (picker when a `Picker merge` comment is on the PR),
`factory_pr_hand_live_markers` (`Live:` lines, each posted by hand), `factory_pr_merge_to_live_seconds{host}`, and
`factory_prs_merged_24h{repo}` and `factory_prs_delivered_24h{repo}` (deploy-repository merges whose last verified
reading, or the merge when nothing awaited them, fell in the 24 h before the run; left out, like the batch counts,
when the journal, git or the deploy repository's PRs were not read).

Legacy and corrected counts (#2504). `factory_pr_merged_by` and `factory_unattended_merges_total` are legacy. The
first trusts a `Picker merge` comment, and a copied one counts. The second follows #2285: only machine lines up to the
merge. It counted #2426, #2428, #2429 and #2431, four coordinator merges of 29 Dec, and #2425, which needed a hand
reading. Both stay, so old windows still compare with old windows. A window before this change and one after it are
not comparable. The corrected counts are:

- `factory_pr_merge_actor{actor}` and `factory_merges{repo,actor}`. A merge is `picker` only when two things hold.
  First, the picker unit's own journal has its merge step for the PR's head, followed by its merge transition, within
  15 min of GitHub's merge time. Its lines count only when journald's trusted `_SYSTEMD_USER_UNIT=factory-pick.service`
  and `_UID` say so. Second, every `Picker merge` receipt on the PR is one the picker's own comment step posted. A merge
  is `coordinator` when the journal reaches back to the merge and holds neither. Anything else is `unknown`: an unread
  journal, one that starts after the merge, a copied receipt, or an event on another head.
- `factory_deliveries{repo,verdict}`. It counts deploy-repository merges in the `--days` window, one per repository, PR
  and landed sha:
  - `excluded`: merged before `--live-since`.
  - `assisted`: an intervention was seen up to the delivery. `factory_delivery_interventions{kind}` counts each kind:
    - `hand_merge`: a coordinator merge.
    - `hand_proof`: a `Prove:` the picker did not post, or a `Prove-retry:` with no such `Prove:` for its head.
    - `hand_reading`: any `Live:` line.
    - `hand_commit`: the merged head is named by no slot-signed `Done: PR #n (head <sha>)`.
    - `steering`: any other comment, from the implement claim on, that the picker's own comment step did not post and
      no slot signed. Machine-looking lines alone prove nothing, because every comment carries the owner's login.
    - `gate_stop`, `slot_reset`, `recovery` and `privileged`: a person's `sudo` command in the hosts' journals in
      Loki, any host, from the claim to the delivery. Any command that is not one of the first three is `privileged`.
      The picker's own `sudo` runs as `deploy` and does not count.
  - `unknown`: a source in `factory_delivery_gaps{gap}` is missing (`actor`, `picker_journal`, `sudo_journal`,
    `deploy_journal`, a `thread` of 100 comments or more, no implement `claim`, or `targets`: a file that reaches a
    host the exporter does not track).
  - `unattended`: a picker merge where every target the files reach has its own reading in `<host>.live`. That
    reading names the PR's own `Live-check:`, not the batch's. It passed at or after the merge, on a sha that holds the
    merge, and no later `live=fail` batch holds the merge. A host whose deploy kept the toplevel drvPath needs no
    reading. A hostless merge delivers at the merge.
  - `unverified`: none of the above.

The exporter reads the sudo lines from `--sudo-loki`, 6 h at a time and up to 15 min before now, into its state file.
A delivery is covered only inside the span read so far.

Not covered, so an `unattended` row is not proof of these: input typed into a slot's Herdr pane, edits to the PR body
or labels, `systemctl --user` on the deployer, a hand `prove-pr` run (it posts a status, not a comment), and sudo lines
a host's Alloy dropped while Loki was down.

The per-sha detail (actor evidence, each host's reading and batch, the state item, the interventions and gaps) is in `/var/lib/factory-outcomes/deliveries.json`, not in metric labels. Roll back the exporter alone to drop these
series, and the legacy ones are unchanged.

**lenovo is not a scheduled host.** It is the deployer: no timer, deployed by hand. The picker, the exporter and the
deploy units all run there. So a merged change to the factory itself has no delivery state on the host it runs on,
and an improvement can read as delivered while the old picker still runs. MISSING.

```mermaid
stateDiagram-v2
  [*] --> merged: merge
  merged --> staged: deployed if mode_boot
  merged --> deployed: deployed
  merged --> deploy_failed: failed
  merged --> merged: skipped
  merged --> merged: canary_held
  deploy_failed --> staged: deployed if mode_boot
  deploy_failed --> deployed: deployed
  deploy_failed --> reverted: reverted
  staged --> deployed: rebooted
  deployed --> live: live_pass
  deployed --> failed_live: live_fail
  deployed --> deployed: live_unknown
  deployed --> reverted: reverted
  failed_live --> reverted: reverted
  failed_live --> live: live_pass
  live --> [*]: archived
  reverted --> [*]: archived
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| reverted (done) | A merged PR whose body has GitHub's own line `Reverts sammasak/<repo>#<N>` | nobody | none. The revert PR is a new delivery | none | MISSING: nothing reads the line |
| live (done) | `Live: PASS (<sha>) <host>` after the newest FAIL for that host, or a pass of the PR's own `Live-check:` in `STATE/<host>.live` | nobody | none | none | EXISTS: `factory_pr_verified_live_timestamp_seconds`, `factory:merge_to_live_seconds:p50_24h` and `p90_24h` |
| failed_live | Newest line for the host is `Live: FAIL (<sha>) <host>` | coordinator | A revert PR, or a fix issue that names this PR, then a new `Live: PASS` | 60 min (choice) | MISSING: the exporter treats a FAIL as settled and stops counting it |
| staged | `STATE/<host>.boot` exists | coordinator | A reboot. `deploy-<host>-reboot` does it only for a host with no power window, once idle. black-pi has no power window and reboots so (`deploy-black-pi-reboot`); msi and asus boot it at their next wake. `deploy-<host>-reboot-pending` pages. The live check wrote `unknown` and never runs again, so after the boot only a hand `Live: PASS` line ends the delivery: MISSING | 2 h after deploy | EXISTS: alert `FactoryNotLiveOnHost` (2 h) |
| deployed | `STATE/<host>.sha` contains the merge; no `.boot` file | timer, then coordinator | The PR body line `Live-check: <name>` runs in the deploy and writes pass, fail or unknown to `STATE/<host>.live`. Or the coordinator reads it as a user would and posts the `Live:` line. A reading that needs a rare event: the coordinator causes the event, or reverts. Waiting is not an exit | 90 min from merge; alert at 2 h after deploy | EXISTS: `factory_pr_deployed_timestamp_seconds`, alert `FactoryNotLiveOnHost` |
| deploy_failed | The host's newest deploy record says `result=fail` | timer, then coordinator | The next timer run tries again. Or a revert PR | 2 runs: the `2x` bound of its `deployed` rows, alert `FactoryDeployRetryOverBound` | EXISTS: the deploy record and `deploy-<host>-failed`. No factory series: MISSING |
| merged | None of the above: merge commit on main, not in `STATE/<host>.sha` | timer; coordinator when main is red | `deploy-<host>.timer` runs `deploy-due`. It skips while the host is unreachable or unhealthy, the builder window is shut, main is red on the gate, or (every host but acer) `deploy-acer-swift.service` is failed | 90 min from merge; alert at 4 days | EXISTS: `factory_pr_merged_timestamp_seconds`, `factory_pr_awaiting_live_timestamp_seconds`, alert `FactoryNotLiveOnHost` (4 days) |

| State | Event | Guard | Next | Owner | Bound |
| --- | --- | --- | --- | --- | --- |
| [*] | merge |  | merged | picker |  |
| merged | deployed | mode_boot | staged | timer |  |
| merged | deployed |  | deployed | timer |  |
| merged | failed |  | deploy_failed | timer |  |
| merged | skipped |  | merged | timer |  |
| merged | canary_held |  | merged | timer | 3x |
| deploy_failed | deployed | mode_boot | staged | timer | 2x |
| deploy_failed | deployed |  | deployed | timer | 2x |
| deploy_failed | reverted |  | reverted | coordinator |  |
| staged | rebooted |  | deployed | coordinator |  |
| deployed | live_pass |  | live | timer |  |
| deployed | live_fail |  | failed_live | timer |  |
| deployed | live_unknown |  | deployed | timer | 3x |
| deployed | reverted |  | reverted | coordinator |  |
| failed_live | reverted |  | reverted | coordinator |  |
| failed_live | live_pass |  | live | coordinator |  |
| live | archived |  | [*] | nobody |  |
| reverted | archived |  | [*] | nobody |  |

**Moves.** `merge`: `gh pr merge`; the picker fires it once per merged PR of the deploy repo, item the PR and no host, on the same step as the work item's merge, and a hand merge fires nothing: MISSING. `deployed`: the host's deploy record says `result=ok`; the timer's run, or the coordinator's when main is red. `mode_boot`: the record
says `mode=boot`, so the change runs only after a reboot. `failed`: the record says `result=fail`. `skipped`: the
timer run deployed nothing (host unreachable or unhealthy, builder window shut, main red on the gate, or
`deploy-acer-swift.service` failed). `canary_held`: the canary unit is failed, so the host is not due until its next
good deploy. `reverted`: a revert PR merged; from deployed, after no reading in the limit. `rebooted`: the host booted the staged generation; `deploy-<host>-reboot` does it on a host with no power window. `live_pass`: the
reading passed, a `Live: PASS` line or the PR's own `Live-check:`. `live_fail`: `Live: FAIL (<sha>) <host>`.
`live_unknown`: the live check wrote `unknown`, or none ran. `archived`: the delivery leaves the factory.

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
  (`--prove`), then posts `Prove: <host> (head <sha>)` and `Main: <sha>` on the PR; one proof per head and main.
  One proof per host is in flight: prove-pr.py holds `/run/work-locks/prove-pr.lock` without waiting, and a second
  one exits 7 with `proof already running on <host>`; the picker's pane then posts `Prove-retry: <host> (head <sha>)`
  and `Main: <sha>`. A head is proved on a main while its `Prove:` comments for that head and main outnumber its
  `Prove-retry:` ones, so the next tick starts that proof again, in full when it was a carry.
  prove-pr.py posts status `prove/pr-plus-main` on the head. The merge path is behind the picker's `--merge`, which
  the unit in `modules/homelab/factory-pick.nix` passes since rule 2 names the picker; without it a head is
  proved once and nothing is merged or carried. With it, when main moves past a passing proof the picker logs
  `needs proof on new main` and starts `prove-pr.py --carry <old main> --head <head>`, which carries the proof
  without rerunning the selected checks when the fetched head is that head and main changed none of the PR's files
  and no input of its selected checks, else proves in full; a failed proof is not rerun. It merges a PR whose status
  passes on the current main, whose 9 is signed by its review slot with no grade under 9 on the head after it, inside a
  review claim the picker posted and recorded (comment id, slot and PR head) in `~/.local/state/factory-pick/reviews.json`
  on lenovo, the unit's StateDirectory that no guest reaches, with the grade's head, the recorded head and the PR's head
  equal (a moved head is due a new review) and no second `Grade:` inside that claim, and
  whose linked issue's implement claim closed with its `Done: PR` (#2101); the ruleset on main requires no status,
  and the exporter does not read it: MISSING.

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
  [*] --> filed: filed
  filed --> held: stop_label
  filed --> released: released
  filed --> dropped: drop
  held --> released: released
  held --> dropped: drop
  released --> held: held
  released --> delivered: delivered
  delivered --> kept: keep
  delivered --> reverting: revert
  reverting --> reverted: reverted
  kept --> [*]: archived
  reverted --> [*]: archived
  dropped --> [*]: archived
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

| State | Event | Guard | Next | Owner | Bound |
| --- | --- | --- | --- | --- | --- |
| [*] | filed |  | filed | coordinator |  |
| filed | stop_label |  | held | coordinator |  |
| filed | released |  | released | coordinator |  |
| filed | drop |  | dropped | coordinator |  |
| held | released |  | released | coordinator | 3x |
| held | drop |  | dropped | coordinator |  |
| released | held |  | held | picker |  |
| released | delivered |  | delivered | picker |  |
| delivered | keep |  | kept | coordinator |  |
| delivered | revert |  | reverting | coordinator |  |
| reverting | reverted |  | reverted | coordinator |  |
| kept | archived |  | [*] | nobody |  |
| reverted | archived |  | [*] | nobody |  |
| dropped | archived |  | [*] | nobody |  |

**Moves.** `filed`: an issue with `Metric:`, `Before:` and `Check:`. `stop_label`: a stop label is added.
`released`: `agent:pool-ready`; from held, the reason is gone. `drop`: a `Drop: <reason>` line. `held`: machine A
ends in hold. `delivered`: machines A and C are done. `keep`: `After: <value>, <command>, keep`, with the `Check:`
path on main, from the coordinator or the reflection agent. `revert`: `After: <value>, <command>, revert`. `reverted`: the revert PR merged. `archived`: the
improvement leaves the factory.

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
| 1 | Alert on every state past its limit | `FactoryStateOverLimit` covers ready, running, fix, mergeable and hold as well, each at twice its limit (done, #2318); `needs-owner` leaves the exempt set with a 24 h limit (open: an exporter change); a rule test per state | xs | `factory_state_breaches_total` with no alert goes to 0 |
| 2 | A factory issue names its metric and check before release | The picker gives no `implement` job to an issue labelled `factory` without `Metric:`, `Before:` and `Check:` lines; no escape; fixture in `scripts/test-factory-pick.py`; label and lines added to `protocol.tsv` | s | share of improvements with a before-reading (about 10 of 19) |
| 3 | One transitions table as data | `pkgs/factory-machine/table.json` of state, event, next state, writer and limit; `scripts/test-factory-machine.py` has one case per row and fails on a row with none; the exporter's `LIMITS` are checked against it | m | states with no tested exit goes to 0 |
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

A driver pane is an agent pane that Herdr lists on lenovo, acer, msi or asus and that runs no slot's guest shell: a
coordinator, reviewer or helper session. It is read from `herdr [--machine <h>] agent list` and `pane list` per host,
and from the files in `~/rev/*-outbox/` outside `posted/`. No series reads it yet: the per-pane state, its seconds in
state, the outbox count and the three alerts are #2098.

```mermaid
stateDiagram-v2
  [*] --> working: opened
  working --> waiting: lock_wait
  working --> done_unposted: outbox_written
  working --> idle: finished
  working --> dialog: dialog_opened
  working --> typed: typed
  working --> gone: closed
  waiting --> working: resumed
  waiting --> typed: typed
  waiting --> gone: closed
  done_unposted --> idle: posted
  done_unposted --> gone: closed
  idle --> working: prompted
  idle --> gone: closed
  dialog --> working: answered
  dialog --> gone: closed
  typed --> working: ran
  typed --> gone: closed
  gone --> [*]: archived
```

| State | Fact that defines it | Owner | Exits (exact cause) | Limit | Measure |
| --- | --- | --- | --- | --- | --- |
| gone (done) | `agent list` no longer names the pane | nobody | none | none | MISSING (#2098) |
| typed | A `pane run` line sits in the pane's input behind a command that still runs | coordinator | The command ends and the line runs, or the coordinator closes the pane | 5 min | MISSING (#2098) |
| dialog | The pane shows a dialog (a permission or trust prompt) and its agent waits on it | coordinator | The coordinator answers it, or the pane closes | none | MISSING (#2098) |
| idle | The agent is done and idle at its prompt, with no outbox file outside `posted/` | coordinator | The coordinator gives it a new prompt, or the pane closes | 30 min | MISSING (#2098) |
| done_unposted | The agent is done and its outbox under `~/rev/*-outbox/` holds a file outside `posted/` | coordinator | The coordinator posts the file and moves it to `posted/`, or the pane closes | 15 min | MISSING (#2098) |
| waiting | The agent waits on its own shell: a command it started, or the heavy-work lock | pane | The command returns or the lock is taken; a `pane run` line is typed; the pane closes | none | MISSING (#2098) |
| working | None of the above: the agent is working | pane | It finishes, writes an outbox file, opens a dialog or waits on its shell; a `pane run` line is typed; the pane closes | none | MISSING (#2098) |

| State | Event | Guard | Next | Owner | Bound |
| --- | --- | --- | --- | --- | --- |
| [*] | opened |  | working | coordinator |  |
| working | lock_wait |  | waiting | pane |  |
| working | outbox_written |  | done_unposted | pane |  |
| working | finished |  | idle | pane |  |
| working | dialog_opened |  | dialog | pane |  |
| working | typed |  | typed | coordinator |  |
| working | closed |  | gone | coordinator |  |
| waiting | resumed |  | working | pane |  |
| waiting | typed |  | typed | coordinator |  |
| waiting | closed |  | gone | coordinator |  |
| done_unposted | posted |  | idle | coordinator |  |
| done_unposted | closed |  | gone | coordinator |  |
| idle | prompted |  | working | coordinator |  |
| idle | closed |  | gone | coordinator |  |
| dialog | answered |  | working | coordinator |  |
| dialog | closed |  | gone | coordinator |  |
| typed | ran |  | working | pane |  |
| typed | closed |  | gone | coordinator |  |
| gone | archived |  | [*] | nobody |  |

**Moves.** `opened`: Herdr starts an agent pane outside a slot. `lock_wait`: the agent runs a command in its own
shell, or waits for the heavy-work lock. `resumed`: that command returned or the lock is taken. `outbox_written`: the
agent wrote a file in its outbox outside `posted/`. `finished`: the agent is done and wrote no outbox file.
`dialog_opened`: a dialog opened in the pane. `answered`: the coordinator answered the dialog. `typed`: a `pane run`
line was typed while a command still runs. `ran`: the typed line runs. `posted`: the coordinator posted the outbox file
and moved it to `posted/`. `prompted`: the coordinator gave an idle pane a new prompt. `closed`: the pane is gone from
`agent list`, from any state. `archived`: the pane leaves the factory.
