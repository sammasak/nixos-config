# Developer environments (nspawn)

An environment is a stock NixOS container (`containers.<name>`, systemd-nspawn) declared in a worker host's
configuration, with the fleet's tooling (Claude Code, Codex, git, gh, devenv). On acer-swift: `agent1`, which
`agent-run` starts for one headless task, `ticket1`, which `agent-run --local` starts for one local Pi ticket, `dev1` and `dev2`, long-lived ones entered from a Herdr pane (below), and
`pi1` and `pi2`; on msi-ms7758, asus-b460m and lenovo `dev1` and `dev2`.
Modules: `modules/workers/core.nix` with the files of `modules/workers/core/` it imports
(`services.devEnvironments`, nothing of this fleet: the part meant for publishing), `modules/workers/default.nix`, the
fleet adapter (`sam.workers.*`, the fleet's guest modules and egress), and `modules/workers/agents.nix`
(`sam.agents.*`, the task containers and `agent-run`).

## Declare one

acer's `hosts/acer-swift/configuration.nix` sets `sam.agents` (`enable`, `slots = 1`, `repos`), which declares
`agent1` .. `agent<slots>` as `services.devEnvironments.instances` and puts `agent-run` on the host's PATH; deploy
the host (`just deploy acer-swift`).

| Option | Default | Effect |
|--------|---------|--------|
| `egress.github.repos` | `[ ]` | `owner/repo` the instance reaches through the host's proxy (git and REST); no instance holds a gh credential. Pushes create or move only `refs/heads/pool/*` branches, never delete, through `exec-pool-push-filter`. Any other repository: a git fetch alone, sent without the token, so only a public one answers |
| `headlessAgents` | `[ ]` | `claude`: gets its egress route |
| `shell` | `false` | the host user may `machinectl shell` into it as that user (polkit) |
| `memory.reserved` | `"2G"` | `MemoryMin`: never reclaimed for a neighbour; above it, whatever the pool has idle |
| `memory.max` | `null` | `MemoryMax`, swap a quarter of it: the instance's largest process is killed inside it at this size. At most `pool.memory` less the other instances' reserves (eval asserts it), so a slot at its cap leaves every neighbour its reserve. `null`: only the pool's ceiling |
| `bindMounts` | `{ }` | further host paths bound into the guest |

`agent1` sets `headlessAgents = [ "claude" ]`, `egress.github.repos`,
`memory.reserved = "1G"` and takes `spec.env`, `prompt.md` and `check` from `/run/agents/agent1` as nspawn credentials. Every instance has its own 65536 uids
(`--private-users`: guest root is an unprivileged host uid, the user gets passwordless sudo) and starts only
when something starts `container@<name>`.

`dev1` .. `dev<N>` (`dev<n>` below) come from one integer per host, `sam.workers.slots = N` (acer 2, msi 2, asus 2, lenovo 2): the same
`headlessAgents` as `agent1`, `egress.github.repos` from the fleet list `sam.workers.repos`, a 2G reserve, `shell = true`
and no `agent` unit. Every slot host signs its own GitHub calls with the sops secrets of `sam.workers.ghTokenFile`
(below) and sends pushes, pull requests and issue writes through its own push filter, each slot's site to the
filter's socket of that slot, `/run/exec-pool-push-filter/<host>-dev<n>.sock`: the socket names the slot, no header
does, and no host calls another's proxy. The filter signs each guest issue comment and new issue with a last line `-- <host>-<slot>`, and a guest pull request edit carries only title and body. Start one with `systemctl start container@dev<n>` on its host. The
pane lives in that host's Herdr: `herdr --machine acer-swift workspace create --label dev<n> --cwd /home/lukas --no-focus`,
then in that pane, for issue `N` of `OWNER/REPO`,
`bash -c 'exec -a claude machinectl shell lukas@dev<n> /run/current-system/sw/bin/fish -l -c "exec worker-start \$argv[1] \$argv[2] -- claude --dangerously-skip-permissions" "$@"' bash OWNER/REPO N`
`worker-start OWNER/REPO N -- CMD [ARG...]`
(`pkgs/worker-start`, in every guest) makes `~/work/<repo>-<N>/repo` a checkout of `https://github.com/OWNER/REPO` on
`pool/<repo>-<N>` (cloned if missing, origin fetched, the local branch fast-forwarded to origin's pool branch and refused if
it diverged, else origin's tracked, else a new one from origin's default branch), trusts exactly that root for Claude Code, then replaces itself with `CMD ARG... PROMPT` in that
root, where PROMPT is the skills input's factory-loop work prompt, fixed at build time, with `<owner>`, `<repo>`
and `<N>` replaced by the validated names (#1855), so the session starts with its cwd in the task's checkout, the busy signal of the slot task metric (#1761);
`worker-start --review OWNER/REPO N -- CMD [ARG...]` does the same with the review prompt (`review.md`), which the picker
sends for a review job (#1914); without `--` it prints the root instead. A refused name, issue or checkout prints nothing and launches nothing. Triage makes no checkout and calls no
`worker-start`. The names reach the guest's fish as `$argv` and the harness as argv, never re-parsed by a shell
(no ssh, no sudo: the module's polkit rule lets `lukas` open a shell as `lukas` in the instances with `shell = true` only; the fish
login shell sources the guest's egress environment). Fallback from a Herdr pane on lenovo:
`ssh -t deploy@acer-swift sudo -n machinectl shell lukas@dev<n> /run/current-system/sw/bin/fish -l -c claude`.
Herdr identifies the agent from the argv[0] of the pane's local foreground process, hence `exec -a claude`; no socket
enters the guest. acer's own Herdr route (polkit, #1464) is the primary one, the lenovo ssh route the fallback. A guest
opens its PRs through the REST API (`gh api repos/<owner>/<repo>/pulls`), and `just check-commit` for its head runs
from lenovo. Its home is `/var/lib/workers/dev<n>/home` on acer's root filesystem, with no quota of its own, and keeps nothing between jobs outside `~/work`, `~/.cache/nix`, the session transcripts `~/.claude/projects/*/*.jsonl` (regular files only) and the hook log dir `~/.local/state/claude-hooks`: `container-idle-restart-<slot>`, the picker's Free step for every closed claim and run only on an empty `~/work` with no session or transient unit left, deletes the rest before the restart, after the snapshot took the task's sessions when the job left work, so no file a job writes elsewhere (`~/.claude/CLAUDE.md`, a project's `memory`, settings, a fish `conf.d` snippet, a git config, a hook cache) reaches the next job, which may review the first one's PR (#1933). The transcripts and the hook log stay because `nav-metrics-guest@<slot>`, the token metrics and shunt-metrics read them; they are records, and no later job reads a transcript back (worker-start opens a fresh session; a moved task resumes from its snapshot). This covers the claude dev slots on acer, msi and asus; acer's `pi1` and `pi2` keep their home. A job that ends with an empty `~/work` (a triage, say) gets the wipe with no snapshot, so its non-transcript files outside `~/work` are deleted unsaved. Home Manager and tmpfiles recreate the system's files at the guest's start; `/tmp` is nspawn's tmpfs (10% of RAM), charged to `environments.slice`.

`pi1` and `pi2` (`pi<n>`) sit beside them: `headlessAgents = [ "pi" ]`, the same `repos` (pushes to any `pool/*`
branch, as `dev<n>`), a 512M reserve. Pi is lenovo's (`modules/programs/cli/pi`: `homelab/auto` and `homelab/local`,
the local compaction override, the spill and subagent extensions); its homelab provider calls
`http://10.233.<i>.1:4110` (its veth's host address), the `gateway` egress, whose host-side Caddy forwards `/v1/` to acer's llm-gateway (:8081)
with the host's `llm_gateway_pi_key`, so the guest holds only the dummy key `held-by-the-host`. Start it with
`systemctl start container@pi<n>`, then from acer's Herdr:
`herdr --machine acer-swift workspace create --label pi<n> --cwd /home/lukas --no-focus`, and in that pane
`bash -c 'exec -a pi machinectl shell lukas@pi<n> /run/current-system/sw/bin/fish -l -c "exec worker-start \$argv[1] \$argv[2] -- pi --model homelab/local" "$@"' bash OWNER/REPO N`
(`pi` is Herdr's canonical executable for its `pi` agent kind; `pi1` and `pi2` set `shell = true`, so the rule lists them too).
`homelab/local` is Paddock on asus, so it answers only in asus's window; `homelab/auto` does not need it.

For [prepared tickets](pi.md#prepared-github-issues-on-local-qwen4), the dedicated `ticket1` guest uses only the
local Qwen4 project. The queue prepares regression tests through the same local-only project on loopback port 4115.
With `sam.agents.freeHosted.enable` (off by default, unset on acer), acer signs requests for the separate
`pi-ticket-free` project on loopback port 4114.
Only POST requests to `/v1/chat/completions` are forwarded. The hosted model receives reviewed text snapshots
with file aliases and a sanitized task. It has no tools, checkout or access to the guest.

Host-wide: `services.devEnvironments.pool.memory` (below) and `sam.workers.ntfyUrl` (null, or the ntfy topic that hears of failures, see Alerts).

Every environment of a host runs in `environments.slice`, whose `MemoryMax` is
the host's `services.devEnvironments.pool.memory` and whose
`MemoryLow` is the sum of the reserves, with swap capped at a quarter of it. On acer the slice's `MemoryLow` is 0, so
the reserves only protect the containers against each other (reclaim inside the pool), not against the host services,
and systemd-oomd kills inside the slice under sustained memory pressure (ADR 0019, #1195). The `agent<n>` containers run in
`environments-agents.slice` instead (`MemoryMax` 6G, swap 1G). nix builds run in the host's daemon, outside the pool.
An evaluation runs in the guest: on acer one grew to 9 GB, the slice reached its ceiling and the kernel killed small
processes in other guests (17 kills on 26 Dec, #2212). So acer's `dev<n>` are capped at 4G and its `pi<n>` at 2560M
(`memory.max`): the pool's 9G less the other instances' reserves, and a guest's own evaluation is killed first. lenovo's
`dev<n>` are capped at 3G with no swap and 400% CPU, in a slice weighted 20 for CPU and IO, below the host's services; its guests resolve through 1.1.1.1, as lenovo's
firewall admits AdGuard from the LAN and tailscale0 alone. asus's `dev<n>` are capped at 2G with Paddock on: its 4G
pool less the other slot's 2G reserve, as Paddock's 23G, ARTEX, user.slice and the host leave no more, under the
6G #2522 measured one evaluation to need. So the picker gives asus's dev1 `light-review` alone, a review of a skills PR
or of a nixos-config PR whose every file is prose by prove-pr's own rule (`PROSE` in `scripts/prove-pr.py`), whose proof evaluates no host (6 nix
OOM kills in one review, 31 Dec, #2624). msi sets none yet.
A capped guest also bounds each nix evaluator's heap at 5/8 of its `memory.max` (`GC_MAXIMUM_HEAP_SIZE`, set in its
environment and forced by its nix wrappers, `modules/workers/heavy-lock-wrappers.nix`): an evaluation that cannot fit
ends in about 30 s with `error: out of memory` instead of a kernel OOM kill (18 in 3 h on acer, 30 Dec, #2579). Under
acer's 2.5G, every toplevel but acer's own evaluates (asus's peaks at 3.1 GB RSS); acer's fails (5.2 GB RSS unbounded,
out of memory under 3G); under lenovo's 1.9G, msi's, lenovo's and black-pi's do. A slot leaves the rest to the prove
step (`prove/pr-plus-main`), which evaluates every touched host on the host.
Inside, the cgroup files read `max`: `/etc/dev-environment` holds these limits as shell `key=value` (bytes: `memory_reserved`, `memory_max` where the instance has one, `pool_memory`, `pool_swap`; `cpu_weight`, `nix_max_jobs`, `nix_cores`).

## Picking the next job (factory-pick)

The states an item, a slot and a delivery pass through, with each exit and limit, are in
[factory-states.md](factory-states.md).

`factory-pick.timer` (`modules/homelab/factory-pick.nix`, lenovo, `lukas`'s lingering user manager) runs
`pkgs/factory-pick/factory_pick.py` every five minutes: one pass, no daemon and no state of its own. Each pass reads
the open issues and PRs of each `--repo` authored by `sammasak`, only their comments by `sammasak` (an item or
comment with a null or login-less author is dropped), each slot host's Herdr panes, and `worker_work_entries` from
Prometheus (`--prometheus`). A slot is busy while a pane on its host runs `machinectl shell lukas@<slot>`; a host whose herdr
fails or answers garbage has its slots skipped, and the pass exits 1. Only always-on hosts get slots (`power` null or
`alwaysOnUntilOwnerSays` set in `modules/core/fleet.nix`), so a power-windowed host is never contacted. A slot
takes a new job only after its work dir is emptied, by worker-reset: its `worker_work_entries{node="<host>",slot="<slot>"}`
must be 0; a missing series skips the slot, and a failed query skips every slot and makes the pass exit 1.

- **Link.** A PR is linked to issue N of its repository by a `Closes`, `Fixes`, `Resolves` or `Refs #N` in its body
  or by its head `pool/<repo>-<N>`. A PR with no link to an open sammasak issue is never a job.
- **Stop labels.** `agent:pool-hold`, `agent:pool-parked`, `epic`, `question`, `needs-owner`, `blocked`, `tracking`,
  `duplicate` and `wontfix`: an item, or a PR's linked issue, carrying one is never a job.
- **In flight.** An item is in flight while the latest `Slot: <host>-<slot>` claim on it, or on its linked issue or
  PR, names a busy slot. A failed launch or an exited worker frees it on the next pass.
- **Jobs**, a PR's before an issue's, so a finished PR is reviewed before new work starts, then in `--repo` order, so
  the first repository's jobs of a kind come before any later one's, then oldest first, then number: `triage` an
  issue with no `agent:pool-*` label;
  `implement` an `agent:pool-ready` issue; `review` a linked PR with no grade on its head, never by a slot holding
  an `implement` or `fix` claim on it or its issue; `fix` a linked PR graded under 9 on its head after fewer than
  three grades. A grade is a `Grade: N/10 (head <sha>)` line only inside a review job: after a `Job: review` claim
  on the PR by a slot with no earlier `implement` or `fix` claim on it or its issue, and before that claim's `Done:` or the next claim; any other grade line is ignored. At three grades, the last under 9, the PR is labelled
  `agent:pool-parked`. An issue with a linked open PR is no triage or implement job. Pi slots take `triage` and
  `review` and fill first; dev slots take all four. `implement` and `fix` wait while factory-outcomes' textfile shows
  the WIP limit (2 by day, 1 in the fleet's night) of deployed batches awaiting live, `factory_wip_batches_total`, or,
  while the textfile lacks that series, of PRs awaiting live; or when it is missing, stale or not finite, or the batch
  total is no count.
- **Bound.** A claim is fruitless when no valid closing comment follows it before the next claim and it is no longer
  in flight (a latest claim on a slot outside `--slots` counts as in flight: the pass cannot see it); an implement claim closed with `Next: none`, or with `Next: review` and no open linked PR; a review
  claim closed with no counted grade; or a fix claim closed with the PR's head still that of the last grade before
  it. At three fruitless claims on an item since
  its latest `Held: ` comment, the item is never claimed again: the pass adds `agent:pool-hold` and posts
  `Held: 3 claims ended with no result` with a `Slots:` line and, per claim, a line `- <slot> <job>: ` followed by
  `no closing comment` or a quote of its closing comment, such as a worker's `Done: none` and what blocks it: the
  first two non-empty lines as one line, cut at 300 characters, with `Grade:` written `Grade ` so that no reader of
  the PR's comments counts a quoted grade. Removing the hold restarts the count after that comment.
- **Claim.** A comment `Slot: <host>-<slot>` / `Job: <kind>` on the item, with `Task: <repo>-<N>` (worker-start's
  `~/work` entry) for every job but triage; then the slot's workspace (labelled
  `<slot>`, created if missing) runs the launch line of [the slot sessions above](#developer-environments-nspawn) for
  `OWNER/REPO N` (the linked issue's N for review and fix, so worker-start's prompt names the issue); then, for
  `implement`, `agent:pool-running` added and `agent:pool-ready` removed. Triage's line has no `worker-start`,
  starts in the guest's home and passes the prompt `work on OWNER/REPO#M` itself. A failed launch leaves the item as it was, with a claim naming a free slot, so the next
  pass takes it again.
- **Close.** A worker writes no label (a guest may not edit an issue, #1780). It ends its job with one closing
  comment on the claimed item, after the latest claim on it, in the grammar of the skills repository's factory-loop
  skill (its triage prompt and the "An issue's state is a label" paragraph of the skill), and the picker
  applies the labels:
  - triage: a first line `Triage: <class>`. `duplicate` and `wontfix` add that label, `ready` adds
    `agent:pool-ready`, and `tracking`, `needs-owner`, `epic`, `blocked` or `question` add `agent:pool-hold` and the
    class.
  - implement, review and fix: a first line `Done: PR #<n> (head <40-hex sha>)`, the work prompt's form, read as
    `Next: review`; or a first line `Done: <host>-<slot>` naming the claim's slot, then `Next: review`,
    `hold`, `parked` or `none`. On an implement issue `hold` and `parked` add `agent:pool-hold` or
    `agent:pool-parked`, and every `Next:` removes `agent:pool-running`; on a review or fix PR `hold` and `parked`
    add their label and `review` and `none` add none. Two known gaps: `Next: hold` on an implement issue adds no
    reason label, and `Next: none` on an implement issue with no linked PR leaves it with no pool label, so the next
    tick triages it again, until the bound holds it.
  - a fix claim on a PR with no `Done:` of its own also closes on a comment on its linked issue, after the claim,
    whose first line is the PR form naming that PR and its current head (#1994); any other comment there is ignored.

  Labels are added before any is removed, and only the difference to the item's labels is written, so a closing
  comment seen again writes nothing. Then, if the slot is busy and this was its latest claim, its pane runs
  `/exit` and the pass waits up to 30 s for the pane's session to end, else logs it and exits 1. A closing comment outside the grammar applies nothing it says and reaps nothing: the pass comments
  `Unparsed: <host>-<slot>` once, adds `agent:pool-hold`, removes `agent:pool-running` and, once the pane has exited,
  frees the slot as below, so the item is bounded (#1890). The pass never reaps that pane, so while its session
  runs the slot stays held until the coordinator exits it. To release it, post a closing comment
  in the grammar, then remove the hold.
- **Free.** In the same pass once that pane has exited (so the issue closing by the PR's merge right after
  cannot orphan the slot, #1890), or on a later pass for a pane that had already exited, and the closed claim (any job) is still the slot's latest, the slot's
  machine is running and its `worker_work_entries` is above 0, the pass starts `worker-snapshot-<slot>@<repo>-<N>`
  (the reaped pane's task, else the one entry in `~/work`, else the claim's `Task:`; only a claim posted before
  `Task:` falls back to the linked or first closing issue, #2395), `worker-reset@<slot>`, `worker-reset-keep@<slot>` and `container-idle-restart-<slot>` in that order, each as `ssh
  deploy@<host> sudo -n systemctl start <unit>`, reads that the idle-restart's `ConditionResult` is `yes` and its `Result` is `success` (its condition is an empty
  `~/work`, and a refused reset exits 3, which its unit counts as success; a session or transient unit left in the guest
  skips the wipe with `ConditionResult=no` and `Result=exec-condition`; when that start is this one (its
  `InactiveExitTimestampMonotonic` not older than its `ConditionTimestampMonotonic`), its `~/work` condition passed, so
  the work dir is empty: neither Stuck: nor Freed:, the slot takes no job, the pass comments `Lingering: <host>-<slot>`
  and the next pass retries, for up to 90 min after the claim's last comment, then Stuck:, #2176; a skip after that
  `Lingering:` runs `sudo -n systemctl --machine=<slot> stop user.slice`, which ends a Claude session left in the
  background with every other login session in the guest, and starts the idle-restart once more, then Stuck: if it
  still skips or the stop fails (`Unit: user.slice@<slot>`); a `container-shell@` unit left in the guest is not stopped, #2595), then
  comments `Freed: <host>-<slot>` on the item (#1879). With `worker_work_entries` at exactly 0 it starts
  `container-idle-restart-<slot>` alone (no reset runs, and the snapshot's `AssertPathExists` needs a task dir), with no
  reading nothing, also while the guest has the heavy-work lock open, as long as no pane runs (acer dev1, 27 Dec,
  #2176); a slot being freed takes no new job in that pass (#1933). A slot with entries in `~/work`, no pane, the
  heavy-work lock closed and no claim on an open item takes the same full chain through its last claim on one of each
  repository's 30 most recently updated closed items (read only while such a slot exists): the task of that item, or
  for a PR of its `pool/<repo>-<N>` branch or first `Closes #N`, and `Freed:` or `Stuck:` on that item; a last claim
  stuck twice, or none found, is logged and left (#2298). A slot whose last claim, on an open or a closed item, already has its
  `Freed:` takes the chain too when an `Unmatched:` after that `Freed:` names the pane's item, for that item's task
  (a session started after the free and reaped, acer dev1, 27 Dec), or with no such `Unmatched:`, when `~/work` holds one
entry and worker-metrics' `worker_work_entry_info` names it `<name>-<N>`, for that task (a session started by hand
after the free, its pane gone, acer dev1 and dev2, 28 Dec); with neither it is logged and left. A pane that shows Claude Code's
  "Background work is running" dialog after `/exit` gets one answer: option 1 (exit and stop tasks) when the claim
  has its closing line, option 2 (move to background and exit) on a timeout (#2523). A reap whose pane still runs its session 30 s
  after `/exit` is logged and freed on a later pass without failing the tick. Host, slot, repository and N
  come from the slots file and the claimed item and must match worker-start's name and issue patterns, else nothing
  starts and the pass logs it. A refused unit stops the chain and comments `Stuck: <host>-<slot>` with a `Unit:`
  line, and the pass goes on to the other slots and still exits 0 (#1879); a `Freed:` after the claim ends the freeing for that claim. One `Stuck:` is retried once on the next pass, with
  the chain picked from that pass's reading (a guest still stopping, or a stale 0 that now reads above 0, #2008); a
  second `Stuck:` ends it. A slot whose latest claim has a `Stuck:` and no `Freed:` takes no new job
  (`factory_slots{state="stuck"}`) until the coordinator frees it by hand and comments `Freed: <host>-<slot>`. The pass waits on each unit its own
  start timeout plus systemd's 90 s stop timeout and 30 s for ssh (the `factory-pick` check reads the timeouts from
  acer's units), so a slow snapshot that systemd lets finish is never posted `Stuck:`; a 150 s deadline plus one
  whole Free step is 33 min, hence the picker unit's 1980 s start timeout. A pass that runs past five minutes skips
  the timer's next ticks.

A failed write skips that claim and the pass exits 1; past a 150 s deadline the remaining claims wait for the next
pass, which keeps the exit status it had (#1890). A `--repo` whose read fails (a 404, an unparsable page) is skipped for the pass with a log line and the others go
ahead with exit 0; only when no `--repo` can be read does the pass stop and exit 1. The unit runs `--apply` for
`sammasak/herman`, then `sammasak/nixos-config` and `sammasak/skills` (#1903), on dev1 and dev2 of acer, msi and lenovo and on asus's dev1 alone, msi and asus inside their power window and lenovo, the picker's own host, in the fleet's night (21:00 to 08:30) alone, for
`implement`, `review` and `fix` (asus's dev1 `light-review` alone, above), filling every host's dev1 before any dev2; asus's dev1 has no GPU device and its 2G cap in a 4 GiB `environments.slice`
kills a job's build that outgrows it before Paddock feels it. A slot is reaped only while its pane's session names the claim's repository and issue, or an issue of a read
repository that is no longer open (#2176). A pane on any other `<owner>/<repo> <N>` is a mismatch, bounded to two ticks
(#2176): the first comments `Unmatched: <host>-<slot>` and `Pane: <repo>#<N>` on the claimed item, the next exits the
pane and frees the slot with the snapshot of the pane's task `<repo>-<N>` before the reset, so the reset still refuses
to discard anything the snapshot lacks. A pane whose session names no item is never reaped; one started by hand with `worker-start <repo> <N>` names one, so on a slot whose latest claim is closed it is reaped after two ticks, its task snapshot first, and an open
claim is never counted. A `/exit` or process read that herdr answers `pane_not_found` counts as exited. Each
step is a JSON line in the journal
(`journalctl --user -u factory-pick`). The
`factory-pick` check runs it against a fake gh and herdr and reads the unit's own command.

## Run a task

On acer:

```
agent-run REPO REV ID [CHECK...] < prompt
```

`REPO` (`owner/repo`) must be in `sam.agents.repos`, `REV` a 40-hex commit, `ID` `[A-Za-z0-9_][A-Za-z0-9_-]{0,99}`. It takes
the first slot whose `container@` is inactive or failed (else exits 1: every slot is busy), writes the prompt,
`spec.env` and `check` (empty without `CHECK`) under `/run/agents/<slot>`, which `container@<slot>` hands the guest as nspawn credentials (`--load-credential`; no bind mount), empties the slot's home except `~/.cache`, and empties its
eval cache, starts `container@<slot>` and prints `<slot>: journalctl -M <slot> -u agent`.

The local ticket guest `ticket1` starts with no sudo:

```
agent-run --local --rounds N --check-timeout S --project DIR REPO REV ID CHECK NEW_FILE < prompt
```

- **Client.** Run as `lukas`, it writes `{argv, prompt}` as JSON to `/run/agents/spool/tmp/<epoch>-<pid>`, renames it
  into `spool/new` and waits up to 170 s for `/run/agents/results/<epoch>-<pid>`. It prints the service's output and
  exits with the service's code: 0 once `ticket1` started, 2 for a refusal, 1 when `ticket1 is busy` or did not start.
  It exits 1 itself on a timeout, 130 on Ctrl-C and 143 on SIGTERM, and on every exit it removes its request if the
  service has not taken it; a request already taken may still start `ticket1`.
- **Service.** `agent-run-spool.path` (`DirectoryNotEmpty`) starts the root oneshot `agent-run-spool.service`
  (`agent-run --spool`).
  - `/run/agents/spool` is root's, so `lukas` owns only `tmp` and `new`. The service refuses a `new` that is a
    symlink or not a 0700 directory of `lukas`.
  - It moves each entry into the root-only `/run/agents/inbox` and drops a name that is not `<digits>-<digits>`.
  - It refuses anything but a single-link regular file of at most 256 KiB, copies it once and reads only that copy,
    so a writer still holding an fd cannot change what runs.
  - It refuses a spec whose argv is not exactly the 12 `--local` arguments, then runs `agent-run --local` with them.
    That refuses a repository outside `sam.agents.repos`, a CHECK that is not exactly one of that repository's
    `sam.agents.ticketChecks`, a `REV` that is not 40 hex, a bad `ID`, a project or target path with `..` or `.git`,
    rounds outside 1-3 and a timeout over 900 s.
  - One bad entry never ends the drain. No sudoers rule names `agent-run`.
  - For `checks.x86_64-linux.agent-run-spool` only, `AGENT_RUN_DIR`, `AGENT_RUN_STATE`, `AGENT_RUN_SYSTEMCTL` and
    `AGENT_RUN_SPOOL_USER` replace `/run/agents`, the workers' state directory, `systemctl` and `lukas`; the unit
    sets none of them.
- **Guest uids.** Each guest's root is uid 0 only inside its own user namespace (`privateUsers`, a range of 65536
  host uids per guest, `--private-users-ownership=auto`): on the host it is an unprivileged uid such as
  `vu-ticket1-0`, except the identity-idmapped profile and gcroots binds described under
  [Guest root and the host](#guest-root-and-the-host).

In both guests the `agent` unit clones `https://github.com/<REPO>` and checks out `pool/<ID>` at `REV`.

- **`agent<n>`** runs `claude -p` on the prompt; with `CHECK`, it runs `pi-offload` with that check instead, on
  Paddock's local model when the gateway reports it ready at `agent-run` time and on the gateway's free cloud tiers
  (`auto`) otherwise. It stops after at most 2 hours; on stop it commits any change and pushes `HEAD` to `pool/<ID>`
  (5 attempts), then powers the container off if the task succeeded; a failed task or push fails the container
  instead.
- **`ticket1`** always runs on the local model (`--local` writes `MODEL=local`), with no hosted fallback: when the
  gateway lists anything but `local`, or the check cannot run, it reports `unavailable` (exit 75). It first runs
  `CHECK`, which must fail, then `pi-offload` on `homelab/local` within `--rounds` and `--check-timeout`, and accepts a
  pass only when Paddock's stable model served it. A passed ticket is committed and pushed to `pool/<ID>`; any other
  outcome powers the container off with nothing pushed.

The host's `container@<slot>` does not restart and deletes `spec.env` on stop.

## Sizing

| Host | Pool | Prefix | Host's own use | At most (by reserve) | Recommended |
|------|------|--------|----------------|----------------------|-------------|
| acer-swift | 9G, 8 cores | `acer` | host services and system 1.8G (25 Nov); asserted with 2.5G for the host | 4 | 2 |
| msi-ms7758 | 5G, 2 of its 8 threads (`CPUQuota` 200%) | `msi` | about 2.5G; the fleet's builds in nix-daemon and the heavy lanes share heavy.slice's 5G at 2 jobs x 2 cores (400%), so with both swaps 1.5G of its 15.5G stays free and 2 threads idle (asserted in its configuration, #2469) | 2 | 2 |
| asus-b460m | 4G with Paddock on (20G off), each slot 2G (16G off), 10 cores | `asus` | not measured yet (32 GB RAM) | 2 with Paddock on | 2 |
| lenovo-21CB001PMX | 6G, each slot 3G and 400% CPU, at night only | `lenovo` | DNS, ntfy, the picker and the deploys; about 9.4G available at night (29 Dec) | 3 | 2 |

The reserve sum is what eval enforces; the recommendation is lower because a
build in an environment spikes to 4 to 5G.

## Lifecycle

| Step | How |
|------|-----|
| Create | declare the instance on the host, deploy |
| Work | `agent-run` on the host (Run a task) |
| Resize (`memory`, `cpu`) | edit the declaration, deploy |
| Stop | remove the declaration, deploy: units stop, home kept |
| Pause, resume | `sudo -n systemctl freeze container@<slot>`, then `thaw` |
| Snapshot a task | `sudo -n systemctl start worker-snapshot-<slot>@<id>` |
| Move a snapshot | from lenovo, after the destination slot is running (below) |
| Resume a moved task | in the destination guest, after the move: the fish recipe below |
| Reset for a new task | after a fresh snapshot, `systemctl start worker-reset@<slot>`: empties `~/work` only when the snapshot holds it all, and `container-idle-restart-<slot>` then empties a claude slot's home outside `~/work`, `~/.cache/nix`, the transcripts and the hook log; a clean unit can be a refusal (exit 3), so read `~/work` or the checker's `discarded` lines |
| Reassign a slot | `worker-snapshot-<slot>@<old id>`, `worker-reset@<slot>`, `worker-reset-keep@<slot>` (or the next snapshot, which runs the same keep first), then the next issue's checkout at `~/work/<repo>-<N>/repo`; `checks.x86_64-linux.worker-reassign` runs this order on acer's dev1 units; the picker's Free step runs snapshot, reset, keep and idle-restart itself; worker-start refuses a slot whose `~/work` holds any other entry |

`worker-snapshot-<slot>@<id>` (`modules/workers/core/snapshot.nix`, #1688 PR 6) freezes `container@<slot>`, runs the
sandboxed `worker-snapshot-tar-<slot>@<id>` (internal: started directly, its gate refuses an unfrozen guest), which tars
`work/<id>` and that task's Claude and Pi sessions (`.claude/projects/-home-lukas-work-<id>-repo`,
`.pi/agent/sessions/--home-lukas-work-<id>-repo--`; Codex keeps no per-task directory and starts again from its issue)
to `/var/lib/workers/snapshots/<slot>.tar.zst`, one file per slot, and thaws it, also on failure.
The freeze and thaw run in the unsandboxed outer unit: `systemctl` inside the tar unit's empty root finds no `/proc`,
takes itself to be in a chroot and ignores both, which the first live move showed (#1688 gap 7). Stopping the outer
unit, or its timeout, stops the tar unit before the thaw, so a cut-short tar never replaces the last good snapshot;
`checks.x86_64-linux.worker-snapshot-vm` reads `FreezerState=frozen` while the tar runs. After a good snapshot the
outer unit (`scripts/worker-snapshot.py`) writes `worker_snapshot_bytes`, `worker_snapshot_seconds` (the tar unit's
run) and `worker_snapshot_last_timestamp_seconds`, labelled `slot` and `host`, to
`/run/node-exporter-textfile/worker-snapshot-<slot>.prom`; a failed one leaves the last good snapshot's file, and a good
one whose metrics cannot be written logs that and still succeeds.
It keeps modes and `user.*` xattrs and leaves out `target`, `.devenv`, `.direnv` and `node_modules`, so a task stays
near its measured size (16M median, 250M largest on dev1, #1688 R1). `find` lists the session directories that exist,
entering only their parents and never a symlink, so a missing one is skipped; any read error, by `find` or tar, fails
the start, so the slot's last good snapshot stays and that run's own `.part` (`<slot>.<id>.tar.zst.part`) is removed.
tar runs as root but sees only the store, `/bin/sh`, the slot's home, the snapshots directory and, read-only, the
environments' cgroups, so a symlink in a guest's home leads nowhere else. The guest is frozen for the whole tar: tar
starts only under the slot's lock (`snapshots/<slot>.lock`) through `worker-reset --frozen`, which fails the snapshot
unless `cgroup.events` shows the guest frozen or stopped, `work/<id>/repo/.git/HEAD` is still there (a regular file,
with no symlink on the way) and the slot's snapshot holds this task or one whose `repo/.git/HEAD` is still in `work/`,
and is no archive a reset recorded in `snapshots/<slot>.discarded` (below).
The gate reads no `task.json`: a task is its GitHub issue (its `agent:pool-*` labels, `Slot:` comment and branch
`pool/<repo>-<N>`), and its id is the `~/work/<repo>-<N>` dir that holds the issue's checkout at `repo`, so the
checkout's `HEAD` marks the task as present. Only after tar succeeds, and `cgroup.events` still shows the guest frozen
or stopped (else the `.part` is dropped and the snapshot fails), does the gate, still under the
lock, sync the `.part`, rename it over `<slot>.tar.zst` and sync the snapshots directory, so a reset that takes the
lock next reads the new archive whole and a failed or killed tar never replaces the last good one. The outer unit's
thaw waits for the same lock. So a reset's thaw that won the lock first never yields an archive of a running guest, a
reset that stopped partway never yields one of its remnant, and a snapshot never replaces the only copy of a task a
reset discarded, even when its id comes back to the slot. After a reset, `worker-reset-keep@<slot>` (the picker's step
after it) renames the slot's archive to `snapshots/kept/<slot>-<sha256>.tar.zst` on the same filesystem, so the next
`worker-snapshot-<slot>@<id>` runs; that snapshot also runs the same `worker-reset --keep` (unsandboxed, as root, its
refusal ignored) before its freeze, so a reset started by hand without the keep never blocks every later snapshot of
the slot (#2176), and the gate still refuses while the keep cannot move the archive. It takes the slot's lock without waiting and renames only when
`snapshots/<slot>.discarded` lists that archive's sha256 and holds no other token, and no kept file of that name
exists, and neither the archive nor `kept/` is a symlink; any other state exits 1, fails the unit and moves nothing. It runs as root with only `CAP_DAC_READ_SEARCH`
(to read the checker's 0600 record), in an empty root holding the store and the snapshots dir, the record and lock
read-only. Nothing prunes `kept/`: kept archives grow until a later decision, and each is a discarded task's only
copy. worker-metrics exports their total as `worker_kept_bytes` and their count as `worker_kept_archives` per host,
no series when `kept/` is missing, unreadable or over 1024 entries (#1890). A reload of `container@<slot>` meanwhile fails at once rather than
hanging (#1688 R3). A task id with no `work/<id>/repo` checkout fails the start (`AssertPathExists`) before the freeze, so
a typo never replaces the slot's snapshot with an empty archive. Claude Code asks for folder trust in a git checkout whose own root is not trusted, and trust on `~/work` does not cover it, so `worker-start OWNER/REPO N` (in every guest) requires `work/<repo>-<N>/repo` to be the root of a git worktree at its own path with that origin, trusts exactly that root in `~/.claude.json` and prints it; the resume then reaches its prompt with no dialog. The thaw is unconditional: snapshotting a slot that
was already frozen (a `usage_limit` pause) resumes it, so freeze it again afterwards.

In the guest's fish, with `REPO` (`OWNER/REPO`), `N` and `SID` set, the resume launches only when `worker-start` succeeded (a refused task
prints nothing, and a bare `cd` would go home and still launch):

```fish
set -l root (worker-start "$REPO" "$N")
and cd -- "$root"
and claude --resume "$SID"
```

The move extracts inside the destination guest as its own user, which maps the owners and never writes under a guest
root from the host. The guest's transient unit has no `tar` or `zstd` on its PATH, hence the absolute path and the
`--setenv` (#1688 R1):

```sh
ssh deploy@<src> sudo -n cat /var/lib/workers/snapshots/<slot>.tar.zst \
  | ssh deploy@<dst> sudo -n systemd-run -q --wait --pipe -M <dst-slot> --uid=lukas \
      --setenv=PATH=/run/current-system/sw/bin /run/current-system/sw/bin/tar --zstd --xattrs -x -C /home/lukas
```

Removing a declaration only stops the environment: nothing deletes its home.

`worker-reset@<slot>` freezes the guest, then its sandboxed `worker-reset-checker@<slot>` drops every `~/work/<id>`
only when the slot's snapshot holds it: take a
fresh `worker-snapshot-<slot>@<id>` first, and with two task dirs in `~/work` one snapshot covers neither and both
stay. Every regular file must equal a member's bytes (a hard link member counts as its target), every symlink its
target and every dir must be a member, each with the same permission bits and `user.*` xattrs, read after the freeze;
times and sizes count for nothing. A path the snapshot lacks may go only when it lies in a worktree directly under the
task dir, `repo` or another dir holding a `.git` (a reviewer's `merge-wt`, #2275), a component of it below that root is a
real dir (not a file or symlink) named as a build dir (`target`, `.devenv`, `.direnv`, `node_modules`, the snapshot's
exclusions, which the `worker-reset` check holds equal), `git ls-files` in that worktree lists nothing there as tracked or as untracked and not ignored, and no dir
below the worktree's root down to it is a git dir (a `.git` entry in any case, a `packed-refs`, `gitdir` or `commondir` file, `HEAD`
with `objects` or `refs`, or a `refs` holding `heads`, so rustdoc's module dir `refs/` is no git dir, #1872) and the path is no git pack, index or reverse index (by name and magic) and no
loose-object dir (two hex characters holding 38- or 62-hex names); ignore rules only ever add refusals. Any
`objects/info/alternates` in the task keeps it, and so does a symlink the snapshot holds whose target starts with `/proc`,
that resolves outside the home other than under `/nix/store`, or that resolves, through any number of links, to an
existing path in the task the snapshot lacks (an object store moved into `target/` behind a link), and a dir the guest user neither owns nor may write, so no
discard stops partway for want of permission. Before it removes a task dir the checker unlinks its
`repo/.git/HEAD`, never through a symlink, so a discard that stops partway leaves a remnant the snapshot's gate
refuses, and the slot's snapshot stays that task's only full copy. Before that first unlink it appends the
snapshot's sha256, on a line of its own, to `snapshots/<slot>.discarded` and syncs it: a 0600 file tmpfiles makes for
the checker's uid, append-only (`chattr +a`, so even root only appends), in the root-only snapshots dir the guest
never sees, bound into the checker without a leading `-`, opened to append and never created, so a missing or
unwritable one refuses the reset with nothing discarded. The snapshot's gate refuses to replace an archive whose
sha256 is listed there, and refuses any replacement while the file is missing or unreadable (`sudo
systemd-tmpfiles --create` restores an empty one) or holds a token that is no sha256 (a torn record: repair it by
hand). A gate refusal other than a running guest exits 3, which the tar unit and the outer unit (worker-snapshot.py
exits 3 when the archive was not replaced) count as success, so a refused snapshot leaves no failed unit and no
degraded host (#1879); the picker's chain then runs the reset, which discards nothing the archive lacks. So neither a task id dispatched to the slot again (`<repo>-<N>` can come back) nor a `git init` in a remnant
replaces the only copy of a discarded task. The checker binds the archive as a file, so a reset started while a
snapshot renamed its `.part` over it would see the old one: it refuses, discarding nothing, when that archive has no
link left, once after it takes the lock and again before its record; start it again. The record holds the archive,
not the task: restoring a discarded task on the same slot and snapshotting it again is refused until the archive is
moved off the slot, and so is every snapshot after a reset that was stopped just after writing its record. To clear
it, `systemctl start worker-reset-keep@<slot>` (above), or move the archive (below) and then `sudo mv` or `rm` it off the slot: a listed hash then matches no archive and
blocks nothing, and a copy of that archive put back is refused again. To lift every record at once, only once each
listed archive is held elsewhere: `sudo chattr -a /var/lib/workers/snapshots/<slot>.discarded`, `sudo truncate -s 0`
it, then `sudo systemd-tmpfiles --create` to make it append-only again. A refused reset, or one stopped by
a thaw before its first discard, records nothing. One blocked dir keeps them all and the checker names it and why, then
exits 3, which its unit counts as success, so a refusal leaves no failed unit and no degraded host (#1875), and a
clean unit does not mean `~/work` is empty. An unfrozen guest, before or after a discard, exits 1 and fails both units; a
dir that still will not go after making its parent writable is named, the snapshot then holds that task's only full
copy, and the rest still go. A tmpfs or FUSE mount the guest makes over a task dir is not on disk, so neither the
snapshot nor the reset sees it: it is in-container state that a restart drops too. As with the snapshot, the freeze
and thaw run in the unsandboxed `worker-reset@<slot>`, which in ExecStopPost stops the checker before it thaws, so a
stopped or timed-out reset never discards after the thaw; `checks.x86_64-linux.worker-snapshot-vm` reads
`FreezerState=frozen` while the checker runs, and has it refuse a task with a file the snapshot lacks and discard
the task once it matches. The checker runs as the slot's mapped guest
user in an empty root with no network, devices or capabilities, since `git ls-files` reads a repo the guest wrote; it
binds the slot's home, whose parent is root's, at the guest's own home path, so the guest's absolute symlinks resolve
as they do in the guest, and refuses a symlinked `~/work`, so the guest cannot point it at another host dir. The checker holds the slot's lock (`snapshots/<slot>.lock`) and each
unit's thaw and the snapshot's tar wait for it, so neither unit thaws the guest inside the other's work, and a
container start waits for `worker-reset@<slot>`. The checker re-reads `cgroup.events` before each discard and stops, discarding
nothing more, once the guest is neither frozen nor stopped. The reset's thaw also resumes a `usage_limit` pause. The
freeze is by unit name, so a running guest is frozen before the checker reads its `cgroup.events`; a missing file is
a stopped slot and counts as not running. The reset still needs a running slot: on a stopped one the checker fails
at 217/USER, since the slot's mapped uid has a user record only while its container runs, and discards nothing.
Resetting a stopped slot is a known follow-up. The path follows the container's slice (the agent slots sit in
`environments-agents.slice`, nested under `environments.slice`), and the
`worker-reset` check pins it for every slot.

`worker-reset` guards against accidental loss and against git layouts that make archived git data depend on paths the
snapshot leaves out. Anything else a guest deliberately places under a build dir is disposable by policy. A task id
may come back to a slot; `snapshots/<slot>.discarded` (above) keeps the old task's archive. A repo that does not ignore its build dirs cannot reset, because tar leaves out a
`target` or `node_modules` at any depth. A link the snapshot holds into build output keeps the task, failing safe: remove the
link or keep its target outside the build dirs before the snapshot.

The store is the host's, read-only, with builds going through the host's daemon, so anything one environment or the host
built is there for the next.

## Alerts

`container@<name>`, `dev-env-egress` and `exec-pool-push-filter` call `dev-env-alert@` on failure, which posts to
`sam.workers.ntfyUrl` (on a runtime host `sam.fleet.pageUrl` by default). `sam.workers.ntfyUrl = null` turns it
off (`services.devEnvironments.alert` is the program they call).

## Permissions

A guest's Claude runs with `CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS=1` (claude-code
2.1.311 or later, guests only). Any Bash deny or ask
rule turns that variable off, so a guest drops the fleet's Bash deny rules; real hosts keep them. A push that skips the
pre-push gate (`--no-verify`, `-c core.hooksPath=`) meets the guests' own `no-verify-guard` PreToolUse hook, which
denies with exit 2 and never asks.

### Guest root and the host

nixpkgs' container module binds `/nix/var/nix/{profiles,gcroots}/per-container/<name>` read-write with an identity
idmap, so guest root there can create files owned by any host uid below 65536, root included. Both parents are
mounted `nosuid,nodev,noexec` (the state dir `nosuid,nodev`) on every host that declares instances.

## What fails at build

A wrong declaration fails evaluation with a message naming the option, never
at runtime:

- a name that is not `[a-z][a-z0-9-]`, longer than 11, the host's own name,
  already in `networking.hosts` or another `containers.<name>`, or hashing to
  another instance's address;
- sizes not in systemd syntax (`[1-9][0-9]*[KMGT]?`); reserves summing above
  the pool;
- a host interface address in `10.233.0.0/16`; a `stateDir` outside
  `/var/lib/<name>`; `blockedNetworks` with `networking.nftables.flushRuleset`;
- the user missing or its declared uid differing;
- a claude instance on a host without the `claude_oauth_token` sops secret.

## Reach it

The host resolves `<name>` and `<name>.<prefix>` to the guest (`networking.hosts`). Hostname inside:
`<prefix>-<name>`. A task's log: the `journalctl` line `agent-run` prints.

## What survives what

The root is ephemeral (rebuilt from the store at every start); the home is bound from
`/var/lib/workers/<name>/home` on the host, and `agent-run` empties it except `~/.cache` before each task. Home
Manager activates on it at every boot (collisions are kept as `*.backup`).

| Event | Effect |
|-------|--------|
| Fleet-wide guest change (a module, Home Manager, nixpkgs) | the switch skips a running slot (`restartIfChanged = false`, no reload); `container-idle-restart-<slot>` restarts an idle slot into the new system, a busy one moves at its next start |
| Change of `memory` or `cpu` | the container unit's cgroup properties change at the daemon-reload, live |
| The guest user's manager killed | the guest's `user@` restarts it after 5 s, at most 3 starts in 10 minutes |
| Removed from the config, deployed | units stop, the home is kept |

Work leaves an environment only by `git push` from inside it.

## Made of

- `/nix/store`, the nix db and the daemon socket are the host's (stock
  containers), so `nix build` and devenv use the host's store; `lukas` is not a
  trusted user on acer, msi and asus.
- `~/.cache/nix` is the instance's own directory, `<stateDir>/<name>/nix-cache` on the host.
- `/run/work-locks` (`modules/core/work-locks.nix`) is the host's directory,
  bound read-only into every environment: `flock -o /run/work-locks/<lane>.lock`
  in a guest and on the host take the same lock. The heavy lane is
  `sam.workLocks.heavyLanes` files (`heavy-work.lock`, then `heavy-work-2.lock`
  and up, #2226), so that many heavy jobs run per physical host. Every host has
  1 today: each lane is budgeted 5G of nix-daemon's MemoryMax, and msi's is 5G
  since #2469. A guest's nix wrapper takes a lane itself through `heavy-lane`
  (`modules/workers/heavy-lock-wrappers.nix`), waiting on every lane at once and
  holding the first one let go, so a session never takes a lane file by hand;
  `nix-instantiate --parse` (the lints) takes none. worker-metrics labels each
  lane's series `lane="heavy-work"`, `lane="heavy-work-2"`.
- The guest's nix sends the host's `max-jobs`, `cores`, substituters and keys:
  the daemon takes a client's values over its own, so a guest left on defaults
  lifts the host's build bounds and skips the fleet's store caches.
- The guest imports the fleet's `core/system.nix`, `core/users.nix`,
  `core/packages.nix`, the pinned known hosts and the Home Manager wiring
  every host gets (`fleetHome` in `flake-modules/nixos-configurations.nix`).
- `<nixpkgs>` in a guest is the nixpkgs its system is built from (`nix.nixPath`,
  no channels).
- The guest evaluates on the host's nixpkgs instance, so overlays and
  `nixpkgs.config` belong on the host; a guest overlay fails an assertion.
- Network: a veth pair, `10.233.<i>.1` host side and `10.233.<i>.2` inside,
  `i` hashed from the name (a collision fails eval); NAT for egress. A fleet guest resolves through the fleet's DNS
  host (`services.devEnvironments.nameservers`).
  `services.devEnvironments.blockedNetworks` (the private
  and link-local ranges, set by the runtime-host role) drops forwarding from every
  `ve-*` interface to those networks and new connections from a guest to the
  host itself, DNS and the fleet's store caches excepted: an
  environment reaches the internet, not the LAN, another environment or its
  host. The rules are the nft table `inet dev-environments`, which
  `dev-environments-firewall.service` replaces in one transaction on start and
  reload and destroys on stop; every instance's `container@` requires it.
  Decision and consequences: `docs/adr/0067-guest-firewall-nft-table.md`.
- Headless guest: no Herdr server, repo-sweep or flake-update timers,
  gpg-agent, dconf or guest firewall; `flake-registry` is empty and `nixpkgs`
  resolves to the store's.
- The logins stay on the host. `dev-env-egress` (Caddy) listens per instance
  on the instance's veth host address `10.233.<i>.1:<port>`, where the guest calls it: the listener is the
  instance's identity (ADR 0067). No guest binds a host socket; the proxy's one unix socket is the push filter's
  callback, `/run/dev-env-egress-push/push.sock` (its own runtime directory, since the filter has no network). `anthropic` adds the Claude login
  to `/v1/*`; the guest holds a placeholder and
  `ANTHROPIC_BASE_URL=http://10.233.<i>.1:4100`. On a `nativeOtel` host, `otel` passes a claude instance's
  `POST /v1/metrics` and `/v1/logs` to the host's native-otel-relay stamped `X-Otel-Worker: <name>`, so the guest's
  Claude Code and Codex export to `http://10.233.<i>.1:4117` with no token.
  With `egress.github.repos`, `github` adds the owner's GitHub token to git smart-HTTP and
  `/repos/<owner>/<repo>` REST calls for those repos, everything else 403.
  The token is the `token` and `basic` secrets of `sam.workers.ghTokenFile` (the owner's sops file, ADR 0099),
  root's alone under `/run/secrets` and read by Caddy only as the proxy unit's credentials: every slot host signs its
  own calls, and no home is read. Without the file a host with a GitHub site fails its evaluation, naming it.
  It also refuses the repository's administration and any URI with an encoded slash, backslash, dot or
  percent, `..` or `//`. Git reaches it through `10.233.<i>.1:4102` (`insteadOf` for `https://github.com/`,
  `git@github.com:` and `ssh://git@github.com/`), gh through `http_unix_socket` at the guest's
  `/run/github-egress.sock`, whose `github-egress` socket-proxyd forwards to that address, with a placeholder
  `GH_TOKEN`. The `ticket1` instance sets `egress.github.gitOnly` to deny REST access.
  `lane` (`10.233.<i>.1:4108`) passes `/v1/` and `/livez` to acer's llm-gateway.
  The `agent<n>` slots use the batch `pi-lane` project for `local` and `auto`. The dedicated
  `ticket1` slot uses the batch `pi-ticket` project for `local` alone (tier 3, Paddock on asus).
  The root oneshot `agents-lane-key` extracts both keys for host signing. Each guest has a dummy key.
  Requests are in `journalctl -u dev-env-egress`, logger
  `<service>-<name>`. A rotated token restarts the proxy: sops restarts it for
  the Claude login and the `ghTokenFile` secrets.
- The host user's own GitHub site (#2090). On a host with `sam.workers.slots`, the same proxy serves
  `http://127.0.0.1:4102` to the host user alone (the guard's uid rule, as for the other `hostEgress` sites; bound to
  127.0.0.1, so no guest and no LAN address reaches it), for a pane that works on the host with no token and no gh
  login. It is the guests' site with two differences: its pushes create or move `refs/heads/pool/*`, `fix/*`, `feat/*`,
  `dash/*` and `docs/*` branches (the filter's slot `<host>-host`), and of an issue's routes it passes comments alone.
  So, for a repository of `sam.workers.repos`:
  - fetch or push a branch: `git push http://127.0.0.1:4102/<owner>/<repo>.git HEAD:refs/heads/feat/<name>`
    (the URL as given, or as a remote; no `insteadOf` is set for the host user);
  - open a pull request, draft or not: `curl -sS -H 'Content-Type: application/json' -d '{"title":"...","head":"feat/<name>","base":"main","draft":true}' http://127.0.0.1:4102/repos/<owner>/<repo>/pulls`;
  - comment on a pull request or an issue `<n>`: `curl -sS -H 'Content-Type: application/json' -d '{"body":"..."}' http://127.0.0.1:4102/repos/<owner>/<repo>/issues/<n>/comments`
    (the filter adds the last line `-- <host>-host`);
  - read: `curl -sS http://127.0.0.1:4102/repos/<owner>/<repo>/pulls/<n>`; edit a pull request's title or body by `PATCH`.

  Refused, as for a guest: `main`, tags, deletions, merges, reviews, labels, rulesets and every other administration
  path, releases, contents, the refs API, workflows, other repositories and all of `/graphql`. So `gh pr create`,
  `gh pr comment` and `gh pr ready` do not work through it (each is GraphQL): a draft is marked ready, and a PR is
  merged, from a host with a login. `gh` itself is not pointed at the site.

  Refused on this site alone, because the host user's browser passes the uid rule too: any request with an `Origin`
  or a `Sec-Fetch-Site` header, so the site cannot be opened or called from a browser, and a push whose
  `Content-Type` is not git's own (`application/x-git-receive-pack-request`; a hand-made `curl` push must set it).
  `dev-env-egress.service` requires `dev-environments-firewall.service` and starts after it: with the guard stopped
  or failed the proxy is down, the guests' sites with it, and the guard's failure pages.
