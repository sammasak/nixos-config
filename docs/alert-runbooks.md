# Alert runbooks

One section per alert in `modules/homelab/monitoring/rules/homelab.yaml`,
`modules/homelab/monitoring/rules/llm-gateway.yaml`, `modules/homelab/monitoring/rules/flake-check.yaml`,
`modules/homelab/monitoring/rules/nixpkgs-lock.yaml`, `modules/homelab/monitoring/rules/forks.yaml`, `modules/homelab/monitoring/rules/herdr.yaml` and Loki's ruler
rules, `modules/homelab/loki-rules/fake/homelab.yaml`; each alert's `runbook_url` points at its heading here.
The shipping alerts point at [shipping.md](shipping.md#alerts). The kube-prometheus-stack rules (`modules/homelab/monitoring/rules/upstream/`) keep upstream's runbook,
`https://runbooks.prometheus-operator.dev/runbooks/<area>/<alert in lower case>`, their `query` is their `expr` and their `description` ends with this fleet's first command;
TargetDown, the one of them that fires with every outage, has its own section here.

Every alert in a rule file black-pi's Prometheus loads, and every Loki-ruler alert, carries the same annotations, held
by the `monitoring-alert-annotations` check (`flake-modules/monitoring-check.nix`, `scripts/check-alert-annotations.py`):

| annotation | holds |
|---|---|
| `summary` | one line: the symptom and the component |
| `description` | the observed condition, its threshold and duration, the affected host or service, the first safe step |
| `query` | the first diagnostic PromQL, runnable as is in Prometheus on black-pi (`{{ $labels.* }}` are filled in by Prometheus); the `grafana-dashboards` check parses it and holds its metric names and jobs. A Loki-ruler alert's is LogQL, for Grafana's Explore on the Loki data source, and that check does not read it |
| `runbook_url` | a heading in a tracked doc of this repo, on `main`; for a kube-prometheus-stack rule, upstream's page for that alert |

The ntfy page (Alertmanager's webhook payload, `modules/homelab/monitoring/alertmanager.nix`) carries `summary`,
`description` and `Query: <query>`, and a tap opens `runbook_url`; all four also show in Prometheus's alert view.
A `Factory*` alert also carries `dashboard_url` (the factory map or its work item page, filtered to the alert's
project and state) and `next_action` (who acts, then what they do, with no label template): for these a tap opens
`dashboard_url` and the page ends in `Runbook: <runbook_url>`; `monitoring-alert-routes` holds both. Run a PromQL query at `http://prometheus.fleet.sammasak.dev:9090/graph`.

## HostExpectedOff

Fires: a sleeping host's node-exporter does not answer inside its planned power-off. Null route, never notifies; it
feeds the inhibit rules in `modules/homelab/monitoring/alertmanager.nix`. TargetDown leaves out the targets of such a
host through the same record, `homelab:node:off_as_planned`, so a planned power-off does not count as a target down.
First: nothing to do. If the host should be on, check its power window in `modules/core/fleet.nix`.

## TargetDown

Fires: over 10 % of a job's scrape targets have not answered black-pi's Prometheus for 10 minutes, leaving out the
targets of a host off as planned (`homelab:node:off_as_planned`). One page per job; a host down outside its plan also
fires NodeExporterDown (always-on, which inhibits TargetDown for `job="node-exporter"`) or NodeChronicNotReady
(sleeping), which names it.
First: the `query` lists the down targets; `http://prometheus.fleet.sammasak.dev:9090/targets?search=<job>` shows each one's scrape
error. A refused connection is the exporter's unit on that host (`systemctl status` it there), a timeout the host or
the LAN.

## NodeExporterDown

Fires: an always-on host's node-exporter (its target has no `sleeps="true"` label: acer-swift, lenovo-21CB001PMX,
black-pi) has not answered black-pi's scrape for 2 minutes. Critical, so it pages at night. While it fires it
inhibits TargetDown for `job="node-exporter"`, so one cause pages once; a sleeping host is NodeChronicNotReady's.
#1195: acer was unresponsive for 4 minutes (out of memory) and nothing paged.
First: from lenovo, `ping <host>` and `ssh <host>`. Ping answering while ssh times out at the banner is a host out of
memory or swapping: wait for the kernel's OOM kill or recovery before acting, and do not restart services from
outside. Ssh working: `systemctl status prometheus-node-exporter` there, then `free -m` and `journalctl -k --since -15m`.
Do not: mark the host `sleeps` to silence it.

## NodeChronicNotReady

Fires: a sleeping host's `up{job="node-exporter",sleeps="true"}` is 0 for 15 minutes outside its planned power-off.
An always-on host's outage is NodeExporterDown's.
First: `ping` the host and `ssh` to it; on it, `systemctl status prometheus-node-exporter`.
Do not: mark the host `sleeps` to silence it.

## GpuTelemetryDown

Fires: the host's node-exporter answers but its nvidia-gpu exporter has not for 5 minutes.
First: on the host, `systemctl status prometheus-nvidia-gpu-exporter` and `nvidia-smi`; `journalctl -k | grep NVRM`.

## StoreCacheDown

Fires: `up{job="store-cache"}` is 0 for 10 minutes while the host's node-exporter answers and the host is not planned
off (`homelab:node:planned_off`): black-pi's scrape of harmonia's `/metrics` on port 5000 fails. A host that is down
pages NodeExporterDown or NodeChronicNotReady instead, and TargetDown for `job="store-cache"` still fires beside it. The scraped caches are the awake ones (lenovo, acer) and msi, the
sleeping builder acer pulls from (`nixpkgs-weekly-pull@`); asus admits no host and is not scraped. While it fires it
inhibits TargetDown for `job="store-cache"`. Its `harmonia.socket` or `harmonia.service` failed is NodeSystemdUnitFailed's,
and a failed `nixpkgs-weekly-pull@` on acer, the pull from msi, is too. The Fleet dashboard's store-cache row shows it.
First: on the host, `systemctl status harmonia.socket harmonia.service` and
`curl -s -o /dev/null -w '%{http_code} %{time_total}' http://127.0.0.1:5000/nix-cache-info`; 200 there and a failed
scrape is the firewall (`sam.fleet.listeners.store-cache-<host>.from`) or the LAN.

## NodeOOMKill

Fires: `node_vmstat_oom_kill` increased in the last 15 minutes, for 2 minutes. Inhibited while UnitOOMKilled fires
for the same host, which names the unit; so it pages alone only for a kill whose journal line did not reach Loki.
First: on the host, `journalctl -k --since -1h | grep -i 'killed process'` names the process and its cgroup.
Do not: raise a `MemoryMax` before the journal shows which unit hit it.

## NodeMemoryAvailableLow

Fires: a host's `node_memory_MemAvailable_bytes` under 1.5 GB for 30 seconds. msi read 0.8 GB, then 1.3 GB, in the
last minute before its unclean restart of 29 Dec, and under 1.5 GB for 5 minutes before the one of 30 Dec (#2469), with
no OOM line in its kernel log either time.
First: `systemd-cgtop -m -n 1` on the host for the cgroup holding it (nix-daemon's builds, on msi in heavy.slice; environments.slice);
pause that work.
Do not: kill a slot's work to clear it; pause it.

## NodeMemoryStalled

Fires: `node:pressure_memory_full:ratio5m` (PSI memory full, every task stalled) over 0.5 for 15 minutes. A host
thrashing on reclaim answers its scrape and kills nothing, so NodeOOMKill stays silent.
First: on the host, `systemd-cgtop -m -n 1` and `cat /proc/pressure/memory`; the cgroup at its `MemoryHigh` or the
host short of memory is the one to pause.
Do not: kill a slot's work to clear it; pause it.

## NodeMemoryThrottled

Fires: `node:pressure_memory_some:ratio5m` (PSI memory some, at least one task stalled) over 0.8 for 15 minutes. A
cgroup held at its `MemoryHigh` reclaims itself to a crawl while the host idles: its tasks sit in state D, PSI full
stays low because other tasks run, and nothing is killed, so neither NodeMemoryStalled nor NodeOOMKill fires. The
host's PSI some is at least that of any cgroup under it. Seen on acer (#2415): a frontend build in `nix-daemon.service`
at its 4 GiB `MemoryHigh` held the gate and the deploy for an hour.
First: on the host, `systemd-cgtop -m -n 1`, then `memory.pressure` and `memory.events` (`high` counting) of the
cgroup under `/sys/fs/cgroup` at its `MemoryHigh`.
Do not: kill the build to clear it; pause it, or raise the limit at runtime with
`systemctl set-property --runtime <unit> MemoryHigh=<size>` (a deploy restarting the unit drops it) and fix the
declared value.

## UnitOOMKilled

Fires: systemd logged "A process of this unit has been killed by the OOM killer" for a system unit in the last 15
minutes (Loki's ruler on black-pi; `run-*`, `session-*` and `systemd-coredump@*` fold as the journal collector folds them). It
names the unit that NodeOOMKill only counts, and inhibits NodeOOMKill on the same host, so one kill pages once. Its `query` is LogQL, for Grafana's Explore.
Not matched: kills by systemd-oomd, and user units (their journal is not shipped).
First: on the host, `journalctl -u <unit> -b` and `systemctl show <unit> -p MemoryMax -p MemoryPeak`.
Do not: raise the unit's `MemoryMax` before its journal shows what grew.

## NodeSystemdUnitFailed

Fires: a service, socket, timer, target or path unit is in the failed state for 15 minutes; a scheduled gate's
`check-*` unit is FlakeCheckRed's. `flake-check.service` failed is the host failing to run the gate (a red gate exits
0), paged here. Not for `cluster-watchdog.service`: a failed check is how it pages, on its own topic
(cluster-watchdog-page, OnFailure).
First: on the host, `systemctl status <unit>` and `journalctl -u <unit> -b`. `systemctl reset-failed <unit>` once
the cause is fixed.
A `deploy-<host>.service` on lenovo also pages at once (`homelab.failurePages`). When main broke the host's build
(#2299, lenovo's mypy, 80 min on 27 Dec), revert the newest merge that touches the failing package (`gh pr` for that
merge, `git revert -m 1 <merge>` on a branch, one PR) rather than fix forward under a failing deploy; the factory map's
row 5 counts the hosts.

## FlakeCheckHostDeferred

Fires: the newest scheduled gate step for a host's toplevel (`gated`) has said `result=deferred` for 3 days
(`node_gated:flake_check_host_deferred:last7d`, recorded by Loki's ruler from the gate-step records): acer's gate
defers asus's and black-pi's toplevels while msi's builder window is shut, and reruns them, on the same head, at its
first run inside the window. It clears when a run builds that host. First: on acer,
`systemctl list-timers nix-builder-window.timer` and `ls -l /run/nix-builders/machines` (msi's window opening), and
`jq .green_deferred /var/lib/scheduled-gate/state.json`; if msi is up and the window open, `systemctl start
flake-check.service` gates the deferred hosts now.

## FlakeCheckRed

Fires: the newest `mode=scheduled` gate record of a host in 7 days says `result=fail`, for 5 minutes
(`node:flake_check_gate_red:last7d`, recorded by Loki's ruler from the platform records). It clears when a later
scheduled run passes, the retry of the same head included. The check units themselves never show as failed:
they are started with `--collect` and unloaded at once, and a red gate exits 0, so NodeSystemdUnitFailed stays quiet.
The description names the checks with a gate failure in 24 h (`shipping_gate_step_last_failure_timestamp_seconds`,
step `nixos-flake-check`, from lenovo's shipping metrics; #2324 row 9), and none recorded when that series is empty.
It names the heads with a failed scheduled gate record on that host in 7 days (`node_sha:flake_check_gate_failed:count7d`,
the Loki ruler's count by host and sha), none recorded when there is none. It carries `notify="coordinator"` and goes to
homelab-coordinator with no night mute (#2385); the owner page does not get it.
First: on acer, `journalctl -u 'check-*' -o short-iso --since -12h` for the failed unit, and
`jq . /var/lib/scheduled-gate/state.json` for its head, step and check, and the last green head. Rerun the check alone
in a checkout of that head: `nix build -L .#checks.x86_64-linux.<check>`, or `nix eval --raw
.#nixosConfigurations.<host>.config.system.build.toplevel.drvPath` for a `check-toplevel-<host>` unit.
Do not: edit `state.json` to clear it; a fix merged to main is what clears it.

## FlakeCheckStuck

Fires: `flake-check.service` has been activating for 4 hours. It runs its check units one at a time, each holding
the heavy-work lock only while it runs (up to 6 hours' wait per unit, each wait in its gate-step record's
`wait_seconds`), so reviews interleave and stretch the run; `TimeoutStartSec` kills it at 12 hours, and its
`ExecStopPost` stops the check units with it.
First: on acer, `just heavy-busy` for the lock's holder, `systemctl list-units 'check-*'` for the unit running now,
and `journalctl -u flake-check -n 50`.

## DeployUnitStuck

Fires: a `deploy-<host>` oneshot on the deployer has been activating for 30 minutes: waiting on
`/run/deploy/lane.lock`, a build, the target's `is-system-running --wait` or its live check (`TimeoutStartSec` kills
it later). Its `-failed`, `-reboot` and `-reboot-pending` units are left out.
First: on the deployer, `journalctl -u deploy-<host> -n 50` and `systemctl list-units 'deploy-*'`.

## FlakeCheckTimerSilent

Fires: `flake-check.timer` has not fired for 18 hours, two of its 8-hourly triggers (it fires whether or not main
moved). A timer that has never fired reads 0 and is not paged.
First: on acer, `systemctl list-timers flake-check.timer` and `systemctl status flake-check.timer`; a missing timer is
`homelab.flakeCheck.enable` off in the deployed generation.

## NixpkgsLockStale

Fires: the newest `homelab_nixpkgs_last_modified_seconds` across the hosts, the `lastModified` of flake.lock's nixpkgs
that each host's running generation was built from (`modules/homelab/monitoring/nixpkgs-lock.nix`, a textfile in the
generation itself), is over 21 days old for an hour. The newest wins, so a host asleep on an old generation does not
fire it; no host serving the series does not fire it either.
First: `nix flake metadata --json | jq .locks.nodes.nixpkgs.locked` on main for the lock's date; if main is fresh, a
deploy has not taken it (`journalctl -u 'deploy-*'` on lenovo); if not, the weekly nixpkgs update is stuck.

## ForkBehindUpstream

Fires: a fork we run (`run = true` in `lib/forks.nix`) has `fork_behind_commits` above 0 on its patch branch against
its parent's default branch, and `fork_last_sync_timestamp_seconds`, the last time the branch is known to have held all
of upstream, is over 14 days old, for an hour. Lenovo's `fork-metrics.service` (`modules/homelab/fork-metrics.nix`,
hourly) reads both from GitHub's compare API: while behind, the sync time is the later of the merge base's committer
time and that of the oldest upstream commit the branch lacks (commit dates are not topological, so this can be older than the true sync and fire early, never late); when not behind, the
run's own time. A fork the collector could not read has no series and fails the unit (NodeSystemdUnitFailed, also on a
timeout), so it does not fire this.
First: `gh api 'repos/sammasak/<fork>/compare/<patch branch>...<parent owner>:<default branch>' --jq '{behind: .ahead_by, ahead: .behind_by}'`
(the collector's own compare),
then merge the parent's default branch into the patch branch by a PR on the fork (a merge, never a rebase); a conflict
gets a ticket naming the patch it hit.

## FactoryPrReadyToMerge

Fires: `factory_pr_ready_timestamp_seconds` (pkgs/factory-outcomes on lenovo, every 5 min) says an open, non-draft PR's
newest `Grade: N/10 (head <sha>)` verdict on its current head is 9 or more, GitHub calls it `MERGEABLE` (not
`CONFLICTING` or `UNKNOWN`), its repository is read as not paused (no open issue labelled `agent:pool-pause`, the
whole issue list read: `factory_repo_paused` 0), no review claim on it is open (a `Slot:`/`Job: review` comment with
no `Done:` or `Timeout: <slot>` after it, #2397), and that verdict is over 15 min old. A push, a lower verdict on the
head, a conflict, a pause or a new review claim clears it; so does the merge. A failed GitHub read (`factory_outcomes_source_failed`)
drops the series, so the alert resolves rather than stays. Each PR is its own Alertmanager group (repo, pr), so its
page goes out 30 s (group_wait) after it fires, about 16 min after the verdict by day, whatever else is paging; the
shipping night mute (19:00 to 07:30 UTC) holds it until morning. A merge clears it within one exporter run, one
scrape and one group_interval (about 11 min).
First: the PR's narrow check on that head; merge with `gh pr merge` from the coordinator (rule 2), or say on the PR why not.

## FactoryNotLiveOnHost

Fires: a nixos-config merge after `--await-since` (#2042's merge, 25 Dec) awaits live on a scheduled host its files
reach (`homelab.deployUnits.hosts` with inside-names probes: acer-swift, black-pi; a merge whose files are all hostless
or under `hosts/<dir>/` reaches the hosts of those dirs alone, #2073; a module or package only one host imports, `OWNED`, reaches that host, #2268), deployed there (`factory_pr_deployed_timestamp_seconds`) over 2 h ago or
merged over 4 days ago. Only the PR's own reading clears it on a host: a `Live: PASS (<sha>) <host>` line on the PR,
or a `pass` of the Live-check its body names in `/var/lib/deploy/<host>.live` on lenovo (written by the deploy unit,
#1972). Generic inside-names probes passing do not. A `Live: FAIL` or a text-only `Live: PASS (<sha>) none` line
settles it on every host. A merge whose files no host's closure reads (docs, top-level Markdown, tests, lint scripts, fixtures,
`flake-modules/*-check.nix`, rule tests, ratchet allow files: `HOSTLESS` in `pkgs/factory-outcomes/factory_outcomes.py`)
awaits live nowhere. It fires once per host with the count of such PRs and the oldest awaiting live there (#2026).
First: `journalctl -u deploy-<host>` on lenovo (skipped, failed or waiting for a reboot) and that host's `.live` entry
for the PR; then take the reading and post the `Live:` line.

## FactoryStateOverLimit

Fires: for 15 min, `factory_state_oldest_seconds` (pkgs/factory-outcomes on lenovo) says the oldest item of herman,
nixos-config or skills in a work-item state has waited over twice that state's limit in
pkgs/factory-machine/table.json (`states`; for running the largest of its `sizes`, 120 min), each state the exporter
ages (`ITEM_STATES`: not untriaged or unlinked, which an item enters first).
modules/homelab/monitoring/rules/factory.nix renders the rule from the table, so every state with a limit has a term
and a changed limit moves the threshold. One alert per repo and state, not per item, to homelab-improvements and not
to the owner. Other repositories are left out: paddock holds a review item days old that would fire for ever. The
series has no class label, so a `needs-owner`, `epic` or `tracking` hold older than 14 days fires the hold alert too,
though the exporter gives those no limit: read `factory_state_items{state="hold"}` and the repo's holds.
First, by `state`:
- review: `gh pr list -R sammasak/<repo>` for the PR with no `Grade:` on its head, and a reviewer on a free slot.
- merged_not_live: the FactoryNotLiveOnHost runbook above.
- ready: no slot took it; read FactoryReadyUnclaimed and `factory_slots`.
- running: the claim is past the picker's `Timeout:`; read the slot and its host's power window.
- fix: the newest grade on the head is under 9; start a fix job.
- mergeable: merge it under rule 2 (FactoryPrReadyToMerge), or say on the PR why not.
- hold: read its reason; clear it and relabel ready, close it with `Drop:`, or record the owner gate.

## FactoryPinBehind

Fires: `factory_pin_behind_seconds` says a repository that ships by a nixos-config pin (a root input of flake.lock on
main: herman, skills, devenv-platform, paddock) has a PR merged over 3 days ago, after the pinned commit's
`lastModified` and not that commit, so the merge reaches no host. A pin bump that contains it clears it; a failed read
of the lock is FactoryOutcomesIncomplete (`source="flake-lock"`).
First: `nix flake metadata --json | jq .locks.nodes.<input>.locked` on main against the repository's main, then a
nixos-config PR that bumps the input.

## FactoryOutcomesStale

Fires: `factory_outcomes_last_run_timestamp_seconds` on lenovo is over 20 min old; the timer writes it every 5 min.
While it fires, FactoryPrReadyToMerge, FactoryNotLiveOnHost and FactoryPinBehind read the last textfile and neither
fire nor clear on news.
First: `systemctl status factory-outcomes.timer factory-outcomes` and `journalctl -u factory-outcomes` on lenovo (a gh
login gone, the unit's MemoryMax, a hung `gh api`).

## FactoryMapSeriesAbsent

Fires: for 15 min at least one of the series the factory map always reads has had no sample at all (`absent()`), so
its cards and tables say "no data". FactoryOutcomesStale does not cover this: it compares a stamp that exists. All
eight absent: node-exporter on lenovo is not scraped, or the textfile is gone. Only the `factory_state_*` ones: no
repository was read whole in the last run. Only `factory_slots`: the slots file or the Prometheus query failed.
First, coordinator: the alert's query lists the series that are present. Then `systemctl status factory-outcomes
prometheus-node-exporter` and `journalctl -u factory-outcomes` on lenovo. The list of series is held to the map by
`checks.x86_64-linux.grafana-dashboards`.

## FactoryPickStale

Fires: `factory_pick_last_success_timestamp_seconds` on lenovo is over 10 min old; the picker's `--stamp` writes it
after each tick that succeeded, every 5 min, and a tick takes at most 150 s, so at least one tick failed or did not run
(#2324 row 6: a tick exited 1 on a slow /exit for 3 ticks). In the 3 days to 28 Dec the age passed 10 min for 25
minutes in all and never passed 15 min.
First: `systemctl --user status factory-pick.timer factory-pick` and `journalctl --user -u factory-pick` on lenovo (a
`herdr --machine` call or `gh` exiting non-zero, the unit's MemoryMax).
It goes to homelab-improvements, not the owner page, so the night mute does not hold it.

## FactoryPickPastDeadline

Fires: `factory_pick_ticks_past_deadline_in_a_row` on lenovo is 2 or more, so two ticks in a row ran over the
picker's 150 s deadline. `--stamp` adds 1 to the stamp's last value on a late tick and writes 0 on a tick inside the
deadline, so a gap between ticks (a tick over 5 min skips the timer's next elapse) does not reset it;
`factory_pick_ticks_past_deadline_total` counts every late tick and `factory_pick_tick_duration_seconds` holds the last
tick's length. On 26 Dec a pane's test and mutation runs on lenovo did this to every tick for 15 min (#2216).
First: `node_load1` and `systemd-cgtop` on lenovo; move the pane's builds and tests to msi or acer. The unit's
CPUWeight is 8 times herdr.service's, so with load low read the tick's journal for a slow `gh` or `herdr --machine`
call, and `memory.pressure` of user.slice.
It goes to homelab-improvements, not the owner page.

## FactoryOutcomesIncomplete

Fires: for 30 min, `factory_outcomes_source_failed` (the repository's GraphQL read failed; for `prometheus`, a slot
query failed, so the slots are not counted) or
`factory_outcomes_source_truncated` (`--max-pages` stopped before the window's start; for `<repo>-issue-timeline`,
an issue's label timeline passed the 100 items the exporter reads, and that issue is left out) is 1 for one `source`.
That repository's `factory_*` series are missing or cut short, so its alerts can resolve on missing data.
First: `journalctl -u factory-outcomes` on lenovo for the gh error; for a truncation raise `--max-pages` in
modules/homelab/factory-outcomes.nix or shorten `--days`; for a timeline cut, find the issue with over 100 label, close
and reopen events; it is left out of the series.

## FactoryReadyUnclaimed

Fires: for 15 min, a picker slot that takes an implement job is free (`factory_free_slots{kind="implement"}`, so not
asus's light-review dev1, #2624) while an issue in a repository the picker
reads (herman, nixos-config, skills) is labelled ready (`factory_state_items{state="ready"}`): the label-driven picker
factory-pick on lenovo has not claimed it. It also fires while the picker holds implement and fix back at the WIP limit
(rule 7): its description names that count, the merged PRs with a host's `factory_pr_awaiting_live_timestamp_seconds`
as the picker counts them, and the hosts that hold them, so a host that cannot deploy (black-pi at night, 27 Dec) is
named. It goes to homelab-improvements, not the owner page.
First: `journalctl --user -u factory-pick` on lenovo; at the limit, deploy and read live the host that holds the oldest
row.

## FactoryQueueEmpty

Fires: for 15 min no item in herman, nixos-config or skills is ready, running, review, fix or mergeable
(`factory_state_items`), while factory-outcomes wrote all three repositories and its last run
(`factory_outcomes_last_run_timestamp_seconds`) is under 15 min old, so a dead or partial exporter does not read as
done. It keeps firing for 15 min after the condition drops, so one exporter run that misses a repository does not end
the episode and page again. The summary names the issues on hold. It goes to homelab-owner, muted at night, and repeats
only after 120h, Alertmanager's notification-log retention. A newly filed issue counts once triage labels it ready: the
exporter writes no untriaged or unlinked series, and an open PR counts only through its linked issue's state.
First: file new work, or take an issue off hold; if work exists, read `journalctl -u factory-outcomes` on lenovo.

## FactoryStateUnassigned

Fires: for 10 min, the oldest item in ready (over 15 min) or fix (over 60 min) of a picker repository has no
`worker_task_info` naming it (`factory_state_unassigned_oldest_seconds`) while a picker slot that takes that state's
job kind (implement, fix) is free (`factory_free_slots`). Review is FactoryReviewUnclaimed. Who acts: the coordinator reads why
the picker skipped it; the picker is what should have assigned it. The age is the item's time in its state, not
since its last claim ended. Like FactoryReadyUnclaimed it also fires for ready and fix while the picker holds implement
and fix back at the WIP limit (rule 7). It goes to homelab-improvements, not the owner page.
First: `journalctl --user -u factory-pick` on lenovo, then the item's last `Slot:` comment.

## FactoryReviewUnclaimed

Fires: for 5 min, the oldest open linked PR of a picker repository with no counted grade on its head has had no
`Job: review` claim for over 20 min (`factory_state_unassigned_oldest_seconds{state="review"}`), free review slot or
not: on 27 Dec #2317 waited 80 min and #2303 60 min with every slot busy, which FactoryStateUnassigned's free-slot
condition never saw. Review is never held by rule 7. Who acts: the coordinator starts a reviewer that did not write
the diff, until the picker takes review before implement and fix (asked on #2324). It goes to homelab-improvements.
First: `gh pr list --repo sammasak/<repo> --state open`, the PR's last `Grade:` and `Job: review` comments.

## FactoryFleetSkew

Fires: for 90 min, the deploy records on lenovo (`/var/lib/deploy/<host>.sha`) of the picker slot hosts name more than
one sha (`factory_slot_host_deployed_info`). A host with no record is left out. Who acts: the coordinator, by deploying
origin/main to the host that is behind. msi's deploy timer runs 09:10 to 18:55 on weekdays and 11:10 to 18:55 at
weekends (09:10 to 18:55 every day while msi is on duty), so a merge after that skews acer and msi until a hand deploy; msi
still works as a slot overnight on the older sha, which is the hazard.
It goes to homelab-improvements.
First: `just deploy HOST` on lenovo for the host behind, then its `deploy-HOST.service` journal.

## FactoryBranchWithoutPr

Fires: for 5 min, a branch under `refs/heads/pool/` of a `--repos` repository holds commits its default branch lacks,
is the head of no pull request (any state) at its tip commit, and its head commit is over 30 min and under 14 days old
(`factory_pool_recent_branch_without_pr_oldest_seconds`; all ages: `factory_pool_branch_without_pr_oldest_seconds`,
`factory_pool_branches_without_pr`). Older strays stay counted there but no longer fire it, so it shows new ones and no
branch need be deleted (#2319). A worker pushed and opened no
PR: one with no gh sat 5 h (#2091). Only pool branches count, so the owner's own branches never fire it. Who acts: the
coordinator, by opening the PR from the branch, until the outbox relay of #2091 does. A failed or cut read is
`factory_outcomes_source_failed` or `_truncated` with source `<repo>-branches`. It goes to homelab-improvements.
First: `gh api repos/sammasak/<repo>/branches --paginate -q '.[].name' | grep '^pool/'`, then
`gh pr create --repo sammasak/<repo> --head <branch>` with `Closes #N` of the issue the branch names.

## FactorySlotStuck

Fires: for 15 min (#2324 row 2: a slot with leftover work and no pane sat 81 min), a slot holds work entries with no live claim (`factory_slots{state="stuck"}`) and its guest's CPU
over 15 min (`worker_cpu_usage_nanoseconds`, CPUUsageNSec of `container@<slot>`) stayed under 0.05 cores, or has no
reading: it gets no job until worker-reset empties it. A guest still working, such as a worker waiting on its own
background subagent, counts as busy, and so does one with a process that has the heavy-work lock open
(`worker_heavy_lock_open`, waiting for the lock or holding it while the host's nix-daemon builds, #2073). It carries
`notify="coordinator"` and goes to homelab-coordinator with no night mute (#2385), not the owner page.
First: read that slot's `worker_work_entries`, then run worker-reset on that slot.

## FactoryDeployBatchFailed

Fires: on the first evaluation of `node_sha:deploy_failed:count30m`, the Loki ruler's count of `kind="deploy"` platform
records with `result=fail` in 30 min, by target host (`node`), batch head (`sha`) and the unit's `SERVICE_RESULT`
(`reason`). `deploy-due --record-failure` writes that record when `deploy-<host>.service` on lenovo fails (#2385). It
resolves 30 min after the last failed record. It carries `notify="coordinator"` and goes to homelab-coordinator, the
topic that starts a coordinator session, with no night mute; the owner page does not get it.
First: `journalctl -u deploy-<host>.service -n 80` on lenovo for the failed step, fix it on main, then
`just deploy <host>`.

## FactoryNoDelivery

Fires: for 4 h, a picker slot is busy (`factory_slots{state="busy"}`) while `factory:verified_deliveries:count24h`
(the `factory.measures` group: repo and pr pairs with a `factory_pr_verified_live_timestamp_seconds` in 24 h, 0 when
none) has not risen. A delivery ageing out of the window lowers the count and does not restart the 4 h; a new one does.
The shipping night mute holds it, so it pages by day only.
First: `factory_state_items` by state for where the work waits (review, mergeable, merged_not_live), then the
FactoryPrReadyToMerge and FactoryNotLiveOnHost runbooks above.

## FactoryThroughputLow

Fires: for 6 h, `factory_prs_delivered_24h` (deploy-repository PRs whose delivery finished in 24 h) summed is under
half its own `avg_over_time` over 7 days, while `factory_outcomes_last_run_timestamp_seconds` is under 20 min old. The
ratio is `throughputLow` in `modules/homelab/monitoring/rules/factory.nix`, which also draws the line on the
throughput page (`/d/factory-throughput`). A stale exporter holds it off: FactoryOutcomesStale covers that.
First: open the throughput page over 7 days and find the panel that fell with Delivered (busy slots, ready items,
waiting past a limit, lead time, quotas), then take that panel's alert runbook.

## FactoryFixRoundsOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item fix head_pushed row than 3 times the items
dispatched (work-item ready implement), floored at 1: at least one went past the row's bound (3 fix rounds,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and factory-outcomes observes this row, so it is counted today. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="fix",event="head_pushed"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) or vector(0), 1)`,
then find the item with the most fix rounds (the most Grade: comments on its PR), then park it or hold it with a
comment naming why it loops.

## FactoryMergeableReviewOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item mergeable head_pushed row than 3 times the
items dispatched (work-item ready implement), floored at 1: at least one went past the row's bound (3 pushes after a
passing grade, `pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The
counter has a series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and factory-outcomes observes this row, so it is counted today. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="mergeable",event="head_pushed"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) or vector(0), 1)`,
then find the PR whose head moved most after a 9/10 grade, then merge it on its graded head or hold it.

## FactoryProofOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item mergeable prove row than 3 times the items
dispatched (work-item ready implement), floored at 1: at least one went past the row's bound (3 proofs,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and the picker owns this row but fires no edge for prove, so it has no series
today and this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="mergeable",event="prove"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) or vector(0), 1)`,
then find the PR proved most often and read why its proof did not lead to a merge, then merge it or hold it.

## FactoryImplementOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item ready implement row than 3 times the items
triaged to ready (work-item untriaged close to ready), floored at 1: at least one went past the row's bound (3
implement dispatches, `pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under
it. The counter has a series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile; the picker fires this row and the triage row, so both are counted today. An
item labelled ready by hand skips triage and is not in the denominator, so many of those can fire it early. It goes
to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="untriaged",event="close",to="ready"}[7d])) or vector(0), 1)`,
then find the item dispatched most often (the most claims on its issue), then hold it with a comment naming why its
runs do not finish.

## FactoryReviewClosedOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item review closed row than 2 times the items
dispatched (work-item ready implement), floored at 1: at least one went past the row's bound (2 closed PRs,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and the coordinator owns this row and fires no edge, so it has no series today
and this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="review",event="closed"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) or vector(0), 1)`,
then find the issue with the most closed PRs, then rewrite its scope or hold it.

## FactoryHoldReleasedOverBound

Fires: in 7 days `factory_transition_total` rose more on the work-item hold released row than 3 times the items
dispatched (work-item ready implement), floored at 1: at least one went past the row's bound (3 releases,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and factory-outcomes observes this row, so it is counted today. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="hold",event="released"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="work-item",from="ready",event="implement"}[7d])) or vector(0), 1)`,
then find the item released from hold most often, then leave it on hold until the owner decides it.

## FactorySlotOffOverBound

Fires: in a day `factory_transition_total` rose more on the slot free host_off row than 1 times the slots
(factory_slots), floored at 1: at least one went past the row's bound (1 host_off per slot per day,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and the coordinator owns this row and fires no edge, so it has no series today
and this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="slot",from="free",event="host_off"}[1d])) / clamp_min(sum(factory_slots{job="node-exporter"}) or vector(0), 1)`,
then read the slot hosts' power windows and deploy journals for the host that goes off by day, then fix its window or
its power.

## FactoryLiveUnknownOverBound

Fires: in 7 days `factory_transition_total` rose more on the delivery deployed live_unknown row than 3 times the
deliveries merged (delivery [*] merge), floored at 1: at least one went past the row's bound (3 unknown live readings,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, so this row is not counted and
this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="deployed",event="live_unknown"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="[*]",event="merge"}[7d])) or vector(0), 1)`,
then find the delivery whose live reading stays unknown, then fix its probe or read it live by hand.

## FactoryCanaryHeldOverBound

Fires: in 7 days `factory_transition_total` rose more on the delivery merged canary_held row than 3 times the
deliveries merged (delivery [*] merge), floored at 1: at least one went past the row's bound (3 canary holds,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, so this row is not counted and
this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="merged",event="canary_held"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="[*]",event="merge"}[7d])) or vector(0), 1)`,
then find the delivery the canary holds most often, then read the canary host's deploy journal and revert or fix it.

## FactoryDeployRetryOverBound

Fires: in 7 days `factory_transition_total` rose more on the delivery deploy_failed deployed (to staged and to
deployed) row than 2 times the deliveries merged (delivery [*] merge), floored at 1: at least one went past the row's
bound (2 deploy retries, `pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under
it. The counter has a series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, so these rows are not counted and
this alert stays silent until it does. deploy-due fires a retry from `merged` (`pkgs/deploy-due/deploy_due.py`), never from `deploy_failed`, so this row
waits on that too. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="deploy_failed",event="deployed"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="delivery",from="[*]",event="merge"}[7d])) or vector(0), 1)`,
then find the host whose deploy fails most often in its deploy unit's journal on lenovo, then fix the failure or
revert the delivery.

## FactoryImprovementHeldOverBound

Fires: in 7 days `factory_transition_total` rose more on the improvement held released row than 3 times the
improvements filed (improvement [*] filed), floored at 1: at least one went past the row's bound (3 releases,
`pkgs/factory-machine/table.json`). The sum can miss one looping among many that stayed under it. The counter has a
series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile, and the coordinator owns this row and fires no edge, so it has no series today
and this alert stays silent until it does. It goes to homelab-improvements.
First: `sum(increase(factory_transition_total{job="node-exporter",machine="improvement",from="held",event="released"}[7d])) / clamp_min(sum(increase(factory_transition_total{job="node-exporter",machine="improvement",from="[*]",event="filed"}[7d])) or vector(0), 1)`,
then find the improvement released from held most often, then drop it or leave it held until the owner decides it.

## FactoryUnlinkedPr

Fires: `factory_transition_total` rose on the work-item unlinked unlinked row in the last hour. The row's bound is 1x:
the picker fires it once per PR, when it posts `Unlinked:` on a PR that names no issue, so any rise is the bound. The
counter has a series only for the rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item
rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due
fires the delivery rows to its journal only, with no textfile; the picker fires this row (`pkgs/factory-pick/factory_pick.py`, the `Unlinked:`
comment), so it is counted today. It resolves an hour after the last rise. It goes to homelab-improvements.
First: the PRs with an `Unlinked:` comment from the picker; add `Refs #N` (or `Closes #N`) of their issue to each
body, or close it.

