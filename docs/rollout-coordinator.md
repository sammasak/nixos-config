# Coordinator on lenovo: wake-up, delegation and git auth

## What the coordinator adapter installs

| Host | Claude Code | Codex |
|---|---|---|
| lenovo (coordinator: declares `sam.herdr.machines`) | `~/.claude/agents/coordinator.md` from the skills input | `[agents.coordinator] config_file` in `~/.codex/config.toml`, pointing at the skills input's `agents/coordinator/codex.toml` (a regular store file: Codex re-reads it with `O_NOFOLLOW` at spawn, so it is never symlinked into `~/.codex/agents`); its instructions point at `agents/coordinator/ROLE.md`; the skills named in ROLE.md are added to `~/.agents/skills` and `~/.codex/skills` |
| every other host | every adapter except `coordinator.md` | no coordinator agent, no coordinator skills |

Both adapters read `ROLE.md` from the writable `~/claude-code-skills` checkout, so the role is whatever that
checkout holds. The Claude adapter disallows Edit and Write; Codex's custom-agent schema cannot restrict tools per
agent, so the Codex coordinator is bounded by its instructions and Codex's own sandbox. The wiring is pinned by
`scripts/test-coordinator-wiring.py`.

## Wake-up timer (lenovo only)

`sam.herdr.coordinatorWakeup.enable` (options in `modules/programs/cli/herdr/options.nix`, unit in
`modules/programs/cli/coordinator-wakeup.nix`) installs the user units `coordinator-wakeup.timer` and `.service`, the
`platform-delivery-record` timer (06:30), plus the report timers `coordinator-report-daily` (03:00,
`coord:report:daily` for yesterday) and `coordinator-report-fortnight` (Mondays 07:00; on even ISO weeks it renders
`coord:report:weekly` for each week since the previous even week, that one included; on odd weeks it does nothing). A
host without `sam.herdr.machines`, or a worker, fails evaluation with it on. Every `interval` (default 20min, 15min to
30min accepted) of service inactivity the service runs `devenv tasks run coord:changed --input-json '{"consume":true}'` in
`~/claude-code-skills`; the task diffs Herdr agent state, GitHub counts and the audit log's open handoffs against a
snapshot under `~/.local/state/coordinator/changed/` and prints nothing when nothing is actionable. The service keeps
only the lines that need the Coordinator (`modules/programs/cli/coordinator-wake-filter.jq`): a `Grade:` of 9 or more
on the PR head (merge-ready), a pool session in `failed` or `needs_review`, an agent `blocked` on the owner or `gone`
with its handoff, and the alerts (audit log unreadable, an agent unavailable, a host unreachable or gone with open
handoffs). Parked turns, lower or stale grades, repo counts, `new`, `replaced`, `settled`, `retry`, `snapshot` and the
idle line are left to the sessions and the interactive Coordinator; the skills print budget (6/h, 300 s) never binds at
this interval and is left at its defaults. Only for a kept line, outside the quiet hours (`quietFrom` 21:00 to `quietUntil` 08:30,
local time) and within the session budget (`wakeMaxPerHour`, default 2, and `wakeMinGapSeconds`, default 1800,
counted from session starts in `changed/sessions.log`), does the service start one headless `claude -p --agent coordinator --max-budget-usd <maxBudgetUsd>` session (default
1.00), write its report to `changed/wake-<ts>.md` and raise a Herdr toast. The session dispatches only as execution
pool sessions (`pool:start`, `pool:send`, `pool:submit`), never to a Herdr pane; the pool acts' label gate stays the
authority for every dispatch (docs/records/execution-pool-contract.md#how-work-is-dispatched).

### Approved issues dispatch without a session (#1237)

Every tick, before `coord:changed` and whatever the quiet hours or the session budget, the service starts the pool
session of each newly approved issue that has none, with no model call, in at most 10 min. One `gh` search finds the
owner's own open issues (`author:` the owner) labelled `approved`, not `blocked`, `needs-decision` or `needs-live`, and
updated since `changed/dispatch.since`, the time the dispatcher first ran, latest updated first (50 read; a larger total
is logged); PRs are skipped. An issue is started only when all hold:

- the audit log holds no `pool:start` attempt for its key `coord:OWNER/REPO#N` whose outcome is `done`,
  `outcome_unknown` or `interrupted` (no outcome line), the rule `coord:brief` counts sessions by: such a key is never
  submitted again (`pool:status` and the Coordinator take it from there);
- it was refused fewer than three times with a final refusal (`authorization_missing`, `not_delegated`, `owner_hold`,
  `invalid_input`, `pool_refused`), which the dispatcher counts in `changed/dispatch.failures` (a refusal of the label
  gate writes no audit line). A transient one (`busy` or a devenv failure before the attempt, `pool_unavailable` or
  `capability_unoffered` after it, nothing queued) is retried next tick and not counted. The third final refusal
  appends a `dispatch ... approved with no session` line to
  `changed/pending.txt`, which starts a Coordinator session like any kept line; delete the key's lines from the
  failures file to let the dispatcher try it again;
- one GraphQL read of the issue shows its last `approved` label event no older than `dispatch.since` (issues approved
  before it stay with the Coordinator as before; delete the file to move the cutoff to the next tick), the issue open,
  written by the owner, `approved` and without a hold (search results lag), and its text not edited after that approval
  (re-approving it lifts that; the first tick that finds such an edit appends one pending line for it, as above);
- fewer than five starts were made this tick (the rest wait for the next).

It then runs `coordinator-act pool:start` with `authorized_by` the issue and `approved`, the repository's
default-branch head as `rev`, workdir `.` and a fixed first prompt: the title and text inside a data block (the text
cut to keep the prompt within 8000 bytes, with the issue's link) and the rules of ROLE.md's step 7, the reviewer line
naming the session id the key gives. The skills label gate stays the authority. It sets no `model` or `requires`: an
issue that needs a particular host or a heavy build is placed on any slot, whose session comments the blocker and
stops. A failed search, issue or head read, an input it cannot build, or an audit log that is not JSON lines starts
nothing, and the tick goes on. The 10 min bound is checked between issues, so one slow issue can run past it and
leave the Coordinator session that follows in the same run less of the unit's 30 min. Each start is one journal line with its outcome or refusal (`dispatch:
coord:OWNER/REPO#N at <rev>: pool:start exited <rc>: ...`). `needs-live` issues and follow-ups to parked sessions
(`pool:send`) still need a Coordinator turn.

The session runs `--permission-mode dontAsk`: anything outside its allow list is refused, not asked. The allow list is
pinned word for word by `scripts/test-coordinator-wiring.py`:

| Allowed | Form | What it reaches |
|---|---|---|
| `coordinator-read` | `coordinator-read <task> ['<input-json>']` | `coord:brief` (prints `brief/latest.md`), `coord:changed` (never consuming), `gh:work`, `gh:repos`, `git:recent`, `harness:session-summary`, `work:status` (per-session pool state), `pool:status`, `pool:result`, `pool:wait` |
| `coordinator-act` | `coordinator-act <task> '<input-json>'` | `pool:start`, `pool:send`, `pool:submit`, `gh:label`, `gh:comment`, and `deploy:host` (not a devenv task: [Approved deploys](#approved-deploys-deployhost)); one non-empty object, no other argument; `gh:comment` and `gh:label` only with `repo` under the owner's account (`sam.userConfig.git.userName/<repo>`); `coord:spawn`, `coord:handoff` and `herdr:message` are not reachable |
| `cd` | into `~/claude-code-skills` | |
| `Read` | the checkout and `~/.local/state/coordinator/` | |

The unattended session acts under ROLE.md's Autonomy rule: no confirmation per dispatch (owner decision,
sammasak/skills#28). A pool task cannot merge (the slots' GitHub proxy has no merge route), so a head graded 9 or
more is reported as ready to merge, and the interactive coordinator session merges it.

## Approved deploys (`deploy:host`)

`coordinator-act deploy:host '{"issue":N,"host":HOST,"sha":SHA}'` runs `deploy-approved start`, which exists only in
`coordinator-act`'s closure, so only on the coordinator host (lenovo), where `just deploy` works. `coordinator-act` is on
the wake-up script's PATH and, for the interactive Coordinator, in the user profile; the wake-up script exports
`COORDINATOR_WAKE=1`, which the session cannot unset (no shell beyond its allow list). `sha` may be omitted: `run` then
takes the sha it would require (below) and names it in its comment. No pool slot gets it, the
deploy key or a route: a slot's capabilities are an enum without `deploy`, so `pool:start` with `requires: ["deploy"]` is
refused as `capability_unoffered`. It writes no coordinator audit line: its record is the issue comment. `HOST` is a flake attribute, `SHA` 40 lower-case hex, `N` an issue of the owner's
`nixos-config`; any other key or shape is refused (exit 3).

**The owner's approval is a 👍 reaction on the issue, not a label.** The owner and every agent write to GitHub as one
account, so a label proves nothing about who set it. A pool slot's GitHub site refuses `approved` and `needs-live` on
every route that adds a label (issue creation, edit, label addition, the repository's labels; exec-pool-push-filter,
#1224), but the owner's own sessions still write labels. A slot's site passes no `/reactions` route, and with `ownRefs` its GraphQL goes to the push filter, which passes
only one `markPullRequestReadyForReview` mutation (`modules/workers/default.nix`, `pkgs/exec-pool-push-filter/push_filter.py`;
`scripts/test-workers-eval.py` pins the reactions refusal and the filtered `/graphql` route), so a slot cannot approve. Agents that hold
the owner's full token (the owner's own sessions) still can: the gate keeps pool slots out, not every agent. The issue
names its hosts on a line `deploy-hosts: black-pi acer-swift` (space or comma separated); the text elsewhere does not count.

Refused (exit 3) unless all hold, read through GitHub's GraphQL:

- the issue is open, written by the owner, labelled `approved` and `needs-live` (routing for the coordinator), not
  `blocked` or `needs-decision`, and `HOST` is on its `deploy-hosts:` line;
- the owner's 👍 on it is newer than the body's last edit and than any add or removal of `approved`, `needs-live`,
  `blocked` or `needs-decision` (such a change after it, by anyone, voids it until the owner reacts again), and at most
  24 h old;
- `HOST` was not deployed under this issue before (`~/.local/state/deploy-approved/done/<N>-<HOST>`): one approval,
  one deploy per host; a failed deploy leaves no record and may be retried.

`start` makes the same sha check when it can: with the deploy checkout present and its lock free within 60 s it
fetches and refuses (exit 3, no comment) a `SHA` that is not the approval-time sha, naming the right one; without
either, `run` is the only check.

Then it starts the transient user unit `deploy-approved-<HOST>` (a second one for the host is refused; 7G, no swap) and
returns `{"outcome":"started",...}`. The unit runs `deploy-approved run N HOST SHA`, which waits up to 30 min for the
deploy checkout `~/.local/state/deploy-approved/nixos-config` (its own clone, never `~/nixos-config`), checks the
approval again, and refuses when the checkout is dirty, `SHA` is not `origin/main` as it stood at the 👍 (the last
first-parent commit before it by committer date, which holds under `gh pr merge` but not for a fast-forwarded commit
with an old date; so neither later merges nor an older commit; the refusal names the right sha), `HOST` is
not in the hosts table, now is outside the host's `sam.fleet` power window (matched by flake attribute or deploy hostname, name or address) or within 2 h of its power-off (msi, asus),
the target does not answer ssh (asleep: never woken), or an `exec-pool-exec@*` unit (a pool session turn) runs there.
Otherwise it checks out `SHA` detached and runs `just deploy HOST` with `DEPLOY_UNGATED` unset, bounded to 8 h, or on a
windowed host to 15 min before its power-off; it writes the done record on success.

### Chat orders (`mayDeploy`)

`sam.herdr.coordinatorWakeup.mayDeploy` (default `false`, in lenovo's config only) is the owner's switch for a deploy
ordered in the interactive chat. It needs `deployDecision`, the URL of the owner's decision comment (evaluation fails
without it); both are baked into `deploy-approved`'s closure, so no session can set them. With it on, an issue without
`approved` whose body has a line starting `Owner order (chat, <RFC 3339 time>):` is a chat-order issue and needs,
instead of the label and the 👍:

- the switch on (otherwise refused as `not_switched`, naming the switch) and no `COORDINATOR_WAKE` (the wake-up script
  exports it before its session, which takes no orders; the marker is passed to `run` too);
- a `gh:issue` act with outcome `done` for this repository and number in `~/.local/state/coordinator/audit.jsonl` (the
  coordinator opened it; a missing or unreadable log refuses), a body never edited since, opened at most 24 h ago;
- `needs-live`, no `blocked` or `needs-decision`, the owner's account as author and `HOST` on its `deploy-hosts:` line.

The `gh:issue` audit line must carry `needs-live` in its `labels`, and the order line's time must lie at most 1 h
before the issue's creation (5 min after at most). `SHA` must then be the `origin/main` head `run` fetched. Assumption, not tested here (Claude Code's matcher): under `dontAsk`, `Bash(coordinator-act:*)` does not admit `COORDINATOR_WAKE= coordinator-act …`, the only way a session could clear the marker; the wake session's allow list has no other shell. Every other check, the one deploy per host per issue and the
rollback are as above, and the result comment cites `deployDecision`. Residual risk: the issue the coordinator opens is the
authorization, so a line injected into the interactive session as the owner's would deploy merged main to a named host,
inside those checks. The audit line shows where the issue came from; it is not authentication: any process of the
user on lenovo can append to the log and holds the same `gh` token (as it could add `approved` and a 👍). Withdraw it with `mayDeploy = false` plus a switch of lenovo; until then
`systemctl --user stop 'deploy-approved-*'` stops a running one.

Every `run` ends in one comment on the issue: the result with the deploy and post-deploy check lines (the log tail too
on a failure) and the log's path, a refusal with its reason, or, for any other exit (a failed fetch or evaluation, a
stop or `TERM`), the stage it ended in and that whether it activated is unknown if that stage was the deploy. A stop gets 300 s (`TimeoutStopSec`) to post it. Only a
`SIGKILL`, an OOM kill or lenovo going down leaves no comment: `journalctl --user -u deploy-approved-<HOST>`. Rollback:
deploy-rs's magic rollback as for any `just deploy`. To withdraw an approval, remove the 👍: a label change also voids
it, but anything writing as the owner can change labels back, and only the reaction is out of a slot's reach.

## Owner skills config

The owner's skills config for the host is `sam.herdr.coordinatorWakeup` (`mayApprove`, `approvalDecision`, `panes`,
`interactiveQuietSeconds`, `poolHost`, required; `mayDeploy` and `deployDecision` are `deploy-approved`'s alone, see
[Chat orders](#chat-orders-maydeploy)). `mayApprove` requires `approvalDecision`, the URL of a comment on one of the owner's own
issues quoting the decision. The timer and the devenv wrappers append the config to every devenv call as fixed
`--option` flags (`coordinator.mayApprove`, `.approvalDecision`, `.panes`, `.interactiveQuietSeconds`, `.poolCommand`); the caller
passes none, so a session can neither widen the delegation nor drop the pane rule. Home Manager also renders
`mayApprove`, `approvalDecision`, `panes` and `poolCommand` as `~/claude-code-skills/devenv.local.nix` (a store symlink, untracked:
do not `git add` it), which devenv reads next to `devenv.nix`, so an interactive Coordinator running devenv in the
checkout sees the same delegation and pane list. Consequences:

- Any session that runs `gh:label` in that checkout holds the same delegation, still bounded by the skills gate (the
  owner's open issues a worker can finish, never a PR, never one carrying `needs-live`, `blocked` or `needs-decision`,
  the decision cited). Withdraw it with `mayApprove = false` plus a switch:
  the send gate then refuses every label added under it.
- A command-line `--option` wins over the file, which is why the timer's flags agree with it. The skills test suites
  read the file too, so they pin their own delegation defaults with a leading `--option` (sammasak/skills#59).
- A checkout older than the pinned skills input fails every call with "option ... does not exist"; the timer reports
  "older than the pinned skills input", exits 1 and toasts once. Pull the checkout.

`panes` names the interactive Coordinator's own pane, which `coord:changed` never counts as a worker and
`coord:handoff`/`herdr:message` refuse as a target. `interactiveQuietSeconds` suppresses wake sessions while such a
pane worked within that many seconds. `nixos:delegation-test` (`scripts/test-coordinator-delegation.py`) runs the
generated file against the pinned skills input with a fake `gh`: `gh:label approved` on an owner issue is accepted
with the decision on both audit lines, and refused as `not_delegated` when the file says `mayApprove = false`.

Parked lines and blocked agents (#1195). Two failed wake-up sessions move their lines to `pending.failed`. Those lines
are kept for the record and only suppress a repeat of the same line; new actionable lines still wake a session. A parked
`blocked host/agent` line is dropped on the next run once `snapshot.json` shows that agent gone or not blocked. While a
line remains, the run toasts "parked lines" at most once a day (`parked.toasted`). When `coord:changed` defers the wake
for `interactive_coordinator` (`interactiveQuietSeconds`), its `blocked` lines under `wake.pending` are toasted and
prompted with `herdr agent prompt` (each call under `timeout 20`) to the first `panes` entry (`--machine` when its host is
not this one; an entry that is not `host/agent_id` fails evaluation). A line is recorded in `blocked.delivered` with its
time only when the toast or the prompt succeeded, a failed route is logged, a line no route delivered is retried on the
next tick, and a line still blocked is re-sent every 15 minutes. `coordinator-blocked-check.timer` (every 150 s) runs
`coordinator-wakeup blocked-only`: `herdr --machine <label> agent list` on each `sam.herdr.machines` label (not this
host's own agents; no gh, no model, no session) and the same routes for each blocked agent, deduplicated in
`blocked.polled`, and not re-sent while the wake-up's `blocked.delivered` holds the same agent under 15 minutes (nor the
reverse); a machine that does not answer is logged and skipped, and when none answers one "blocked check blind" message
goes through the same routes (`blocked.blind`, every 15 minutes). The service never answers the agent's question.
Parked lines that are not `blocked` are kept and re-announced daily.

## Denied, audit, auth, lock, pending

Denied, and refused rather than asked: `devenv` itself (a free `--option` would swap `poolCommand` or `ghCommand`),
every `herdr` command, `gh`, `git`, `ssh`, `sudo`, `Edit`, `Write`,
`NotebookEdit`, and every shell write primitive and interpreter, since none is on the allow list. Each act lands in
`~/.local/state/coordinator/audit.jsonl` through its task (an attempt line before, an outcome line after).

The session authenticates with the OAuth token file the Fish session also exports (`/run/secrets/claude_oauth_token`),
else `~/.claude/.credentials.json`; with neither it does not start and toasts. The lock fd never reaches a child, and
a lock (`session.lock`) still held after 20 s fails the run (exit 75) with a toast. Lines are appended to
`changed/pending.txt` first and cleared only when the session exits 0; after two failed sessions in a row they are
parked in `changed/pending.failed` (toast raised) and no further session starts until the owner clears that file. A
checkout without the task is logged and skipped, not failed.

A tick that starts no session logs why, once: `no session: fleet idle with N work item(s) left; the idle line already
printed at <time> for this fleet+work fingerprint, so no new session until the fleet or the work changes`, `no session:
wake budget deferred (<reason>) until <time>`, `no session: fleet idle; the idle check was skipped: ...` (gh failed),
`no session: fleet idle (...), no work left`, `no session: fleet not idle (...); no actionable change`, `no session: N
change(s), none that wakes a session (...)` or `no session: N actionable change(s) held: quiet hours 21:00-08:30` (or the
session budget, with the time a slot frees; the session starts on the first tick after it). Held lines stay in `changed/pending.txt` for the first allowed tick. The reason is
remembered in `changed/quiet.last` and repeated only when it changes or after a session.

```sh
systemctl --user list-timers coordinator-wakeup.timer
journalctl --user -u coordinator-wakeup.service -n 20 --no-pager
cat ~/.local/state/coordinator/changed/latest.json | jq .changes
```

### Switching it off

Without a rebuild: `systemctl --user disable --now coordinator-wakeup.timer` (the next switch re-enables it). For
good: set `sam.herdr.coordinatorWakeup.enable = false` on lenovo. Nothing else in this module touches a worker.

### Rollback

Each switch is one NixOS generation; Home Manager's files roll back with it. `--no-reexec` is required: without it
nixos-rebuild re-executes itself from `<nixpkgs/nixos>`, which these flake-only hosts lack, and changes nothing
(README.md).

```sh
# lenovo
sudo nixos-rebuild switch --rollback --no-reexec     # or pick the previous entry at boot (systemd-boot)

# acer-swift: deploy-rs rolls back by itself when the confirm step fails; otherwise
ssh -t acer-swift sudo nixos-rebuild switch --rollback --no-reexec          # from a real terminal (lukas's sudo password)
ssh deploy@acer-swift sudo nixos-rebuild switch --rollback --no-reexec      # or as deploy, from lenovo only (passwordless sudo)
```

Rolling back also returns the skills input on that host. The writable `~/claude-code-skills` checkout is not part of
the generation (only the coordinator's tasks read it): check out the matching revision there too if the rollback is
about the role itself. The Herdr saved-machine list (`~/.local/state/herdr/client/endpoints.json`) is not part of the
generation either.

## Git authentication from lenovo

Git over SSH on lenovo authenticates with the key file `~/.ssh/id_ed25519` (no passphrase), which OpenSSH tries
by name without any agent. The agent behind `SSH_AUTH_SOCK` is gpg-agent (`programs.gnupg.agent.enableSSHSupport` in
`modules/core/system.nix`); it holds no identities (`~/.gnupg/sshcontrol` is empty), so `ssh-add -l` answering "The
agent has no identities" is the normal state, and a rebuild restarting the agent changes nothing for git. Not worth
changing: `AddKeysToAgent yes` would import the key, but gpg-agent then asks through pinentry, which hangs a headless
session.

When GitHub's SSH endpoint misbehaves but HTTPS works, push with gh's token without touching the remote or the key;
the capital S in `Sammasak` dodges the `url."git@github.com:sammasak/"` rewrite in
`modules/programs/cli/git/default.nix`, and the pre-push hooks run as usual:

```sh
git -c credential.helper='!gh auth git-credential' push https://github.com/Sammasak/<repo>.git HEAD:refs/heads/<branch>
```

The rollout plan and its acceptance record: `git log -- docs/rollout-coordinator.md`.
