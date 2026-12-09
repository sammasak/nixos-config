# ADR: Execution pool contract (v0.1, #649)

Status: proposed with #649's PR, for the owner to accept by merging. Epic: #646. This record freezes the data contract
and the owners; it adds no daemon, database, socket, port, Nix option or host change.

## Owners

| Concern | Owner | Where |
|---|---|---|
| Static slot capacity (how many reusable nspawn slots a host declares, their closure, cgroups, egress) | NixOS `homelab.execPool` into `services.devEnvironments`, changed only by a reviewed deploy | `modules/workers/core.nix`, `modules/workers/default.nix`, `modules/workers/execution-pool.nix` |
| Task and attempt state (queued to terminal, leases, epochs, idempotency keys) | the queue (#651, PostgreSQL) | `pkgs/exec-pool/src/queue.rs`, CLI `exec-pool-queue`; on acer (`modules/homelab/exec-pool.nix`) |
| Slot assignment on a host (claim, start, stop, sanitise, resource accounting) | a host-local runner (#652) | `pkgs/exec-pool/src/runner.rs`, `exec-pool-runner`; `modules/homelab/exec-pool-runner.nix`, on acer and msi, one per slot |
| The inner tool loop | the native Claude, Codex and Pi CLIs, unchanged | `docs/herdr.md` |
| Viewing sessions | Herdr: a session turn's agent is in its slot's pane, never the source of queue truth | `docs/herdr.md` |
| Power windows and placement facts | `sam.fleet.hosts.*` | `modules/core/fleet.nix` |

A task is not a container, a deploy, a Herdr pane or a CLI session. Workers hold no queue credential and no host
privilege.

## Contract

`pkgs/exec-pool` (a library, built and tested by `nixos:exec-pool-test`) defines `TaskSpec`, `Attempt`, `Slot`,
`CheckpointRef` and `Receipt`. Each carries `schema_version` (1). Another version, or a workdir that is empty,
absolute, holds `..` or NUL, does not deserialise. `validate()` then rejects, per record, the identifiers it names as
empty (for a task also an empty `argv`), a task capability outside the granted set, and an attempt whose placement
disagrees with its status (required while leased, running or checkpointing, absent while queued or waiting). Every
record rejects unknown fields, so no token, secret or credential can ride along: a task names a `credential_class`
the host resolves. `TaskSpec::fits` admits a slot only when it is idle, offers the task's agent and capabilities, is
reserved for nothing or for a capability the task requires (`SlotReserved` otherwise), and equals every pin the task
sets (`runner_version`, `nix_closure_digest`, `agent_version`, `skill_revision`, reserved for #657). A slot's optional
`reserved` must be non-empty and among its own capabilities; a runner that sends none (one from before it) is
unreserved.
`CheckpointRef` names where a parked session's work is on its remote: `uri` the repository and full ref name, `digest`
the commit (`absent` before anything was pushed) and `generation` the lease epoch that parked it. It names no host.

States (`pkgs/exec-pool/src/state.rs`, snake_case on the wire):

```text
queued -> leased -> running -> checkpointing -> waiting | queued | succeeded | failed | needs_review | cancelled
waiting -> queued            (a wake: for a session task, a message in its inbox)
leased  -> queued            (lease expired before its start was accepted)
running | checkpointing -> needs_review   (lease expired: effects unknown, never replayed blindly)
needs_review -> succeeded | failed | queued   (resolve: an operator's explicit decision, never automatic)
queued | waiting | needs_review -> cancelled  (cancel_task; a live attempt is marked and its runner stops it)
any return to queued with no attempt left -> failed
```

One `Attempt` id spans every lease of that attempt, told apart by the epoch, which is why a `Receipt` is keyed by
attempt and epoch. A lease and an expiry bump the monotonic lease epoch. Every event names the epoch it was decided on
and one that is not current is rejected, so a holder whose lease expired cannot complete and a re-delivered lease
cannot land twice; an expired lease is reconciled rather than handed to a duplicate attempt. That needs one rule of
the runner (#652): it begins no work before its `start` is accepted, so `leased -> queued` is only ever a lease that
ran nothing. An attempt's placement (host, slot) is cleared on `queued` and `waiting` and kept on `needs_review` for
review. Delivery is **at-least-once**: a resubmission under the same idempotency key returns the task already queued,
a different task under that key is refused, and no external effect (a GitHub mutation included) is claimed
exactly-once. A `Receipt` lists the effects an attempt reports, for reconciliation; it counts only with the `settle`
accepted at its lease epoch: `Receipt::settles` checks the task, attempt, epoch and outcome against the attempt the
settle left, and only a settle to succeeded, failed or needs_review takes one (and must). Every lease but one that
parks in `waiting` counts against `retry.max_attempts` (at least 1), so an expiring lease cannot loop. `TaskSpec`,
`Attempt`, `Slot` and `Receipt` each have a `parse()` that reads the version before any other field.

### Sessions, turns, park and wake (#656)

A task with `tasks.session` (queued by `exec-pool start`; the queue's side is under Sessions below) is a session: one
agent session (its id the queue's `session_uuid`) that lives across
leases. Each lease is one **turn**, and a turn ends in a **park** to `waiting`, never in a settle: `turn_end` when the
agent finished its turn, `turn_error` when its call failed or left no verdict (`turn_memory_kill` when the kernel's
OOM killer also killed a process of the slot during it: continued as an error is, told what was killed; the agent's
unit runs with `OOMPolicy=continue`, so such a kill alone ends only that process), `turn_timeout` when it was stopped at
the turn's time limit, `waiting_until` when it finished and asked for a timer or met a provider limit (later also `host_draining`,
`preempted`). A failed turn never fails the session. The time limit is `homelab.execPool.timeoutSecs`
(default 3600 s, the same bound as a one-shot run); while the host's scheduled gate holds
`/run/work-locks/scheduled-gate.lock` (a slot's evaluations do not wait on it), a run step's limit starts again from the
gate's end, and only the host's first three slots claim. A timed-out turn leaves a `continue` row, so the session resumes
its own transcript in a new turn told to check its last action; the third timeout in a row with no message read
since the first parks with no `continue` row and stays in `waiting` until a message. A turn that ends in an error
leaves a `continue` row due 10, 30 and then 90 minutes later for the first three in a row (a rate limit is not met
again at once): a new turn told its last one failed and not to repeat an outside change it cannot confirm, never a
replay; the fourth parks with none. Errors and timeouts mixed count as one run (a preemption or drain between them is
passed over), and each park retires an earlier continue still unread, so a backoff overtaken by a message never wakes
the session later. Either kind of session left with nothing to wake it is counted in
`exec_pool_sessions_stalled{host,reason}` and alerts as ExecPoolSessionStalled. A
**wake** is a row in the task's inbox due: a message (`exec-pool send`) at once, a timer (`exec-pool send --at`, or the
agent's own `pool-wait`) at its `due_at`. It queues the session again, and the next claim carries the turn's input (the task's prompt on the
first turn, the messages since on a later one) and `upto`, the last message it holds, which the park hands back. A
turn with no result, or whose lease was lost, goes to `needs_review` as any run does. The park records the result and
a `CheckpointRef`; any host that fits may claim the next turn. One-shot tasks keep the lifecycle above unchanged.

## Queue (#651)

PostgreSQL over a Unix socket only (`Store::open` refuses a TCP host), so the database's peer authentication is the
caller's. Schema `pkgs/exec-pool/migrations/0001_queue.up.sql`; forward-only in production, with
`exec-pool-queue migrate-down` dropping everything after the operator has exported what they keep. A claim takes the fitting queued
attempt of the highest priority (`tasks.priority`, -100 to 100, set by `submit` and `start --priority N` through
migration 0016, default 0; `exec-pool status` and `list` show it, migration 0022) plus one for every 10 minutes it has
waited queued, the oldest among equals, so a low one is not starved; nothing is preempted. It locks only the queued row it takes, `FOR UPDATE SKIP LOCKED`; every change runs `transition` and then the `attempts_fence` trigger, which refuses
a write that names any epoch but the current one (or none), moves the epoch by more than one, leases from anything
but queued, or touches a succeeded or failed attempt. One live attempt per slot is a unique index. A holder's event
after its lease deadline is refused; `reconcile` (at startup and on a timer) expires overdue leases. A database that
does not answer is `QueueError::Unavailable` (CLI exit 75), never an empty result, and a connection lost during COMMIT is
`QueueError::OutcomeUnknown` (exit 3): read the state (`Store::live_on` for a claim), never replay. The queue holds no GitHub or agent
token: the task's `credential_class` is resolved by the host. Prompt, argv and workdir stay in `tasks`; `events`
holds ids, states and reason codes.

Instrumentation (#658's first slice): every change is one JSON line on stdout, `{"msg":"state_change","change":{
task_id, attempt, lease_epoch, host, slot, from, to, reason, durations: {in_state_ms, since_submit_ms}}}`, and
`exec-pool-queue metrics` renders `exec_pool_queue_up`, `exec_pool_attempts{host,state,agent}`,
`exec_pool_queued_oldest_seconds`, `exec_pool_queued_claimable_oldest_seconds` (the oldest queued attempt whose agent and
capabilities an idle slot offers), `exec_pool_lease_overdue{host,state}`, `exec_pool_slots{host,state}` (busy, quarantined, idle: polled
in the last two minutes with no lease), `exec_pool_slots_declared{host}` (slots claimed for in the last week), the
histograms `exec_pool_queue_wait_seconds{host,agent}` and `exec_pool_run_seconds{host,agent}` and
`exec_pool_transitions_total{host,from,to,reason}` for a textfile collector; lease expiries are the transitions with
`reason="lease_expired"`. The queue renders every host's series on acer, so `host` is the slot's host from the queue's
rows (an attempt's or session's last lease, a turn's own lease; `none` before any), not the scrape's `node`. Ids, slots
and prompts stay in the log line, never in a label. Each slot's exec helper counts, in its own host's textfile,
`exec_pool_park_push_failures_total{slot}` (a park's push that failed, each try) and `exec_pool_prepare_failures_total{step}`
(a run that failed before its agent: the step's unit, or `admit`, `dock`, `list`, `manifest`, `turn`, `herdr`, `prompt`), split by `node`; such a run's result output is
`prepare failed at <step> (exit N):` and its stderr tail, so `exec-pool result` shows why. When the render fails for any reason it prints only `exec_pool_queue_up 0`
and exits non-zero; the collector installs stdout whatever the exit code, so a missing source reads as absent, not as
zero traffic or as the last good counts.
Every 5 minutes on each host with slots, `exec-pool-slot-probe` writes `exec_pool_slot_probe_ok{slot,check}` (1 passed,
0 failed) for each running, booted slot, from inside it as its user and with no model call: `dns` (github.com resolves),
`model` (a claude slot's model proxy lists models), `github` (the GitHub proxy serves a listed repository's refs) and
`run` (the probe ran and reported within 75 s, or 0 for a running slot whose manager does not answer); the file is
published whole or not at all, and a failed write exits 0 and leaves the file to age; alerts ExecPoolSlotProbeFailed
and ExecPoolSlotProbeStale (#1230).

On acer (`modules/homelab/exec-pool.nix`): database and role `exec_pool` in the host's one PostgreSQL server
(`modules/homelab/postgresql.nix`, which Authentik's database shares), peer over `/run/postgresql` alone; `exec-pool-migrate.service` runs `migrate` at start, and the minutely
`exec-pool-metrics` writes `/var/lib/exec-pool-metrics/exec-pool.prom`, alert ExecPoolQueueDown. The nightly
`exec-pool-backup` dumps the database beside it, on the same disk, like open-webui's backup; nothing copies it off the
host (lenovo pulls Authentik's dump alone, `modules/homelab/authentik-offhost.nix`), which a queue holding real tasks
needs before a runner lands.

## Agent adapter (#655)

`exec_pool::agent::argv(&task)` is what a runner executes in the task's workdir: a `none` task's own argv, or for an
agent task, whose argv is `[prompt]` or `[prompt, model]`, the agent's non-interactive call (`claude -p
--output-format json`, `codex exec`, `pi -p`, unattended as the workers run them, the prompt after `--`) under the
slot's own credentials and egress. `agent::outcome(agent, exit, stdout, stderr)` maps the exit to the settle: Claude's final
JSON `is_error` decides for Claude, the exit code for the rest; a signal, or a Claude run with no result, is
`needs_review`. Neither `failed` nor `needs_review` requeues, so no ambiguous external effect is replayed.

A run that met a provider limit (`exec_pool::limit::hit`, #1243) is never `succeeded`: `agent::outcome` makes it
`failed` whatever its exit, but a signal still makes it `needs_review`. A limit is a line in the shape the agent's
CLI prints one; for Claude only text Claude Code wrote for an error counts, for Codex and Pi a model line in that
shape cannot be told from the CLI's:

- Claude: the last stdout line's JSON, when Claude Code wrote it for an error (print mode's `is_error`, or a pane
  turn's last message Claude Code wrote for an API error, the verdict's `api_error`) and its text, at most 300 bytes,
  says the usage limit was reached or an API error 429; it resets at its `|<unix seconds>` or
  `resets <time or date> [(Zone)]` (the runner's zone without one), else 30 minutes on. Print mode's exact
  `Claude AI usage limit reached|<unix seconds>` counts whatever its `is_error`, but then resets 30 minutes on.
  A native Codex session turn's verdict (`codex::verdict`) is read by this rule too: when the turn failed on an
  `error` event Codex itself wrote, its message is the verdict's result with `api_error` set, so a `hit your usage
  limit` there parks the session the same way, its reset read as Codex's; the model's last message is never one.
- Codex: among the last five non-empty lines of stderr, an `ERROR: …usage limit…` line or a
  `■ …hit your usage limit…` one; it resets at its `try again at …` or `try again in …`, else 30 minutes on.
- Pi: among the last five non-empty lines of stderr, the gateway's `Error: 429 …` or `429 …`, which resets after its
  `retry-after`, else 5 minutes on; or an `Error: 429 …` among the last five of stdout, which resets 5 minutes on
  whatever it names. A pi-offload run (a pi task's check) is read the same way: a limit fails it whatever its verdict.

"stderr" here is the agent step's own, as it stood when that step returned (`ExecResult::run_stderr_tail`), before the
helper's hand-off, park and hand-back steps add their lines. A reset is kept between one minute and eight days on. A one-shot run that met one is `failed` (one stopped at its
time limit or whose guest went away is still `needs_review`, and its result's `outcome` says so too, whatever the
agent printed); a session turn that ended on one parks `waiting_until` the reset with a timer row naming the agent
and the time, not the line. When a run settled `failed` or parked `waiting_until` for its limit, that slot's runner
claims no task of that agent until the reset (`Store::claim_except`): they stay queued, and it goes on claiming the
others; it logs `limited` and `limit_reset`. The limit is that runner process's alone: another slot, or the runner
after a restart, meets it once more.

### A pi task's check (#1213)

`exec-pool submit --agent pi --check CMD [--rounds N] [--check-timeout S]` puts `command.check { cmd, rounds,
timeout_secs }` on the task (rounds 1 to 8, default 3; seconds 1 to 3600, default 900; the command at most 4096 bytes).
`submit_task` takes it on a pi task with no model alone (migration 0036), and the check is part of the derived key.
`agent::argv` then runs `pi-offload --class other --via exec-pool --repo . --model homelab/local --rounds N
--check-timeout S --check CMD --task PROMPT` (with `--project WORKDIR` when the workdir is not `.`) instead of `pi -p`,
the prompt behind `agent::PI_CHECK_PREFIX`: Pi works in pi-offload's own worktree and does not commit or push.
Before any hand-off step the helper lists the patch's files (`git apply --numstat -z`, `guard::files`) and refuses it when one is under a guard path (`homelab.execPool.piGuardPaths`, passed as `EXEC_POOL_PI_GUARD`; a missing or malformed value refuses too) or outside the task's `command.allowed_files` (a path, a one-level `*` glob or a `dir/`; check tasks only; a guard pattern may also start `**/` to match at any depth). Guarded: every file of the patch a check-form pi task hands off. Not guarded: claude and codex tasks, and the pool push filter. A plain `--agent pi` submit (no `--check`) is refused (`Error::PiNeedsCheck`), because a plain pi task pushes and opens its PR itself and nothing could inspect the result; Pi can still push `pool/<id>` through the slot proxy until the credential gate (#1209) closes: the task settles `needs_review` (`HandOffFailure::Guarded`), nothing committed or pushed, the patch left in the slot. The refusal is re-applied wherever a spec is read or stored: `TaskSpec::refuse_plain_pi` runs in `Store::submit`, `submit_task` and `start_session`, in the claim (`read_spec` skips a plain pi record, logging `claim_skipped_plain_pi`, so it is never leased) and in the runner's helper (`exec`, which does not run it and records `failed_step` `refused: ...`). The patch lives at `<HOME>/.cache/pi-offload/<run>/change.patch` in the slot home, which the settle does not touch (only a different home admitted to the slot, `admit_home`, drops it). The default guard list also holds the whole of `scripts/`, `flake.nix`, `.envrc`, `.sops.yaml`, `CLAUDE.md` and `.claude/` at any depth (`**/` prefix), and the guard itself (`pkgs/exec-pool/`, `modules/homelab/exec-pool-options.nix`); an empty `piGuardPaths` fails evaluation. A review task the shipper derives from a pi task carries neither its `check` nor its `allowed_files`.
pi-offload exits 0 only on `passed` (an exit 0 with any other status fails the task: `runner::StepsError::NotPassed`); then the helper takes its JSON line, which must be the last line of a stdout the
capture holds whole (`agent::offload`), and runs `Manifest::hand_off` in the guest, each step within 120 s: `git apply
--index` of its patch (only `<HOME>/.cache/pi-offload/<run>/change.patch`), a commit on `pool/<task id>` with a `Why:`
line, and a push of that branch. A failure of any of them fails the task. The result keeps the verdict in
`results.offload` (`status`, `rounds`, `pi_tokens`, `served_models`, `models`, `summary`, and for a task that did not
succeed `reason`: a rate limit when its summary holds the number 429, a failure after its last round or before it, an
empty diff, an internal error, no verdict at all, or a passed check whose hand-off failed; `agent::settled_offload`). The slot's run timeout (`homelab.execPool.timeoutSecs`, 3600 s by default) bounds pi-offload's whole loop, rounds and check runs included; a run it stops, a cancelled one or one stopped by a drain has its reason say so (`agent::RunEnd`). The reason says `timed_out`, `cancelled` or `drained`; a failed hand-off names its step (`exec-pool-apply`, `exec-pool-commit`, `exec-pool-pristine-dir`, `exec-pool-pristine`, `exec-pool-pristine-reset`, `exec-pool-pristine-config`, `exec-pool-push`) or the refusal (`ExecResult.hand_off_failed`), and a hand-off step that fails settles `needs_review`, not `failed`, as the check passed. The hand-off creates `Workspace::hand_off_dir` with `mkdir -m 0700` (anything already there, a symlink included, fails it), clones the committed branch bare into it (`exec-pool-pristine`), replaces the clone's config with one holding only `core.bare` and pushes from that clone, so the push reads none of the checkout's config Pi could write (`url.*.insteadOf` and `pushInsteadOf`, `include.path`, `core.gitProxy`, `core.sshCommand`, `ssh.variant`, `protocol.*.allow`, `credential.*`), nor the user's (`GIT_CONFIG_GLOBAL=/dev/null`): only the host-written system config, whose `insteadOf` takes the GitHub URL to the slot's egress proxy, the replaced `core.bare` and `runner::HAND_OFF_PINS` (which also pin `commit.gpgsign=false` and `core.fsmonitor=false` for the apply and the commit); every hand-off step runs under `env -i` with only `PATH` (git's and coreutils' directories), `GIT_CONFIG_SYSTEM=runner::SYSTEM_GITCONFIG` (`/etc/gitconfig`), `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0` and `GIT_SSH_COMMAND`, so no variable the guest unit inherits (`GIT_DIR`, `GIT_CONFIG_*`, `GIT_SSH`, `GIT_PROXY_COMMAND`, `GIT_EXEC_PATH`, `GIT_ASKPASS` and the rest) reaches it. It pushes to `runner::github_push_url`; a source with none is refused (`StepsError::NoPushUrl`), never pushed to `origin`. ssh is pinned to coreutils' `false` (`core.sshCommand`, `GIT_SSH_COMMAND`): the push goes over the proxy's HTTP, and a guest without the rewrite fails it rather than reading `~/.ssh/config`. Left open: a process the agent left running in the guest could still write the clone between the config's replacement and the push; the apply, the commit and the clone's upload-pack still read the checkout's config (author and content are Pi's, as the review reads them). The push is tried `HAND_OFF_PUSHES` (3) times within `HAND_OFF_SECS` (120 s); a failed push followed by a stopped try returns no failure, the stop being named by the run's own flag. Submit does not compare `rounds` × `--check-timeout` with `timeoutSecs`: the defaults (3 × 900 s plus Pi's time) can exceed 3600 s, so size a check's rounds to fit. A claim that skips an unparseable queued spec is logged (`claim_skipped_unreadable_spec`). A failed run is never retried on the lane
(`max_attempts` is 1); routing it elsewhere is the submitter's. pi-offload (`pkgs/pi-offload`, devenv-platform's
script, shellchecked at build) is in the guest of every slot offering `pi`, which an assertion in
`modules/workers/execution-pool.nix` holds.

A runner before 36 cannot parse a task with a check, and its claim fails on any queued one. So a runner at 36 skips a
spec it cannot parse and marks its slot `reads_check` after each claim's upsert; any upsert that does not mark it (a
runner before 36, a rolled-back one included) clears the mark, and `submit_task` refuses a check (`XP412`, naming the
slots) while any slot seen in the last 30 days is unmarked: deploy every runner before the first check, and cancel
queued check tasks before rolling a runner back below 36. A host off for longer than 30 days that comes back on an older
runner is outside the gate.

## Runner (#652)

`exec-pool-runner-<slot>` (`modules/homelab/exec-pool-runner.nix`, `homelab.execPool`'s `runner` role; on acer for `pool1` to `pool4`, and
on msi for its slots against acer's queue as `exec_pool_runner` over TCP) loops: `reconcile`, `claim` for its slot
(its agents and capabilities; with a poweroff timer only while the claim's hold ends before it), `start`, then
`systemctl start exec-pool-exec@<slot>`, then `checkpoint` and the settle or park, the result recorded
(`Store::record_result`: outcome, exit code, up to 16 KiB of output, the branch, a pi check's verdict), then `dev-env-reset@<slot>`. The lease
is 300 s and the runner renews it every 10 s while the helper runs; each heartbeat reads a cancel its submitter asked
for, and a cancel, or a lease found lost, writes the marker the helper stops the run at. A polkit rule lets `exec_pool`
start those two units of its own slots, and clear the failed state of its reset, and nothing else.

The helper `exec-pool-exec@<slot>` runs as root and has no queue access. It reads the versioned manifest
(`runner::Manifest`: slot, attempt, epoch, task, and a session turn's `session { uuid, input, upto }`) from
`/run/exec-pool-runner/<slot>/`, refusing a symlink, and admits it only to a slot home `dev-env-reset@` replaced since
the last run (`workspace::admit`). In the guest, as its user and through `systemd-run -M`, every step an argv and never
a shell string: a one-shot run makes its workspace `~/attempts/<hex attempt>-<epoch>/{home,work,tmp,out}`, clones
`source.repo` into `work`, checks out `source.rev` (an agent task on `-b pool/<task id>`, with the hand-back rules
before its prompt) and runs `agent::argv(&task)` in `command.workdir` with that HOME and TMPDIR, stopped at
`timeoutSecs`. Before and after, `git ls-remote` of the task's branch tells whether the run handed code back. Up to
1 MiB of each stream and the result go to `/var/lib/exec-pool-exec/<slot>/<hex attempt>-<epoch>/`, kept 30 days.
The agent step's stdout and stderr also go there as they come, its tail kept (`turn_log`: two `agent-<offset>.log`
segments, at most 256 KiB together); the runner puts that tail in the queue's `turn_logs` (migration 0015) at every
heartbeat and once more before the settle or park, so `exec-pool logs ID [-f] [--turn N]` reads a turn, running or
not, from any host, at most 10 s behind. It holds only what the agent printed, which its transcript holds too.

### Session state: the branch, the snapshot, the transcript

A session's durable state is two things, and nothing else of a turn survives its park: its branch `pool/<task id>` and
snapshot ref on the task's remote, and the agent's transcript in the queue. No tree is copied between hosts.

A turn runs in the slot's **dock** `${stateDir}/.sessions/dock/<slot>/cur`, which the guest sees at `/session/cur`
(root-owned 0711, its `home` and `work` the guest user's), the same path in every slot on every host: HOME
`/session/cur/home`, cwd `/session/cur/work/<workdir>`, TMPDIR in the slot home's workspace as for a one-shot run. The
helper makes it afresh each turn (`workspace::Dock`), with the transcript the runner put beside the manifest at
`/session/cur/transcript.jsonl` (0640, the guest's group).

**Resume** (every turn, any host): the guest lists the branch and the snapshot ref on the remote (`git ls-remote`
through the slot's GitHub sidecar), clones the repository into the empty checkout and, by what the listing shows
(`snapshot::Resume`): nothing pushed yet, a new branch at the task's rev; the branch alone, the branch at its commit;
a snapshot, the snapshot fetched, the branch at its parent and the snapshot's tree restored into the working tree only
(`git restore --worktree --no-overlay`), so it reads as uncommitted changes, untracked files included. The remote is
not changed. Then the guest user's current Home Manager files are linked into the empty HOME, the transcript copied to
`$HOME/.claude/projects/<project>/<uuid>.jsonl`, and the agent runs with `--resume <uuid>` when the probe finds it,
`--session-id <uuid>` (and the hand-back rules) when not; a probe that does not finish fails the turn's preparing.

**The agent step.** Interactive Claude as a named worker ran it (`fish -c 'claude $argv'`, Herdr's launcher with the
worker settings, `--dangerously-skip-permissions`, no `-p`), as the step unit `exec-pool-task` inside `dtach -N
/session/cur/home/.exec-pool-agent.sock` (the path's one source is `pkgs/exec-pool/agent-socket`, which exec-pool and the
slot's `turn` both read); the helper opens a workspace in the host user's Herdr (`pane::label`: the slot
and the task's key) whose pane runs the slot's entry point `<prefix>-<slot> turn`, which attaches to that terminal over
the slot's ssh as `claude`, so Herdr sees and names the agent (`pane::agent_name`: the task id) and the owner watches
and types into it there. Once Claude draws its prompt the helper prompts the turn's input with `herdr agent prompt`
(over 3000 bytes it is written to `/session/cur/home/.exec-pool-input.md` and the prompt names the file). The agent is
idle when Herdr reports it idle or done at a state after the prompt for 5 s (`pane::TurnWatch`) with nothing of its
own left running in the turn's unit: a Bash tool command (`pane::tool_shell`), an unfinished subagent, or a detached
job (`nohup` or `setsid`, `pane::detached`: a process in the unit's cgroup adopted by the container's init, in a
session that is not the agent's) keeps it
busy, the time limit still the bound; a job started outside the unit (`systemd-run`) is not seen and dies at the park. Idle is the session's
**pause**: the agent stays in its pane for `homelab.execPool.idleGraceSecs` (120 s; `idleGraceBusySecs`, 60 s, while a
task is queued and no slot is idle on any host), and whatever the owner types in the pane, or a message `exec-pool send`
puts in the inbox meanwhile (handed over in the turn hint `turn.json` beside the manifest, `runner::TurnHint`, every
heartbeat; the helper prompts it, and the park marks it read), works on in the same turn. Once the grace runs out (at
once when the agent called `pool-wait`) the helper closes Claude with ctrl+c twice and the turn parks as `turn_end`
(`waiting_until` with a timer); its verdict is its transcript's last assistant message (`pane::verdict`). The time
limit counts the agent's work since it last idled, wrote its transcript or a subagent's or ran its own job, so a
pause never times a turn out and a working agent is cut only after the limit with no write and no job, or four limits
with no pause (`runner_main::limit`); the helper's unit has no
start timeout of its own; a drain in the pause parks the turn as ended. A prompt that never reached the agent (no new
transcript line), a pane that did not open or Herdr not running parks the session as `turn_error` (failed step
`prompt`, `turn` or `herdr`) with its input **undelivered**: the park marks nothing read and a first turn stays first
(`turns.delivered`, migration 0018), so its next message wakes it with that input again, the task's prompt included.
Mail is prompted only into an agent Herdr calls settled, and marked read only once Herdr took it; a prompt Herdr refused
(a blocked agent) fails the step rather than press Enter into a dialog. Every workspace the turn opened is closed by id
after it. With `homelab.execPool.sessionSurface = "headless"` (no `EXEC_POOL_HERDR`) the turn runs in Claude's print
mode (`claude -p --output-format json`) instead, with no pane and no pause. Before the agent starts the helper writes the
startup dialogs a named worker's home has accepted into the session's `~/.claude.json`.

**Subagent calls** (#901): the verdict also lists the Agent (formerly Task) tool calls of the turn's own assistant
messages after its prompt (`pane::verdict`), each tool use once, as its short
`description` and `subagent_type`, never its prompt or output: at most 100, each field cut to 200 bytes, and their
count. The park records them on the turn's result (`results.subagent_calls`, `subagent_call_count`, migration 0029),
which `exec-pool result ID` shows, so a session's claim that an independent reviewer ran can be checked after its
transcript and slot home are gone. The result's fields are null, not zero, when the runner read no transcript: one it
could not read, a headless (`claude -p`) turn or a one-shot run, whose result line carries no tool calls; and on a
turn a runner before 29 parked (one not yet deployed, or rolled back), which moves the result's epoch past the
`subagent_epoch` the calls were written at; and on one a runner at 29 parked into a queue host not yet migrated to it.
The metrics read the 0029 columns unguarded, as they do 0021's: the queue host serves them once it has migrated. The count alone goes on `turns.subagent_calls` and
`exec_pool_session_subagent_calls_total{host,variant,shunt,agent}`, which adds no unknown turn;
`exec_pool_session_subagent_turns_read_total` counts the turns read, so an arm whose turns were not read is not one
that called no subagent.

**Park** (turn end, timeout, drain, cancel of the turn): after every turn whose prepare steps all ran, its agent reached
or not (`runner::Reach`, recorded on the result as `reach`: `unmade`, `made` or `ran`; a verdict that saw no run of its
input, as after a drain in the pause, parks too; one that never reached its agent, herdr down or its prompt refused,
waits out the push's retries below, then goes back to the queue once its push lands, or to `needs_review` if none does),
the agent having been told on its first turn and after every later turn's input to commit and push before it stops or
waits (`agent::SESSION_PARK`):
1. the transcript is copied out by the guest as its user into the runner's runtime directory (at most 32 MiB);
2. the helper makes a snapshot tree with git plumbing in a scratch index (`read-tree HEAD`, `add --all`,
   `write-tree`): tracked and untracked files, not ignored ones;
3. by `snapshot::plan`: when HEAD is the remote branch's commit and the tree is HEAD's, nothing is left and the
   snapshot ref, if one is there, is deleted; otherwise a snapshot commit on HEAD (`commit-tree`) is pushed to
   `refs/pool-wip/<task id>`, replacing the last park's (`+<commit>:refs/pool-wip/<task id>`). An unpushed commit
   is in the snapshot's history, so it comes back too;
4. the push is tried again with a growing pause for up to 30 minutes (each failure counted,
   `exec_pool_park_push_failures_total`), one more try after the first failure a cancel sees, however late
   (`push_again`), never stopped by a drain. A push counts only once a listing from outside the checkout (so its config,
   which the agent may have changed, does not apply) shows the ref at the pushed commit, or gone after a delete;
5. the runner parks with the result, the `CheckpointRef` of where the work is, and the transcript (`transcripts`,
   migration 0017: one row per session, lz4 compressed, at most 32 MiB, never older than the stored epoch). A turn that
   settles instead (a cancel, review, back to the queue) keeps the transcript it took too (`Store::keep_transcript`).
   A final session's row is kept 14 days for its audit and removed once a session goes final after that (migration
   0031); read it as `exec_pool` with `SELECT body FROM transcripts WHERE task_id = '<id>'`. It is never pushed to
   GitHub: it can hold tool output.

A park whose push did not get through is not a clean park: the turn goes to `needs_review`, whatever its stage and a
cancelled one too (its owner settles that one with `exec-pool cancel ID` once the dock's work is pushed or archived),
its dock stays with its work and is marked (`/var/lib/exec-pool-exec/<slot>/dock-busy`, which names it), and the runner
quarantines the slot without starting its reset (ExecPoolParkPushFailing, ExecPoolSlotQuarantined). The dock is removed
and its mark cleared only once the work is on the remote, or the turn's prepare steps never all ran. A transcript over
the bound also sends the turn to review and keeps its dock, so a session past 32 MiB quarantines its slot at every turn,
whatever its stage, even with its work on the remote.

The snapshot ref is outside `refs/heads`: it is no branch, so it opens no pull request, starts no CI and is never
merged; a later turn restores it as uncommitted work, which reaches a branch only through the agent's own commit and
push under the repository's hooks. Its push skips the checkout's hooks (`core.hooksPath=/dev/null`): they gate code
bound for a branch. It is the one ref the pool overwrites (`+`), and only that session's. The sidecar passes git's
receive-pack for a listed repository whole, so it limits no ref. The helper marks the dock busy before making it, so
whatever stops it before the close leaves the runner to quarantine the slot rather than reset and reuse it. Known
limits: a guest process outside the step units would keep running in the dock past the turn (none is started);
Pi runs no sessions; Codex's source support and rollout gates are described below. A needs_review session sent a message before its kept dock was pushed resumes
without that work, and nothing retries a kept dock's push after the park's 30 minutes (an operator pushes it); a
session whose transcript outgrows 32 MiB goes to review at every park; a branch pushed by someone else after the park
is not merged in at the resume (the checkout is the park's, so the agent's next push is refused until it merges); an
untracked nested repository is kept as a gitlink, its files lost, and a file over GitHub's 100 MB limit fails the push. Migration 0017 keeps
floor 9: until every runner host runs this binary, an older runner that claims a session turn finds no tree for its
checkpoint and sends the turn to review (no work lost, nothing replayed); this binary reads an older one's checkpoints
and drops their `hosts`. The result's `reach` (#1079) is additive the same way for a newer runner, but a runner rolled
back across it cannot parse a result a newer helper wrote: drain the session slots first, or expect turns in flight
to go to `needs_review`, settled by `exec-pool cancel ID` or a new `exec-pool send`.

**Codex persistence foundation** (#971): migration 0037 adds `codex_states` beside the
Claude transcripts. Its bounded payload and canonical native session UUID are written in the same transaction as
the park, result and inbox consumption. The native UUID is separate from the pool UUID, immutable for that task,
and unique across tasks. Format 1 is pinned to Codex 0.162.1; final attempts remove their state. A later Codex turn
without valid prior state goes to `needs_review`, allowing other queued tasks to be claimed. Only the live lease's
park transition can publish state; runners cannot write a parked archive directly. Old runner connections cannot
see Codex sessions through the attempts row policy, and a database trigger also requires native-state protocol 1
on a Codex session claim. New runner transactions set that protocol locally. The migration keeps floor 9 for
existing Claude sessions and one-shot tasks.

Migration 0038 admits `start --agent codex --model MODEL` alongside Claude through the existing session function,
and only with the `codex-sessions` capability, which `exec-pool start --agent codex` adds. Only the slots of a host with
`homelab.execPool.codexSessions` offer it, so a Codex session is refused while no such slot was seen in the last 4
days and is claimed only by one; no host sets it, so none takes a Codex session until a host opts in. One-shot Codex
tasks are unaffected. The protocol fence still rejects old runners. The adapter uses the existing Herdr turn, dock, snapshot and park paths. Codex gets
a dedicated native home at `/session/cur/home/.exec-pool-codex`; its absolute guest path stays fixed when a task
moves slots. The installed `exec-pool-codex-state` helper checks identity, bounded transcripts and child transcripts,
and restores only the allowlisted native state. The Python validator has a measured 558-statement glue exception under #972,
retired when a supported native export/import API provides equivalent identity, bounded-state and recovery checks. Each fresh or restored native home receives a private config that
trusts only `/session/cur/work`; it is reconstructed rather than transported. Credentials stay with the existing
host egress proxy. The `turn codex` attach uses the existing SSH/dtach wrapper with Codex's process identity, while
plain `turn` keeps Claude's identity, so Herdr selects the correct agent integration.

A native checkpoint requires an offline state directory, rather than a harness-specific durable-shutdown receipt.
The runner atomically moves the native home outside the guest's `/session` bind before stopping the guest. This
prevents a subsequent guest start from reopening that home by pathname. It then verifies the guest inactive and
its entire cgroup empty, so existing handles have no surviving guest writer. Retention and stop are both attempted
even after an interrupted exit or uncertain prompt delivery; a failure quarantines the dock without runner reset
or restart. A retained or unreadable dock marker is checked before reset, including when the guest is stopped.

For a completed turn with a verified native identity, the helper exports the isolated home with `--writers-stopped`.
This declares the offline boundary; it does not assert that Codex acknowledged every durable write. SQLite backup,
WAL framing and checksums, identity, rollout lineage, bounded directory traversal and transfer, and archive hashes
validate the captured state. Incomplete or recycled WAL tails are conservatively retained for review. Codex 0.162.1 can
report normal shutdown despite a persistence error, so actual restore/resume behavior is the acceptance criterion:
in an nspawn guest through Herdr, a follow-up must retain the conversation, exact native ID and checkout after
parking and movement. Failed native state validation or restore goes visibly to review, never a fresh conversation.
SQLite connections also bound SQL values and execution work. The thread index must be an ordinary table; its
rows are validated incrementally with a file-count ceiling, so a small database cannot expand a recursive view
into unbounded host-side results. Exceeding these limits requires review.

The archive handoff keeps a private attempt-and-epoch body until the queue confirms the atomic park. Unknown or
rejected commits retain it for recovery. Once the private archive is written and fsynced, the raw hold is removed;
failed exports retain it outside the guest bind for review. Raw holds are not automatically replayed. The guest
is restarted for its existing reset only after both retention and stop succeeded. Interrupted harness exits retain
state for review; a turn the runner closed once its native transcript showed it complete and Herdr showed it idle
ended cleanly whatever the close exited with, as a Claude turn does, so its state is archived.

While a turn runs, the runner reads the native state every 10 s, and on every 2 s poll once Herdr shows the agent
settled. A read takes each rollout to its size when opened, skips one Codex moved away during the read and one whose
session record is not written yet. A read that still fails is retried; the fifth failure in a row stops the turn. Outstanding tools and child work prevent an ordinary idle park and defer Codex follow-up mail.
The inbox cursor advances only after Herdr observes prompt activity; uncertain delivery stops the turn with the
message retained for review.

The bounded native probe in [#971](https://github.com/sammasak/nixos-config/issues/971#issuecomment-7253108665)
used the candidate helper, real Luna account through existing egress, a private checkout in drained Acer slots,
explicit native-ID restore after slot movement, and a tool-free remembered-token follow-up through Herdr. The
checkpoint file survived, corrupt input was rejected, and cleanup restored every slot and released the drain.
This proves helper/native behavior, not a full queued runner turn or release activation. Live admission still
requires independent review and actual queued nspawn/Herdr acceptance, including a parked follow-up, isolation and
failure paths. No privileges, credentials or builder capabilities may change to pass
these gates. Missing or unsupported state remains an explicit failure, and unavailable usage or price remains unknown.

Settling a one-shot run (`runner::decide`): a cancel is `cancelled`; a clone or checkout that fails never started the
task's argv, so the attempt goes back to `queued`. A timeout, a guest that went away, or a missing result (or one for
another attempt or epoch) goes to `needs_review`. Otherwise `agent::outcome` decides from the exit code, the
captured stdout and the stderr tail, a provider limit first. A session turn (`runner::decide_turn`) parks instead on every end of the agent's call, a timeout
included. The command runs as a oneshot unit, so only exit 0 is clean, and systemd-run's 255 (killed by a signal)
counts as no exit code. A helper that finds its attempt's run directory already there refuses to run it again. An
event the queue refuses, or one whose commit is unknown, is never re-sent: the lease expires and `reconcile` decides.
The runner resets the slot at startup (its state then is unknown) and after every run. A reset that fails three times,
or a dock left marked (work not on its remote), writes `/var/lib/exec-pool-runner/<slot>.quarantined` and a row in the queue's
`quarantined_slots` (ExecPoolSlotQuarantined), and that slot is not claimed for again until an operator removes the
marker. Every state change is one JSON line with its ids, and the `run` line carries exit code, output tails,
`claim_to_exec_ms`, `exec_ms`, `prepare_ms` and `run_ms`. `slot_reset` carries `sanitize_ms`. There are no metric
labels but states, agents, reasons and hosts.

A deploy never needs an idle pool: `just deploy` drains a pool host first (`exec-pool-drain on`, the request every
runner reads at `/run/exec-pool-runner/drain`, held until cleared or 2 h pass), so its runners stop claiming and park
a running session turn as `host_draining` with a `continue` row, which wakes it at once on any other host; a one-shot run is not stopped, and a runner restarted under it adopts it. The recipe
waits up to 15 minutes for the host's session turns to park and 60 s for a one-shot run, which then finishes under the
new generation, naming every attempt it waits on (task, slot, how long it has run) every 30 s and when a bound expires; then it deploys, and clears the request whatever deploy-rs returned. A settle
or park the queue cannot take because it is restarting (its own host deployed) is retried while the lease lasts.

## Turning it on

One option set, `homelab.execPool` (`modules/homelab/exec-pool-options.nix`), read by three parts: the slots
(`modules/workers/execution-pool.nix`, on every host through `modules/workers`), the runner
(`modules/homelab/exec-pool-runner.nix`) and the queue (`modules/homelab/exec-pool.nix`, which turns on this host's
PostgreSQL, so it is imported only where the queue runs; it imports the other two).

| Option | Default | What |
|---|---|---|
| `enable` | false | the pool on this host |
| `roles` | `[ ]` | `queue` and/or `runner`; neither: slots alone |
| `slots` | 0 | slots `pool1..poolN` |
| `slot.memory`, `slot.cpu` | `"2G"`, 2 | each slot's reserve |
| `light.slots`, `light.memory`, `light.cpu`, `light.cpuQuota` | 0, `"1G"`, 1, `"200%"` | the last `light.slots` slots reserve less and get a CPUQuota ceiling |
| `light.reservedFor` | null | a capability of `capabilities` the light slots are reserved for: they claim only tasks requiring it (`reserved` in their slot JSON); other slots offering it still claim those too |
| `light.agents` | null | the agents the light slots offer in place of `agents`, each slot getting only its own agents' egress routes; null: `agents` |
| `repos` | the owner's repositories | what the GitHub sidecar signs for a slot: fetch, push (branch and snapshot ref), gh |
| `agents` | `[ ]` | `claude`, `codex`, `pi`; sessions run Claude, and Codex on a host with `codexSessions` |
| `capabilities` | from the host's facts | what each slot offers a task: `github` (with `repos`), `monitoring` (with `monitoring`), `always-on` (no power window, never sleeps), `paddock` (set by the host serving Paddock), `codex-sessions` (with `codexSessions`), and always `host-<hostName>` (the runner adds it; placement, not isolation: a runner reports its own) |
| `codexSessions` | false | the slots take Codex sessions: they offer `codex-sessions`, which each requires; needs `codex` in `agents` |
| `timeoutSecs` | 3600 | a one-shot run's or a session turn's time limit |
| `queueListener` | null | a runner's remote queue (a `sam.fleet` listener); null: this host's |
| `remoteRunners` | false | the queue admits `exec_pool_runner` over TCP |
| `drainSecs` | 600 | how long before a power window's poweroff (`sam.fleet.hosts.<host>.power`) the runner stops a run |

Refused at evaluation: `queue` in `roles` without `exec-pool.nix` imported, or that module without it; a runner with
no slots or no agents; a runner with the local queue and a `queueListener`, or without both; `remoteRunners` without
the queue; `light.reservedFor` without light slots or outside `capabilities`; `light.agents` without light slots or empty; `roles` without `enable`; a slot name another instance uses. A slot holds no credential and no root. The
agent CLIs are the workers' guest packages (`modules/workers/default.nix`), not pool options. A host with the queue and
three slots, and one with four slots claiming from it:

```nix
# the queue host
{
  imports = [ ../../modules/homelab/exec-pool.nix ];
  homelab.execPool = {
    enable = true;
    roles = [ "queue" "runner" ];
    slots = 3;
    agents = [ "claude" ];
    remoteRunners = true;
  };
}
# a runner host
{
  imports = [ ../../modules/homelab/exec-pool-runner.nix ];
  homelab.execPool = {
    enable = true;
    roles = [ "runner" ];
    slots = 4;
    agents = [ "claude" ];
    queueListener = "exec-pool-db";
  };
}
```

## Not `sam.agentRuntime`

The historical `sam.agentRuntime` (#133, #138) made one ephemeral nspawn instance per task with no scheduler; it is
absent on main, its module directory was deleted in #210 (`git show 5a40362 --stat`). The current `modules/workers`
declares long-lived, named instances (`services.devEnvironments.instances`, a `worker-herdr-<name>` unit per agent), each a Nix
deploy. The pool keeps those untouched and adds dynamic work on top of declared slots. `scripts/test-workers-eval.py`
pins it: `homelab.execPool` (#650, `docs/nspawn-workers.md`, Execution pool) unset or off moves no
worker unit, container or toplevel on msi, and a named instance beside the slots keeps its units and its Herdr unit (msi itself declares none since its
named workers were retired).

## Submitting

`exec-pool submit | status | list` (`pkgs/exec-pool/src/bin/exec-pool.rs`, installed beside `exec-pool-queue` on acer)
is how a user without root queues an agent task and watches it. It logs in as `exec_pool_submit`, a role with no
database of its own: `homelab.postgresql.clients` in `modules/homelab/exec-pool.nix` lets the listed system users
(`lukas`; a worker guest's user goes beside it) reach `exec_pool` as that role through a pg_ident peer map, still over
the socket alone, with no password. Migration 0002 gives it no table write: it queues only through `submit_task`, a
SECURITY DEFINER function that takes the one shape `submit` builds (agent claude, codex or pi, an https repo, a rev
that is not an option, a workdir inside the checkout, a prompt and maybe a model; no capability (from 0028 the ones
`--requires` names), one attempt,
credential class `slot`) and assigns the task's id from its key, and it reads attempts, events and `task_summaries`,
which leaves out the prompt. So a submitter chooses no policy, forges no event and queues nothing a claim cannot
decode. Migration 0008 puts an agent check in front of it: every claim records its slot's agents in `slots`, and
`submit_task` refuses an agent no slot seen in the last day offers, naming the ones on offer, instead of queuing a task
nothing would claim. Migration 0028 adds the capabilities alike: each claim records its slot's, and a task whose
`--requires` no slot seen in the last day offers with its agent is refused under SQLSTATE XP412 (`QueueError::Unoffered`),
naming the capability. Migration 0035 widens both windows from a day to 4 days, so a
task for a host off for a weekend outside its Mon-Fri power window (59.5 h) queues until its slot claims it on Monday
instead of being refused. The price: a task for a host retired less than 4 days ago queues unclaimed, and one for a host
off longer than 4 days is refused again. 0035 replaces only `submit_task`, keeps floor 9, and its down migration restores the day.
`submit` prints the task id; the idempotency key is `--key`, or else derived from the flags, so the same
submission again returns the same task. `exec-pool-migrate` is ordered after `postgresql-setup.service`, which
creates the role. From lenovo, the coordinator's host, `exec-pool` is a wrapper
(`sam.herdr.coordinatorWakeup.poolHost`, `modules/programs/cli/coordinator-wakeup.nix`) that runs acer's over ssh as
the same user, each argument single-quoted and the prompt on stdin (`--prompt-file -`), so the database stays
socket-only and lenovo holds no credential for it; skills `coordinator.poolCommand` names the wrapper.

A task (or session) on sammasak/paddock gets the `paddock` requirement from `submit` and `start` themselves (#1215),
so it claims only a slot of asus's that offers `paddock` (#1221: claude in the slot reserved for it, pi in the Pi slot).
It queues while asus is off, waking nothing, as long as asus was seen in the last 4 days; lenovo still wakes asus on
its Mon-Fri schedule. `--no-gpu` leaves the requirement out for a task that needs no GPU host, and is refused on any
other repository. Until a slot offering `paddock` has been seen in the last 4 days (#1221 not live, or asus off
longer), such a task is refused as unoffered and the refusal names `--no-gpu`; a codex task on it is refused alike,
since no Paddock slot offers codex. The requirement is part of the derived key, so a paddock task queued before it
and submitted again without `--key` is a second task: cancel the first.

`exec-pool check` (#1208) is the check lane: a gate or narrow check with no model. It queues an agent `none` task
whose argv is `timeout --kill-after=30 SECS` and the command (by default `devenv tasks run GATE`), at a 40-hex rev,
on the slots its `--requires` names (`host-msi-ms7758`: msi by day); migration 0039 lets `submit_task` take that one
agentless shape, with no quota, beside 0036's agent shapes (a pi task's check included). The runner runs it as any one-shot task (a fresh clone,
the exit code, 16 KiB of output in `results`, the log in `turn_logs`), and the accounting views leave agentless tasks
out. `check` waits for the result and writes it as devenv-platform's gate record
(`$XDG_STATE_HOME/devenv-platform/gate-records/<host/owner/repo>/<sha>/<gate>.json`: exit, host, seconds, outcome,
task and `log`, `exec-pool logs ID`), which `gate:verify` reads on the submitter's host, trusted as the queue it was
read from. A command of the caller's own records only under a gate named `check:...`, and the record names its argv,
so no record claims a gate task that did not run. `submit_task` refuses an agentless task whose `--requires` no slot
seen in the last 4 days offers (XP412), a typo; one submitted while msi is off waits queued until msi's runners claim
it in its power window; nothing wakes a host for it. A record's `exit` is 0 only when the task settled
`succeeded`: an exit 0 under the slot's own time limit (`needs_review`) is written as null. The metrics' claimable wait
counts a queued task only against idle slots offering its capabilities, so a check waiting for msi does not raise
ExecPoolQueuedWithIdleSlot on acer.

## Sessions

`exec-pool start` (submit's flags, claude only) queues a session through `start_session` (migration 0009): a task
whose every lease is one turn. A turn ends in `Store::park`, one transaction fenced on its epoch, to `waiting` with
the try given back, so turns spend no `max_attempts` (a prepare failure still does); the park records the checkpoint
and the turn's result, marks the inbox rows the turn was handed read, and queues the next turn at once if an unread
row is due. `exec-pool send ID --prompt TEXT` puts a message in the session's inbox through `send_message`: a waiting
session is queued for it, one in `needs_review` is queued with its try given back (the owner's decision; besides an
operator's resolve the only way out of review), a queued or live one reads it at its next turn. There is no pause or
resume verb. A claim hands the turn the session's uuid, the prompt on its first turn or else the unread rows as one
text, and the highest row id it holds; rows are marked read at the park, so a turn that never ran is handed them
again. A **resume** is any wake (a message, a timer, a `continue` row): the next claim puts the session into a free slot's
pane on any host that reaches its tree, `--resume <uuid>`, so the pane shows the same conversation, with the unread
inbox as its input. `exec-pool attach ID` wakes a session with no message of the owner's (it is told the owner opened
it) and prints the host, slot and Herdr agent once its turn runs. What survives a pause: the transcript, the session
home and the work tree with uncommitted changes. What does not: running processes in the slot (dev servers,
background shells, a build in flight); a session's first turn is told so, to commit and push before it stops or waits and not rely on a background
process across a wait.
`exec-pool send ID --at HH:MM|RFC3339 --prompt TEXT` puts a timer row instead (`send_timer`, migration 0014),
due at that time (HH:MM the next one, local time, and one that passed under 6 h ago refused, naming the next one in
RFC 3339: likelier a time in another zone than a wait of a day); it changes no state, and `Store::reconcile`, which every runner runs
each loop, queues a waiting session once a row is due (one in `needs_review` stays there). In a slot,
`pool-wait --until HH:MM|RFC3339 [--note TEXT]` (no queue credential) writes one line
`{"due_at": "<RFC 3339 with offset>", "note": "<1 to 4096 bytes>" | null}` to `/session/cur/home/.pool-wait`, the
last call in a turn winning; the helper takes it from the dock once the turn's steps are gone (a regular file only, removed whatever it
held, one that does not parse dropped and noted), and the park puts it in through `wake_at` (the runner writes no
message), its note the turn's input and a `turn_end` parked as `waiting_until`. A message before the timer wakes the
session at once, and the timer row stays unread until it is due. `wait` returns on `waiting` too, `status` and `list` show `session` and, while waiting, the park reason, and
`exec_pool_waiting{reason}` counts waiting sessions by it.

Each park also writes a `turns` row (migration 0010): the tokens and cost Claude's result JSON reported, and
`handed_back`, whether the branch holds everything the checkout had (`TaskResult::handed_back`): after a turn its agent
reached, the helper lists `pool/<task id>` and runs `git status --porcelain=v2` in the checkout, true only when the
branch's commit is HEAD and nothing is uncommitted or untracked (`runner::holds_tree`). The textfile's
`exec_pool_session*` series count sessions by state and waiting reason, turns by park reason, turn and wake latency,
closed sessions' turns and age, parked sessions by idle age, host changes between turns and the reported tokens and
cost, each by host; the Agent harnesses dashboard's Sessions row draws them. Each session not closed is also one
`exec_pool_session_open_age_seconds` series (seconds since its attempt last changed, labelled `task`, `host`, `slot`,
`state` and the shipper's `repo`, `issue`, `pr` and `ship` state; those four are empty when the shipper does not hold
it or the queue is before migration 0032, an unsafe repo reads `other`, an unknown host or a parked slot `none`), with
`exec_pool_session_open_turns` and `exec_pool_session_open_sends` by task; a task id outside the queue's own shape has
none. The Work dashboard's Now row draws them. There is nothing on a host to remove once a
session ends; its snapshot ref stays on the remote until a later park of it deletes it.
A park's own time (the agent's exit to the settle) is not
measured: no exit time reaches the queue. Wake latency starts when a row is due: when it was sent, or a timer's
`due_at`.

### Reading monitoring from a slot

On a host with `homelab.execPool.monitoring` (acer and msi), a slot queries black-pi's Prometheus, Alertmanager and Loki
read only, through its own egress proxy (`modules/workers/default.nix`); the slot holds no credential. The guest's
`PROMETHEUS_URL`, `ALERTMANAGER_URL` and `LOKI_ADDR` name the loopback ports. Prometheus passes GET or POST
`/api/v1/query`, `query_range`, `series`, `labels` and `label/NAME/values`, GET `/api/v1/rules` and `alerts`;
Alertmanager GET `/api/v2/alerts`; Loki GET or POST `/loki/api/v1/query`, `query_range` and `series`, GET `labels` and
`label/NAME/values`. A request gets 60 s and two run at once per slot and service, as black-pi is one Pi. Anything else (admin, writes, silences, reloads, a path with an escape or dot segment) is 403.

```sh
curl -sG "$PROMETHEUS_URL/api/v1/query" --data-urlencode 'query=ALERTS{alertstate="firing"}'
curl -s "$ALERTMANAGER_URL/api/v2/alerts?active=true"
curl -sG "$LOKI_ADDR/loki/api/v1/query_range" --data-urlencode 'query={job="host-journal", host="acer-swift"} |= "error"' --data-urlencode 'since=1h'
```

## How work is dispatched

The Coordinator hands out work only as pool sessions; there are no Herdr worker panes to hand to. On lenovo the
wake-up session's `coordinator-act` and `coordinator-read` reach the skills `pool:*` tasks, which call the `exec-pool`
wrapper above (`start`, `send`, `submit`, `wait`, `status`, `result`).

- An issue gets one session: `pool:start` under the key `coord:OWNER/REPO#N`, the issue text and rules as the first
  prompt. Its branch is `pool/<task id>`. The owner's own issue, approved after the dispatcher first ran, without a
  hold (`needs-live` included) and unedited since the approval, gets it from the wake-up tick itself, with no model
  call (docs/rollout-coordinator.md#approved-issues-dispatch-without-a-session-1237).
- Follow-up work on it (review findings, a merge conflict) is `pool:send` to that same session, never a new one: the
  turn resumes the same transcript, branch and snapshot.
- A session runs the narrow check on its own head; it does not merge main and does not re-run for a moved main. A
  head ships on that check plus a textually clean merge; the scheduled gate on main is the backstop for two pull
  requests that merge cleanly but break each other. `just pool-merge-check` is optional, never owed.
- A session's pull request body carries one `pool-evidence` block, the one `agent::PULL_REQUEST` shows: its head,
  each check it ran there with rc and seconds, parity (`n/a` only for a docs-only change or a repo without drv
  parity) and the issue it closes. `ship::evidence::check` reads it against the pull request's head, changed paths
  and lines and the flake's hosts; a body that lacks any of it gets `ship::evidence::send_back`'s list instead of a
  reviewer. A session's own subagent review is a self-check and posts no `Grade:` line.
- `waiting` means the turn ended and the slot is free for other work; it needs nothing until there is a message to
  send. No session has to stay up for it.
- `needs_review` is the one state that wants a look: read `pool:result`, then `pool:send` the next step (that resumes
  it) or ask the owner on the issue.
- A review of an unreviewed PR head is a one-shot `pool:submit` at that head. A pool task cannot merge; a head graded
  9 or more is reported as ready to merge, and the interactive coordinator session merges it.

## Shipping

The shipper (`exec-pool-shipper`, #1137) takes an enrolled session from its parked turn to a merged pull request
without a coordinator turn. It runs on the queue host as `exec-pool-shipper.service`
(`modules/homelab/exec-pool-shipper.nix`, `homelab.execPool.shipper`, off by default). It wakes on the queue's
`exec_pool_ship` NOTIFY (a park or settle) and every 60 s. On each wake it reads `ship_pending()`, builds a snapshot
of each session from the queue, the ledger and GitHub, asks `ship::decide` for one action and executes it. Every
executed action is one `ship_events` row with its `wait_ms`.

### States

A session's `ship_tasks.state` moves `running` → `sent_back` (evidence, conflict or findings sent) or
`review_queued` → `merge_ready` or `merging` → `merged` → `done`, with `parked` (the last review round failed) and
`exception` (anything the rule table cannot settle) as the two states that wait for a person. The shipper skips a
task in `parked`, `exception` or `done`. The rule table is `ship::decide` (first match wins, one test row per rule);
the daemon adds three rules of its own: a review is posted before the action that follows it, nothing is sent again
while the writer has an unread message, and a mergeable-unknown ask goes out at most once a minute.

### Stages and modes

Seven stages, each `off`, `dry-run` or `on` (`homelab.execPool.shipper.stages`, default `dry-run`): `evidence`
(read the pool-evidence block), `sendBack` (evidence, conflict and findings messages), `review` (queue the
reviewer), `post` (the review comment and the park label), `merge` (merge, and the owed deploys after any merge),
`close` (the issue, the done label, the writer's cancel) and `refill` (start sessions for ready issues, below). A `ship_switches` row
lowers a stage to `off` or `dry-run` at runtime and never raises it. Its `stage` is the ledger stage, not the option
name: `evidence_ok`, `sent_back`, `review_queued`, `posted`, `merged`, `issue_closed`, `refill`. `exec_pool_submit`
may insert one; removing one (`DELETE ... WHERE stage = ...` also needs SELECT, which 0032 does not grant) is for
the `postgres` superuser until that grant lands.
`dry-run` records the event it would write, with `dry_run = true`, once, and changes nothing else. A dry-run review
stage reads the newest `Grade:` comment on the PR head as a stand-in verdict; an action that consumes such a verdict
runs dry whatever its own stage says.

### Refill

After each sweep `refill` keeps the slots busy with ready work, with no agent in the loop. It wants, for each host
whose slots were seen in the last five minutes, its `refill.sessionsPerHost` sessions, and starts as many as that
total exceeds the enrolled writer sessions queued or running. Candidates are the open issues of
`homelab.execPool.repos` labelled `refill.label` (`agent:pool-ready`) whose body says `Part of #E` for an epic in
`refill.epics` (the first such line counts), not pull requests and not already enrolled; they go by epic order, then
issue number. A session's key is `issue-<owner>-<repo>-<N>`, so a second start of one issue is a duplicate, never a
second session; its priority is `refill.basePriority` plus one per epic after its own, at most 19; its prompt is the
issue's title and body and the `closes: #N` line its evidence block needs. On a start the shipper enrols it with its
issue, records a `refill` event and moves the label from ready to `agent:pool-running` (an unknown label write is read
back and logged). An issue whose body is over 64 KiB is refused, logged once per start of the shipper. A label
removed between the listing and the start does not stop that start. In dry-run, refill logs what it would start:
a `ship_events` row needs an enrolled task, which a dry run does not make. No epic configured starts nothing.

### Credentials

The shipper logs in to the queue as `exec_pool_shipper` by peer, as the system user `exec-pool-shipper`; the role is
NOLOGIN while the shipper is off. Migration 0032 grants it reading the queue and writing the ship tables; its
membership in `exec_pool_submit` (send, cancel, submit) comes from the queue module's `postgresql-setup` step. GitHub
is reached with the token in `sam.workers.ghHostsFile`, passed as the unit credential `gh-hosts.yml` and to `gh` in
`GH_TOKEN` only, on `homelab.execPool.repos` only. A `hosts.yml` with no `github.com` token makes the `post`, `merge`
and `close` stages run dry, with one exception recorded per start; a missing file fails the unit before the daemon
starts. A refreshed token is read at the next restart. A config the daemon refuses exits 78, which the unit does not
restart. Issue #1172 adds the two grants the coordinator's clears below still lack.

### Merge is the owner's

A live `merge` stage is a new privileged remote action: the host merges with its own token. It stays `dry-run` until
the owner turns it on for a host. While it is not on, a passing head becomes `merge_ready` with an exception record
`merge_ready PR <n> head <sha>`, and the coordinator merges it as before. The open gate:

```
Proposed: hosts/acer-swift/configuration.nix `homelab.execPool.shipper = { enable = true; stages.merge = "on"; };`
needs the owner's decision (new privileged remote action: host-side merge with acer's gh token).
```

### Reading it

As `exec_pool_submit` on the queue host (`psql -d exec_pool`): `ship_events` for what happened (an `exception` row's
`detail` says why; `merge_ready PR <n> head <sha>` is a head waiting for its merge), and `ship_owed WHERE cleared_at
IS NULL` for the deploys a merge left owed, one row per moved host. The coordinator deploys those. Clearing one
(`Store::ship_clear_owed`) is an UPDATE, which 0032 grants the shipper and not `exec_pool_submit`: until a grant
lands, a cleared row is set by the `postgres` superuser.

### Restarts

ADR 0037 keeps runner units from restarting mid-run because a run's effects outlive its process. The shipper has
no such run: each action is either one database transaction (a send, a review submission, an owed record, a state
change) or a GitHub call that is reconciled by reading GitHub before it is made again (the review marker, the
pull request's `merged`, the issue's state). A restart between a GitHub write and its ledger row repeats nothing,
so the unit restarts on failure after 10 s.

## Quota admission

`homelab.execPool.quota` installs one typed policy on the queue host through
`exec-pool-quota-policy.service`, after schema migration. It is disabled by default. An enabled policy requires
an explicit shared-account assignment, a qualified agent/model route, a fresh confirmed budget, and room under
the account, class, task, turn and round limits. Unknown risk uses the high-risk limits; a route qualified only
through low risk cannot run it. The default reserve is 1500 basis points (15%). There is no automatic fallback.

`exec-pool submit` and `start` accept `--quota-file FILE` alongside an explicit `--model`. The private JSON file
contains `account`, `class`, `estimatedTokens`, optional `risk` (`low` or `high`), and optional one-based `round`
(default 1). The account is an administrator-defined shared quota domain, not an identity inferred from a model
alias. Omitting the file preserves the existing submission key; including it makes the assignment part of the
default key. An explicit `--key` still refers to its original submission and assignment.
The submitter database function validates the optional quota object, retains it in the immutable task specification,
and rejects reusing an idempotency key with a different assignment. Ordinary submissions retain their existing shape.

Admission and reservation happen in the same PostgreSQL transaction as the lease, under the account lock.
An enabled policy parks missing or unknown assignments before a lease. Its durable decision is deduplicated by
attempt, next epoch and policy revision. A database lease trigger also rejects older connected runners that
do not create a reservation. Budget resets require an audited fresh policy import; passage of time does not
refill the account. Work rejected by admission remains queued, with its decision in the quota ledger.

The allowance source and units are explicit: `supportedAllowance`/`providerTokens` for a supported absolute
allowance, `operatorBudget`/`tokenProxy` for an operator's estimated budget, or `observationOnly`/`unknown` with
null allowance for percentage/reset observations. Percentages never become token allowances. An observation-only
account stays parked. The token proxy is the unweighted sum of the four reported token dimensions; it is not
subscription usage and can count overlapping cache dimensions. Settlement never refunds an estimate: it retains
the reservation, or raises the charge to the reported proxy when that conversion is applicable. Missing usage
remains an estimated charge. Unsupported conversion and ambiguous failures require account reconciliation.

`exec-pool quota-status` reads the current policy and admission accounting without prompts. Installing a policy
uses the owner-only `exec-pool-queue quota-policy --file FILE --reason TEXT`; the database records the authenticated
identity, old and new policy, and reason. A stale or unrelated import does not resume a paused account. A fresh
confirmed allowance or explicit budget authorization may resume it without erasing charges in the current window.
`exec-pool-queue metrics` renders the same state without prompts or task ids: `exec_pool_quota_enabled`,
`exec_pool_quota_policy_revision`, per account `exec_pool_quota_account_paused_seconds` and
`exec_pool_quota_reserved_tokens`, `exec_pool_quota_parks_total` (every revision) and `exec_pool_quota_parks` by
reason (the installed revision). An account or reason outside a short identifier pattern is labelled `other`.
ExecPoolQuotaParking (docs/alert-runbooks.md) fires while an enforced policy parks claims or holds an account paused.

Disabling admission is an audited operator action; it preserves reservations, charges and audit history. Schema
34 is additive over 33 and retains runner floor 9. Keep admission disabled and omit quota assignments until
every eligible claimer is upgraded or drained; existing clients can still serve ordinary tasks while disabled.
A binary rollback leaves the database guard in place and may keep work parked: older
clients cannot read task specifications carrying the new optional quota assignment or create guarded leases.
Preserve the previous generation and work records; roll forward to a compatible binary for recovery. The down
migration is fixture cleanup, not the production rollback procedure.

## Phase gates (detail in #646)

- **v0.1 local reuse:** one opt-in host, N declared slots (#650), a durable queue (#651), a runner (#652) and
  task-scoped isolation (#653): two safe tasks reuse one slot without a redeploy, a second concurrent claim is
  denied, named workers unaffected.
- **v0.2 fleet dispatch:** two hosts, capability-aware placement, fencing, drain and host loss (#654), native CLI
  adapter (#655); no automatic replay of an ambiguous mutation.
- **v0.3 portability:** checkpoint at a turn boundary, wake and resume on a compatible host or `needs_review` (#656),
  pinned upgrades and rollback (#657).

Each gate needs dated VM or live evidence (#658); a merge is not an activation.