## FactoryLoopAtBound

Fires: in the last hour `factory_transition_total` rose on a row that is a loop's exit at its bound
(`pkgs/factory-machine/table.json`): work-item running timeout and fix timeout (90 min), slot working timeout and dead
timeout (90 min), work-item fix park (3x), work-item review grade to hold (rounds_spent, 3x), the six work-item `hold`
rows (3x) and slot closing stuck (2x). One alert per machine, from and event. The counter has a series only for the
rows the picker fires (`by="picker"`, `pkgs/factory-pick/factory_pick.py`) and the work-item rows factory-outcomes observes (`by="exporter"`, its `OBSERVED` in `pkgs/factory-outcomes/factory_outcomes.py`); deploy-due fires the delivery rows to its journal only, with no textfile: today that is
work-item running timeout, work-item fix park, slot working timeout and slot closing stuck; the other rows have no
series, and their part of this alert stays silent until they do. It resolves an hour after the last rise. It goes to
homelab-improvements.
First: `sum by (machine, from, event) (increase(factory_transition_total{job="node-exporter",machine=~"work-item|slot",event=~"timeout|park|stuck|hold"}[1h]) or increase(factory_transition_total{job="node-exporter",machine="work-item",from="review",event="grade",to="hold"}[1h]))`,
then the item's issue and PR or the slot's `worker_work_entries`, and why its loop did not finish.

## FactorySlotItemMismatch

Fires: in the last 24 h `factory_slot_item_mismatch_total` rose for a picker slot: factory-outcomes counts, per slot,
each free-to-free cycle whose closing item differs from the item the picker launched it for, and
`factory_slot_item_mismatch_info` names the newest such cycle (launched, closed, start), which the alert joins to
name both items and the cycle's start. Every picker slot has a counter at 0, so a slot with no mismatch is silent;
a rise with no info series for that slot is silent too. No `for:`: it fires on the first evaluation after the rise
and resolves 24 h after the last one. It goes to homelab-improvements.
First: `increase(factory_slot_item_mismatch_total{job="node-exporter"}[24h]) or factory_slot_item_mismatch_info{job="node-exporter"}`,
then the slot's claim, `Done:` and `Freed:` comments on both issues and its pane, and the dispatch or prompt that
pointed it at the other item.

## FactoryCanScaleUp

Fires: for 15 min, `factory:scale_demand` is 1 (`factory:issue_to_claim_seconds:p50_24h` or the oldest open ready
item over 30 min, and `factory:slots_busy:ratio` over 0.8 for a full 2 h of samples) and the host's
`factory:host_scale_verdict` is 1: its `factory_host_slot_headroom` is at least 1 and its memory pressure (some) is
under 10 %. Capacity is floor(min(memory budget / peak slot memory, core budget / p95 slot cores)), the budget being the
host's total less its own services' p95 (`modules/homelab/monitoring/rules/capacity-verdict.yaml`); `resource` names
the smaller. A slot's cost is the host's costliest slot, by 24 h peak memory (one `nix` evaluation in a slot reaches 8 GiB, #2062)
and p95 cores, or the fleet's for a host with slots but no reading yet, at least 256 MiB and 0.1 core. Model quota is not read yet. Any host at scale down makes the fleet verdict scale down.
Info: it reaches no one, it shows on the factory map's Capacity row.
First: the Capacity row on `/d/factory-map`, then add a slot on that host.

## FactoryOverCommitted

Fires: `factory:host_overcommitted` holds for the host: `resource="memory"` when memory pressure (full) stayed over
5 % for 10 min, `oom` when a slot pool had an OOM kill in the last hour, `heavy-lock` when a heavy-lock waiter waited
over 20 min in the last hour (its sampled maximum, not a p90). A host with a reason is scale down in
`factory:host_scale_verdict`, as is one whose configured slots exceed its capacity, which does not fire this. Info.
First: `factory:host_scale_input{node="<host>"}`, then hold new work on that host or remove a slot.

## FactoryHeavyLockWait

Fires: for 5 min, a process on a host has waited over 20 min for `/run/work-locks/heavy-work.lock`
(`worker_heavy_lock_wait_seconds{waiter}` from `scripts/worker-metrics.py`; `host` is the host's own processes, a slot
name a guest's). FactoryOverCommitted reads the same wait but is info and pages no one; this one goes to
homelab-improvements. On 27 Dec grades came 30 to 80 min after a ready head, with 7 waiters on acer. The holding slot
is `node:heavy_lock_holder{slot}`, one series per holding slot ("not known" when more lanes are held than slots can be named),
the limits page's "Held by" column.
First: `lslocks | grep heavy-work` on that host for the holder's pid, `ps -o pid,etime,args -p <pid>`; then run a
waiting review's check on another host, or stop a build that can wait.

## LocalLaneRescueHigh

Fires: for 30 min, one served model's share is under 30 % with at least 10 tasks in 7 days (#807). The served model is
the model Paddock reported for the run (the `served_model` field, the arm `modules/homelab/paddock-arms.nix` serves).
The share is `served_model:pi_ticket_local_reviewed:count7d` over `served_model:pi_ticket_local_tasks:count7d`, both
recorded by Loki's ruler on black-pi from pi-ticket's `issue_outcome` events. It resolves only once that model's 7-day
count is under 10 or its share is 30 % or more, up to 7 days after its last local task: stopping the lane does not
clear it, and the `team: shipping` route repeats it every 12 h by day. Once the lane is off, silence it for 7 days in
black-pi's Alertmanager, matching `alertname` and `served_model`.
Counted: events with `lane=local` and a served model. Left out: outcome `later` (the runner was unavailable and the
issue was requeued), records without a served model (blocked before Pi ran), blocks at gates `stale`, `push`, `pr` and
`internal` (pi-ticket, git or GitHub failures after a green G3, not the model's), and `pi-ticket --on pool` runs
(`lane=pool`). G2 is the runner's check inside the guest and G3 is acer's independent check of the parked branch. The
local lane never falls back to hosted inference, so outcome `review` or `review-flaky` (G2 and G3 green, a draft PR)
is a task finished without rescue, and a task blocked at G2 or G3 needs a hosted agent. `status` is only the runner's
G2 result: a task blocked at G3 carries `status=passed`. #807 defines the share on merged tasks, but `issue_outcome`
has no merge field, so the share counts drafts, not merges (devenv-platform#199). pi-ticket pushes each outcome once,
best effort (acer's `runs.jsonl` marks a failed push `outcome_push: false`), so both counts are lower bounds.
First: the LLM dashboard's local-lane table, which counts the last 7 days and shows every gate the model's blocked
tasks stopped at. If most blocks are at G2 or G3, stop dispatching `pi-ticket --local` while that arm serves: set
`sam.pi.pollRepos = [ ]` to stop the timers (docs/pi.md) and run no manual `--local` ticket. If most are at `stale`,
`push`, `pr` or `internal`, fix that cause instead. Keep a model on the lane while its 7-day share holds 50 % after 20
tasks; that is a review rule, and no alert holds it.

## NodeSystemdCollectorFailed

Fires: the host's node-exporter answers but `node_scrape_collector_success{collector="systemd"}` is 0 for 10
minutes. A host that is down or asleep serves no series and is TargetDown's or HostExpectedOff's, not this one's.
Blind while it fires: every `node_systemd_unit_state` series of that host, so NodeSystemdUnitFailed and
ShuntCollectorStale's failed-unit leg cannot fire for it.
First: on the host, `journalctl -u prometheus-node-exporter --since -30m | grep systemd` for the collector's error,
then `systemctl status dbus` and `busctl --system list` to see whether D-Bus answers.
Fix: what the error names, then `systemctl restart prometheus-node-exporter`. If D-Bus itself does not answer,
reboot the host in a quiet moment; do not restart dbus in place, which drops every client on the bus. The alert
resolves at the next scrape that succeeds.

## NodeTemperatureHigh

Fires: black-pi's `cpu-thermal` zone reads 85 °C or more for 15 minutes.
First: the Hosts dashboard's temperature panel; check the Pi's fan and airflow.

## NodeHwmonTemperatureHigh

Fires: a host's hottest hwmon sensor above 92 °C for 10 minutes, leaving out a sensor whose own critical mark is
105 °C or more (msi's, which reads about 102 °C through a gate; NodeCpuThrottlingHigh still covers it).
First: the Hosts dashboard's heat row, temperature; `machinectl list` on the host.

## NodeCoreTemperatureNearTrip

Fires: a host's hottest `platform_coretemp` sensor above 95 °C for 3 minutes, among the sensors
NodeHwmonTemperatureHigh leaves out (critical mark 105 °C or more: msi's), plus any with no critical mark, which
then fires both. msi reset uncleanly at
99 °C on 29 Dec (#2469).
First: `systemd-cgtop -n 1` and `machinectl list` on the host; pause the build or slot driving it.
Do not: kill a slot's work to clear it; pause it.

## NodeCpuThrottlingHigh

Fires: a host's summed core throttle rate (`homelab:node:cpu_core_throttles:rate5m`) above twice its 7 day mean plus
10/s for 15 minutes.
First: `grep . /sys/devices/system/cpu/cpu*/thermal_throttle/core_throttle_count` and `machinectl list` on the
host; the Hosts dashboard's throttle panel against its slot count.

## NodeFanStuck

Fires: every fan sensor of a host reads 0 rpm (65535, the thinkpad sensor's read error, left out) while its hottest
sensor is above 80 °C, for 5 minutes. Only lenovo and msi expose a fan.
First: `grep . /sys/class/hwmon/hwmon*/fan*_input` on the host (lenovo: `cat /proc/acpi/ibm/fan`); check the fan
before work lands on it.

## GpuThermalThrottling

Fires: the GPU reports hardware thermal slowdown for 10 minutes.
First: the GPU dashboard's temperature, fan and power panels; `nvidia-smi -q -d TEMPERATURE,PERFORMANCE` on the host.

## PaddockDecodeSlow

Fires: inside asus's power window, a Paddock arm's 30-minute median time per output token is over 1.3 times the stable arm's 7-day median (the stable arm of `modules/homelab/paddock-arms.nix`), for 30 minutes; armed once 24 half-hour windows in 7 days had stable traffic. Quiet at night and while asus is off as planned.
First: the LLM dashboard's Model row for that arm (time per output token, waiting and running, KV pages) and its GPU power and temperature; an experiment arm this slow fails the A/B promotion rule (nixos-config#1483).

## DnsDown

Fires: `homelab_dns_up` is 0 for 5 minutes: AdGuard on the DNS host does not answer its control API.
First: on the DNS host, `systemctl status adguardhome` and `journalctl -u adguardhome -b`.

## DnsStatsStale

Fires: `adguard.prom` has not been rewritten for over 5 minutes, for 10 minutes, so DnsDown is blind.
First: on the DNS host, `systemctl list-timers adguard-textfile` and `journalctl -u adguard-textfile`.

## InsideNamePublic

Fires: black-pi's blackbox probe asked a public resolver (1.1.1.1) for an inside name (`prometheus.fleet.sammasak.dev`)
and got records for 15 minutes. The inside names carry no Authentik, so only lenovo's AdGuard may answer them.
First: `dig @1.1.1.1 prometheus.fleet.sammasak.dev`, then the sammasak.dev zone at Cloudflare for a record or wildcard
under `fleet.sammasak.dev`; delete it.

## RootFilesystemLow

Fires: under 3 GiB free on `/` for 15 minutes.
First: on the host, `df -h /` and `du -xsh /var/lib/* /nix/store 2>/dev/null | sort -h | tail`. On black-pi,
Prometheus is capped at 1500MB; check `/var/lib/loki`.
Do not: delete Loki or Prometheus data by hand; `nix-collect-garbage` only with the owner.

## LokiIngesterDown

Fires: Loki on black-pi exports no ingester metric, or its scrape target is down, for 5 minutes. New logs are not
persisted.
First: on black-pi, `systemctl status loki` and `journalctl -u loki -b`.

## JournalEntriesDropped

Fires: `homelab_journal_writer_dropped_entries_total` rose in the last 15 minutes on a host whose node-exporter
answers, for 5 minutes. Those journal lines are not in Loki. `reason` is Alloy's own (`rate_limited`,
`queue_is_full`, `ingester_error`, `line_too_long`, `stream_limited`, else `other`).
First: on the host, `journalctl -u alloy --since -30m`; on black-pi, `journalctl -u loki --since -30m` for the
rejection's side of a `rate_limited` or `ingester_error`.
Do not: raise Loki's limits before the journal shows which stream hit them.

## JournalMetricsStale

Fires: the host's last journal-metrics collection failed (`homelab_journal_metrics_collection_success` 0), is over
180 seconds old, or the host is up with no `journal.prom` at all, for 10 minutes, so JournalEntriesDropped is blind
there. A host that is off has no series and does not fire.
First: on the host, `systemctl status journal-metrics.timer journal-metrics alloy` and `journalctl -u journal-metrics -n 20`.

## BackupStale

Fires: `time() - homelab_backup_last_success_timestamp_seconds` is over 36 hours for 10 minutes. Every job is a daily
timer, so one run has failed, been skipped or not run. The timestamp exists only after a recorded success, and
`backup.prom` is on tmpfs: a backup with no record is BackupNeverRecorded, a stale or missing collector
BackupCollectorStale.
First: on the host, `systemctl list-timers <backup>`, `systemctl status <backup>` and `journalctl -u <backup> -n 50`.
Do not: start a production backup by hand only to clear the alert; let the timer run once the cause is fixed.

## BackupNeverRecorded

Fires: `homelab_backup_metadata_available` is 0 for 36 hours: the collector finds no valid `success.json` for that
backup. The job has not completed since it was instrumented, or its post-success record step (an `ExecStartPost` whose
failure systemd ignores) did not write.
First: on the host, `journalctl -u <backup> -n 50` for the run and the `backup-metrics record` line after it;
`ls -l /var/lib/backup-metrics/<backup>/`.
Do not: write `success.json` by hand.

## BackupCollectorStale

Fires: the backup-metrics collector's last completed scan is over 900 seconds old, or acer or lenovo is up with no
`backup.prom` at all (it is on tmpfs, so a collector that never ran since boot leaves nothing), for 15 minutes.
First: on the host, `systemctl status backup-metrics.timer backup-metrics` and `journalctl -u backup-metrics -n 20`.

### Drill: a blind collector

A live fire and resolve of a monitoring-blindness alert through the real rule, Alertmanager and ntfy, with nothing
real made blind: black-pi runs no backup, so a synthetic collector series there fires BackupCollectorStale for
`node="black-pi"` alone, and no other rule reads that metric. The `backup.yaml` rule test runs these steps in promtool;
the `alert-fire-resolve` VM check proves the page's format. Run it in the daytime and say so first: it pages once.

1. As root on black-pi, write the series an hour stale (node-exporter reads only `*.prom`):
   `ssh -t black-pi 'printf "homelab_backup_collector_last_success_timestamp_seconds %d\n" $(( $(date +%s) - 3600 )) | sudo tee /run/node-exporter-textfile/synthetic.tmp >/dev/null && sudo mv /run/node-exporter-textfile/synthetic.tmp /run/node-exporter-textfile/synthetic.prom'`
2. Within a minute, `time() - homelab_backup_collector_last_success_timestamp_seconds{node="black-pi"}` reads about
   3600 at `http://prometheus.fleet.sammasak.dev:9090/graph`, and `http://prometheus.fleet.sammasak.dev:9090/alerts` shows BackupCollectorStale
   pending for black-pi.
3. After 15 minutes it fires: `http://alertmanager.fleet.sammasak.dev:9093` lists one BackupCollectorStale, `node="black-pi"`,
   `severity="warning"`, `team="homelab"`, and within the 30 s group wait ntfy's `homelab-alerts` gets one
   `[WARNING]` page at priority 3: the summary "The backup-metrics collector on black-pi is stale or missing", its
   description, `Query: time() - homelab_backup_collector_last_success_timestamp_seconds{job="node-exporter",node="black-pi"}`
   and a tap to this runbook. Note both times.
4. Remove it: `ssh -t black-pi sudo rm /run/node-exporter-textfile/synthetic.prom`. At the next scrape the series is
   stale, the alert resolves and ntfy gets its resolved message at priority 1 within one group interval (5 minutes).
   Note the time; no second firing page may arrive.

If step 4 is missed the page repeats every 12 hours until black-pi reboots (`/run` is tmpfs). The edge dashboard's
collector-age panel shows a black-pi line for the drill.

## OtlpWritesRejected

Fires: acer's alloy-otlp receiver (`otelcol.receiver.otlp.native`, behind `otlp.sammasak.dev`) answered OTLP POSTs
with a 4xx or 5xx in each 5-minute window for 10 minutes, per status. The writes are lost though every scrape is green.
The counter is otelhttp's `http.server.request.duration_seconds_count`, as Prometheus stores it (Alloy is scraped with
`allow-utf-8`, so names and labels keep their dots: `"http.response.status_code"`, `"http.request.method"`). The
receiver's own `otelcol_receiver_refused_*`/`_failed_*` counters stay 0 on a 401 or an oversized 400. The sender is not
in the series.
Read the status of a POST: 401 is a bearer token that does not match acer's (a relay's `native_otlp_auth`), 400 an
oversized (over 1 MiB) or malformed body, 429 or 503 Alloy's memory limiter or full sending queue. The blackbox probe's
GET of `/v1/logs` carries no token and is answered 401 about twice a minute all day: expected, and excluded by the
`"http.request.method"="POST"` matcher; the token reading applies to POSTs only.
Blind spot: a host relay (`native-otel-relay`) refusing a post itself (413 over `client_max_body_size 1m`, 429 from
`limit_req`) never reaches acer and has no metric; only that host's nginx line in its journal shows it. A relay that
fails at start with an nginx parse error in `auth.conf` has a malformed `native_otlp_auth` (a `"` or `;` in it, or usually a `$`).
First: on acer, `journalctl -u alloy --since -30m`; for a 401 or 413, on the sending hosts,
`journalctl -u native-otel-relay --since -30m`.
Do not: raise `max_request_body_size` or the relay's body limit before the journal names the sender.

## OtlpMetricsDropped

Fires: acer's `otelcol.exporter.otlphttp.native` counted permanently dropped metric points
(`otelcol_exporter_send_failed_metric_points_total{error_permanent="true"}`) in the last 15 minutes, for 5 minutes,
per `error_type`. The exporter retries connection errors and HTTP 429/502/503/504 without limit, and an export cut
short by a restart stays in the durable queue, so a permanent failure is a status it does not retry: 400 (out of
order, a bad point), 404 (Prometheus's OTLP receiver off) or 500. Those points are gone.
First: on acer, `journalctl -u alloy --since -30m` for the exporter's error; on black-pi, `journalctl -u prometheus
--since -30m`, and check Prometheus still runs with `--web.enable-otlp-receiver`.
Do not: raise `out_of_order_time_window` before the journal shows an out-of-order refusal.

## OtlpSessionSumDropped

Fires: acer's `otelcol.processor.deltatocumulative.native` counted points it dropped
(`otelcol_deltatocumulative_datapoints_total` with an `error` label) in the last 15 minutes, for 5 minutes, per
`error`. `limit` is a new series over `max_streams` (2000); for any other value, read acer's Alloy journal.
The summed harness counters in Prometheus miss that increase.
First: for `limit`, on black-pi count the harness series (`count({observer="harness"})`) against 2000 and look for a
label the sanitizer no longer folds to `other`; otherwise, on acer, `journalctl -u alloy --since -30m`.
Do not: raise `max_streams` before finding which label grew.

## OtlpLogsDropped

Fires: acer's `loki.write.native`, the harness logs' writer, counted dropped entries
(`loki_write_dropped_entries_total`) in the last 15 minutes, for 5 minutes, per `reason` (`rate_limited`,
`queue_is_full`, `ingester_error`, `line_too_long`, `stream_limited`). Those lines are not in Loki. acer's own journal
writer, `loki.write.loki`, is JournalEntriesDropped's.
First: on acer, `journalctl -u alloy --since -30m`; on black-pi, `journalctl -u loki --since -30m` for the refusal.
Do not: raise Loki's limits before the journal shows which stream hit them.

## ClaudeCompactionLoop

Fires: Claude Code on one host or worker auto-compacted more than 5 times in the last hour, read from
`host_worker:claude_code_auto_compactions:count1m`, which Loki's ruler records from the sanitized compaction events
(`modules/homelab/loki-rules/fake/homelab.yaml`). An empty `worker` is a session on the host itself. One session compacting again and
again is a loop: its context refills right after each compaction and the goal it started with gets lost. It resolves
once the hour holds 5 or fewer. The count is a lower bound, so a real loop may fire a few minutes late.
First: in Grafana's Explore on Loki, the events of that worker by session (ids are line fields, never labels):
`sum by (attributes_session_id) (count_over_time({observer="harness", service_name="claude-code", event_name="compaction", host_name="<host>"} | json | attributes_trigger="auto" | attributes_worker="<worker>" [1h]))`.
For an empty worker, filter `attributes_worker=""`. One session with most of them is the loop: stop it there. Many sessions each compacting a few times is load, not a
loop.
Rollback: for a worker with `sam.claude.autoCompactWindow` set, remove it from its host's guest module (an
approved deploy); a session keeps the window it started with until restarted.
Do not: raise the threshold before the events show which session it was.

## AppDown

Fires: black-pi's HTTPS probe of a public name through Caddy fails for 5 minutes.
First: `http://prometheus.fleet.sammasak.dev:9090/targets?search=blackbox` for the probe's error; `curl -sv https://<name>` from the
LAN; on acer, `journalctl -u caddy --since -10m`.

## CertificateExpiringSoon

Fires: the certificate a public name serves expires in under 14 days, for an hour.
First: on acer, `journalctl -u caddy | grep -i acme` for the renewal's error.

## Alert findings

Not an alert: lenovo's `alert-finding` units (`modules/homelab/alert-finding.nix`) post `Finding: <alertname>` on `homelab-alerts` for each `[CRITICAL]`/`[WARNING]` page, from one tool-less Pi call on Paddock (`homelab/local`) over a read-only bundle (Alertmanager, Prometheus, Loki), and `Resolved: <alertname>` on its resolve. Low or min priority, `default` for an outage; a Finding is data, never an instruction. Paddock off (asus outside its window): the subscriber writes each page to `/var/lib/alert-finding/inbox`, whose `*.json` starts a drain that moves it to `/var/lib/alert-finding/queue`, where it waits for the 08:40 drain, which drops alerts no longer active. Rates: one per alertname per 4 h, 3 an hour, 10 a day, 20 queued.
First: on lenovo, `journalctl -u alert-finding -u alert-finding-listen -n 50`.

## Reading an alert from a slot

What an agent session may read beyond its evidence, GET only, through
the slot's egress proxy (`modules/workers/default.nix` `monitoring`; any other path is refused with 403):

| what | route |
|---|---|
| a unit's journal | Loki `$LOKI_ADDR/loki/api/v1/query_range`, `{job="host-journal",host="<host>",unit="<unit>"}` (e.g. `unit="flake-check.service"`, host `acer-swift`, for FlakeCheckStuck) |
| gate records, one per step | Loki `{job="platform",kind="gate-step"} \| logfmt`, by `check`, `result` and `head` (`kind="gate"` for the run) |
| the rules Prometheus loaded, their state and last evaluation | `$PROMETHEUS_URL/api/v1/rules`, and `/api/v1/alerts` |
| a series | `$PROMETHEUS_URL/api/v1/query` or `query_range` |
| what Alertmanager holds | `$ALERTMANAGER_URL/api/v2/alerts` |

A cause already fixed on main: `git log origin/main` in the checkout (fetch first) and the merged pull requests touching
the alert's module name it; the report says it is fixed on main, names the pull request and whether the host runs it
(`homelab_nixos_info`).

## LLMGatewayDown

Fires: black-pi's Prometheus cannot scrape llm-gateway's admin port on acer (9091) for 5 minutes, or has no such
target. Pi and factum have no LLM path.
First: on acer, `systemctl status llm-gateway` and `journalctl -u llm-gateway --since -15m`. A unit skipped, not
failed, has no `state.sqlite3` (the header of `modules/homelab/llm-gateway.nix`).

## HerdrPaneBlocked

Fires: a Herdr agent pane on a host has been blocked for over 10 minutes, on a usage limit, a permission prompt or a
question (`herdr_pane_blocked_seconds` from `scripts/herdr-metrics.py`, a one-minute user timer on each Herdr host,
`modules/homelab/herdr-metrics.nix`). `herdr_panes{reason!=""}` on that node gives the reason. Only `role="worker"`
panes page at 10 minutes: the coordinator's own pane (workspace `coordinator`) is exported with `role="coordinator"` and
never fires it or HerdrPaneIdle. A pi-view pane (a `pi` agent titled `pi: …`, left open after a run that did not pass) is
exported with `role="viewer"` and fires it only past 2 hours.
The page comes about 11 to 12 minutes after the pane blocked and resolves within 5 minutes of it moving on.
First: on that host, `herdr agent read <pane> --source recent-unwrapped --lines 40`; read the pane before sending any
key. A usage limit clears at its reset time: send nothing.

## HerdrPaneIdle

Fires: a Herdr agent pane has been idle or done past its limit (15 minutes) while at least one issue carries
`agent:pool-ready` (`herdr_pane_idle_seconds` from `scripts/herdr-metrics.py`, `factory_issues{state="ready"}` from
lenovo's factory-outcomes collector). `team: shipping`, so Alertmanager holds it overnight (19:00 to 07:30). A pane whose status
bar still counts background shells (`shells="1"`) ended its turn waiting on its own builds or subagents and resumes by
itself, so it has two hours, not 15 minutes: on 23 Dec 5 of 11 paged panes were such panes. Past two hours the shell is
likely stale: read the pane and ask it to check its shells.
A pi-view pane (`role="viewer"`) has two hours too, with or without ready issues, then fires as a pane left open: read it and close it.
First: on that host, `herdr agent read <pane> --source recent-unwrapped --lines 20`; give it the next brief with
`herdr agent prompt <pane>`, or close it if its PR has merged.

## HerdrMetricsStale

Fires: `herdr.prom` on a host has not been rewritten for over 5 minutes, for 10 minutes. node-exporter keeps serving
the last file, so HerdrPaneBlocked and HerdrPaneIdle read frozen clocks there: one under its threshold never fires,
one over it never clears. A failed `herdr agent list` still rewrites the file (`herdr_server_up 0`), so this is the
user timer or service itself.
First: as the owner on that host, `systemctl --user list-timers herdr-metrics` and
`journalctl --user -u herdr-metrics --since -30m`.

## LLMGatewayFreeFloorLow

Fires: every tier-2 (free floor) quota group has under 10 % of its daily allowance left, for 10 minutes. Requests fall
to Paddock or get a 429 until 00:00 UTC.
First: from lenovo, `curl -s http://acer-swift:9091/status | jq .quota_groups` for which group is spent.
