# Boundary: what nixos-config holds

The owner's direction, 30 Nov 2026: nixos-config holds configuration. It does not develop apps or tools. This page is
the rule for telling the two apart, and the list of what is on the wrong side today. The full inventory (every unit
under `pkgs/` and `scripts/`, every program file under `modules/`, and the program text embedded in `.nix` files) is
the 30 Nov comment on issue #295. The figures here are taken from it.

Read at main `5955a92f`, 30 Nov 2026 14:10 CET. "30 days" means `git log --since=30.days`, which starts on 31 Oct 2026.

## The four classes

| Class | What it is | Where it lives |
|:-:|---|---|
| 1 | Configuration: hosts, roles, modules, option values, overlays, patches and recipes for upstream packages, data the fleet reads (`metrics/records.json`, `pkgs/llm-bench/thresholds.json`) | Stays where it is |
| 2 | A check or test of this repo's own configuration: the gate's scripts, lints, probes, flake checks, VM tests and their fixtures | Stays, under one tests/checks tree |
| 3 | Host glue under about 150 lines with no consumer outside this repo, such as a textfile writer, a backup wrapper or a unit's script | Stays, as a package next to the module that runs it |
| 4 | A tool or app: it has its own tests, its own release cadence or a possible second consumer | Moves to its own repository and comes back as a flake input |

## Deciding a unit's class

Apply these in order. The first one that matches decides the class.

1. Does it check this repository, whether in the gate, a hook, a lint, a flake check or a VM test? Then it is class 2,
   at any size. A test of a class 4 tool is not class 2: it moves with the tool.
2. Is it under about 150 lines, deployed by a module here, with no consumer outside this repo? Then it is class 3, even
   when it has a test.
3. Does it have its own tests, does it change on its own schedule, or could a second consumer use it (another repo,
   another fleet, another harness)? Then it is class 4.
4. Otherwise it is class 1.

A unit is one directory or set of scripts with a common purpose, together with its test file. The size limit in rule 2
counts the program only, not its test. "About" 150 lets a program up to roughly 170 lines stay in class 3 when it
has no second consumer and is wired to this fleet's units; rule 3 then does not apply to it. The data a tool reads
from this fleet stays in class 1 when the tool moves. Examples are the record kinds in `metrics/records.json`, the
scorecard targets in `metrics/targets.json`, and the model list and recording rules in `pkgs/llm-bench/models.nix` and
`pkgs/llm-bench/rules.nix`.

## How a class 4 tool comes back

The tool's repository exports what a host needs, and this repository only configures it:

- `packages.<system>.<tool>`: the build, the tool's own tests running in its check phase or in the repo's own CI;
- `nixosModules.<tool>`: options, units and users, taking any port from this repo's `sam.fleet.listeners` entry
  (the firewall rule stays here, in `modules/core/fleet.nix`);
- a pinned input in `flake.nix` (`?rev=` in the URL, like factum and nix-audit), the module imported where the role
  wants it, and only option values and fleet data on this side.

Today no sammasak input fully follows this pattern:

- factum, nix-audit, llm-gateway and herman are source-only inputs (`flake = false`), as are other sammasak inputs.
  These four are the ones whose build recipes live here, in
  `pkgs/factum/package.nix`, `pkgs/nix-audit/package.nix`, `pkgs/llm-gateway/package.nix` and
  `pkgs/herman-web/package.nix`. The llm-gateway module is `modules/homelab/llm-gateway.nix`.
- The only sammasak input consumed as a package is paddock, through `inputs.paddock.packages` in
  `flake-modules/overlays.nix`.
- No sammasak input supplies a NixOS module.

The first class 4 move therefore sets the pattern, and the existing four can follow it later.

Each move has a standing cost. A change to the tool becomes a release in its repository plus an input bump PR here.
A change that touches both the tool and its module becomes two coordinated PRs, with the tool's going first.

## Class 4 shortlist

The list is ordered by lowest move cost. "PRs" counts first-parent commits on main in the last 30 days whose file list
(`git diff --name-only <parent> <commit>`) touched the tool, including its test. "Both" counts those that also touched
one of the consumers listed in its row in the same PR; the list is exactly what was counted. Lines include the tool's
test.

| # | Unit | Paths | Consumers counted for Both | Lines | PRs | Both | Target repository |
|--:|---|---|---|--:|--:|--:|---|
| 1 | pi-harness bundle (vendored build output) | `modules/home/pi-harness/pi-harness.bundle.mjs` | `modules/home/pi-harness/default.nix` | 468 | 0 | 0 | pi-harness (existing, already the source) |
| 2 | local-lane and its lane checks | `scripts/local-lane.py`, `scripts/lane-checks/` | `devenv.nix` | 634 | 2 | 1 | agent-runtime (new) |
| 3 | alert-investigations | `pkgs/alert-investigations/` | `modules/homelab/alert-investigations.nix`, `flake-modules/alert-investigations-check.nix` | 921 | 3 | 1 | agent-runtime (new), after exec-pool, whose `exec-pool start` it calls |
| 4 | heavy-lock | `pkgs/heavy-lock/` | `modules/core/work-locks.nix`, `modules/workers/execution-pool.nix`, `devenv.nix` | 303 | 3 | 3 | agent-runtime (new) |
| 5 | scorecard | `pkgs/scorecard/` | `devenv.nix`, `metrics/targets.json` | 710 | 4 | 3 | devenv-platform (existing) |
| 6 | nav-metrics | `scripts/nav-metrics.py` | `modules/homelab/nav-metrics.nix` | 1309 | 4 | 3 | platform-metrics (new) |
| 7 | shunt-metrics | `scripts/shunt-metrics.py` | `modules/homelab/shunt-metrics.nix` | 1147 | 12 | 3 | skills (existing; it reads that repo's hook log) |
| 8 | exec-pool-push-filter | `pkgs/exec-pool-push-filter/` | `modules/workers/default.nix`, `flake-modules/exec-pool-push-filter-check.nix` | 1288 | 5 | 5 | agent-runtime (new) |
| 9 | llm-bench program | `pkgs/llm-bench/llm_bench.py`, `pkgs/llm-bench/fixtures/`, the two `scripts/ollama-g1-*` | `flake-modules/llm-bench.nix`, `modules/homelab/monitoring/gpu-exporter.nix`, `modules/homelab/monitoring/prometheus.nix` | 1322 | 8 | 5 | llm-bench (new) |
| 10 | scheduled-gate | `pkgs/scheduled-gate/` | `modules/homelab/scheduled-gate.nix`, `flake-modules/shipping-check.nix` | 494 | 9 | 7 | agent-runtime (new) |
| 11 | guest-records | `scripts/guest-records.py` | `modules/workers/core/records.nix`, `modules/workers/default.nix`, `modules/workers/execution-pool.nix`, `hosts/acer-swift/configuration.nix` | 798 | 8 | 8 | agent-runtime (new), with platform-record, whose spool it reads |
| 12 | platform-record | `pkgs/platform-record/` | `modules/workers/core.nix`, `modules/workers/execution-pool.nix`, `modules/programs/cli/coordinator-wakeup.nix`, `modules/homelab/loki.nix`, `devenv.nix`, `metrics/records.json` | 543 | 13 | 11 | agent-runtime (new) |
| 13 | shipping-metrics | `scripts/shipping-metrics.py` | `modules/homelab/shipping-metrics.nix`, `flake-modules/shipping-check.nix` | 1347 | 21 | 16 | platform-metrics (new) |
| 14 | exec-pool | `pkgs/exec-pool/` | `modules/homelab/exec-pool.nix`, `modules/homelab/exec-pool-runner.nix`, `modules/homelab/exec-pool-legacy-sessions.nix`, `modules/workers/execution-pool.nix`, `flake-modules/exec-pool.nix`, `lib/exec-pool-ssh.nix` | 21333 | 76 | 32 | agent-runtime (new) |

`devenv.nix` is one of the consumers for heavy-lock, platform-record, scorecard and local-lane. 126 PRs touched that
file in the window, so "Both" is an upper bound for those four.

exec-pool's NixOS module would also take the shell glue now embedded in `modules/homelab/exec-pool.nix`,
`modules/homelab/exec-pool-runner.nix`, `modules/homelab/exec-pool-legacy-sessions.nix`, `lib/exec-pool-ssh.nix` and
the lane wrappers in `modules/workers/execution-pool.nix`.

## Borderline units, kept in class 3

- `codex-egress-refresh`, 166 lines of Python embedded in `modules/workers/codex-auth.nix`, with a test. It is wired to
  this host's units: on success it starts `codex-egress-token`, whose script restarts the runner units. It has no
  second consumer. It should be extracted to a package next to its module.
- `modules/programs/cli/herdr/agent-launcher.sh`, 157 lines.
- The rf-lab tools, 476 embedded lines across five modules under `modules/rf-lab/`, each program under 150 lines.

## Totals at the read time

| Class | Units | Lines |
|:-:|--:|--:|
| 1 | 6 | 1431 |
| 2 | 13 | 23776 |
| 3 | 29 | 4653 |
| 4 | 14 | 32617 |

## How a tool leaves this repo

Read at main `326a9d36`, 30 Nov 2026 14:55 CET. The other repositories were read through the GitHub API at their
default branch heads: devenv-platform `e0e13205`, factum `bb433b86`, skills `e128dd10`, nix-audit `b9d84089`,
llm-gateway `021a9743`, herman `316291c9`, pi-harness `3d4d1819`, rf-proto `a5a56959`. Host facts come from each
host's toplevel derivation at `326a9d36`: `nix eval` of its drvPath, then `nix-store -qR` of that `.drv`, nothing
built. No unit counted below changed between the inventory's read (`5955a92f`) and this one. Since then, main has
moved to `1643293b`, and of these units only exec-pool changed (#1019).

### 1. What the tool's repository exports

- `packages.<system>.<tool>`: the build, with the tool's tests in its check phase.
- `nixosModules.<tool>`: everything a host runs. It owns the systemd unit, the system user, the state directory and
  the options. A port is the one exception: the module reads it from an option this repo sets from its
  `sam.fleet.listeners` entry, so the firewall rule stays in `modules/core/fleet.nix`.
- This repo imports the module where a role or host wants it and sets option values and fleet facts (`sam.fleet.*`)
  only. No unit, script or package recipe for the tool remains here.
- A program that only a dev shell runs still comes as `packages.<system>.<tool>`, pinned in `devenv.yaml` (section 2).
  heavy-lock's program is that case today; its module, the lock lanes, is a host's (plan A).

### 2. How the input is pinned and bumped

- A tool a host runs is a flake input in `flake.nix`, pinned by commit in the URL (`?rev=<sha>`, as factum and
  nix-audit are), so `nix flake update` does not move it. Its lock entry is in `flake.lock`.
- A tool only the dev shell runs is an input in `devenv.yaml`, pinned the same way (as `platform` is), with its lock
  in `devenv.lock`. A tool used by both is pinned in both files at one rev, and the bump PR moves both.
- One bump PR per tool change. It edits the rev, the lock and any option values, nothing else. Its body carries
  `just drv-parity origin/main HEAD`, which prints every host whose toplevel drvPath moved. Those hosts are the
  bump's deploy list; a bump that moves none owes no deploy.
- The pinned rev is a commit on the tool repository's main whose own checks passed. No tag is needed.

### 3. Where the tests run

- The tool's tests run in its own repository, devenv-native per ADR-026 (vault `homelab/decisions/`): devenv tasks
  for its gates, the package's check phase for its unit tests, and a VM or nspawn test of its NixOS module.
- This repo keeps two things per tool, both class 2:
  - one eval assertion per option it sets, in a flake check or the consuming module's `assertions`, stating the
    value this fleet relies on (a listener's port, a host's enable, a bind the guests need);
  - the post-deploy check `just deploy` runs (`scripts/post-deploy-check.sh`): the tool's unit is not failed or in a
    restart loop, plus any file or socket other units here depend on.
- A test of the tool's own behaviour does not stay here, even when this repo wrote it (rule 1 above).

### 4. A change that needs both sides

1. The tool PR, in the tool's repository: the new behaviour behind a new option whose default keeps today's
   behaviour. A renamed option keeps the old name working (`lib.mkRenamedOptionModule`).
2. The bump PR here: the new rev and the option value that turns the behaviour on, with its eval assertion.
3. Later, a tool PR may drop the old name, once no rev pinned here sets it.

The reverse order breaks the gate: a rev whose module needs an option value this repo does not set yet fails every
host's evaluation.

### 5. Versioning

The commit pin is the version. `version` in the tool's package is informational, and nothing here reads it. A tool
cuts a tag only when a consumer outside this fleet asks for one.

## Worked plan A: heavy-lock, the first move

**What it is today.** `pkgs/heavy-lock/heavy_lock.py` (130 lines) and `package.nix` (43), tested by
`scripts/test-heavy-lock.py` (130): 303 lines. No host installs it. `devenv.nix` builds it (`heavyLock =
pkgs.callPackage ./pkgs/heavy-lock/package.nix { }`) and wraps two gate tasks in it (`nixos:qa` and
`seventh-host-test`), and `nixos:qa-push-test` runs its test. It takes `heavy-work.lock`, and under the scheduled
gate also `scheduled-gate.lock`. Those files, with `light-work.lock`, are made on the host by
`modules/core/work-locks.nix`, which `modules/workers/default.nix` imports and sets as `services.devEnvironments.sharedLocks`, which `modules/workers/core.nix` binds read-only into every guest. All six hosts carry the lane files: `work-locks.conf` is in each
toplevel's closure.

**Files that move to the new repository:**

| Path | What it becomes there |
|---|---|
| `pkgs/heavy-lock/heavy_lock.py`, `pkgs/heavy-lock/package.nix` | `packages.<system>.heavy-lock` |
| `scripts/test-heavy-lock.py` | a devenv task and the package's check |
| `modules/core/work-locks.nix` | `nixosModules.heavy-lock`: the lock directory and its lane files |

**Files that stay and change in the bump PR:**

| Path | Change |
|---|---|
| `devenv.yaml`, `devenv.lock` | the new input, pinned by rev |
| `flake.nix`, `flake.lock` | the same input, for the module |
| `devenv.nix` | `heavyLock` comes from the input; the `test-heavy-lock.py` line in `nixos:qa-push-test` goes. The two `exec ${lib.getExe heavyLock}` lines are unchanged. |
| `modules/workers/default.nix` | imports the input's module instead of `modules/core/work-locks.nix`; its bind assertion reads the module's options |
| `scripts/drv_parity.py`, `scripts/test-drv-parity.py` | `drv_parity.py` imports `heavy_lock` from `pkgs/heavy-lock` by path (`lock_id`, `holders`, `ancestor`, `descends_from_holder`), and its test patches those. Settled: it calls the packaged `heavy-lock` binary on PATH, never an import by path. The binary takes all of argv as the command to run under the lock today, so the probe is a reserved leading flag, `heavy-lock --probe LOCKFILE`: it prints the lock's holder pids (what `announce()` names, for the heavy and the light lane) and exits 0 when this process or an ancestor holds it (what `heavy_held()` asks). The test stubs that binary instead. |
| `scripts/test-qa-push.py` | uses `pkgs/heavy-lock` as the fixture for the push hook's ruff lint; it switches to another `pkgs/` unit with ruff lines |
| `scripts/nix-audit-candidate.sh` | its comment and its user-facing message (`deploy a generation with modules/core/work-locks.nix first`) name the module's new home |
| path pointers: `CLAUDE.md` (line 38), `devenv.nix` (the comment at line 1381), `docs/boundary.md` (this page: the shortlist row, plan A and the Home table), `docs/local-inference-bench.md`, `docs/modernization.md`, `docs/nspawn-workers.md`, `modules/workers/execution-pool.nix`, `pkgs/exec-pool/src/runner_main.rs` (line 94), `scripts/test-platform-records.py` (line 95) | each names `pkgs/heavy-lock` or `modules/core/work-locks.nix`; `nixos:lint-pointers` fails a pointer to a deleted path, so each is reworded to name the input |

The Justfile has no line that calls heavy-lock: `just heavy-busy` probes the lock with `flock`, so it stays as is.

**Options the module exposes:** `enable`; `directory` (default `/run/work-locks`); `lanes` (default `heavy-work`,
`light-work`, `scheduled-gate`). It emits the same `systemd.tmpfiles.settings.work-locks` attribute as today, so the
bump moves no host's drvPath. `just drv-parity origin/main HEAD` showing all six hosts unchanged is the bump's proof.

**What stays here:**

- Eval assertion: the one `modules/workers/core.nix` already makes, that each guest binds the lock directory
  read-only from the directory the module creates, with its heavy-work and light-work lanes. It reads the module's
  `directory` and `lanes` instead of the tmpfiles attribute.
- Post-deploy check: none names the lock files today. The bump PR adds one line to `scripts/post-deploy-check.sh`:
  on a host that declares the lanes, each `<directory>/<lane>.lock` exists and is owned by root.

**Order of PRs:**

1. The coordinator creates sammasak/agent-runtime (private) when plan A starts. Its first commit is the three moved
   paths, with `package.nix` and the test running as they do here, plus `flake.nix` and `devenv.nix`.
2. A tool PR there adds the `--probe` flag `drv_parity.py` calls (the table above): the packaged binary, never an
   import by path.
3. One bump PR here: the inputs, the changed files above, and the deletion of `pkgs/heavy-lock/`,
   `scripts/test-heavy-lock.py` and `modules/core/work-locks.nix`. Its body carries `just drv-parity origin/main HEAD`
   with no host moved, and it rewords every path pointer above, this page included. Plan A moves no host.

**Cost.** Over 31 Oct to 30 Nov, 3 PRs touched heavy-lock (#549, #627, #871), and all 3 also touched a consumer
(issue #295, comment 7279500797). After the move, each of those is a tool PR plus a bump PR. The one-time cost is the
`drv_parity` probe flag, the `test-qa-push.py` fixture and the ten files' pointers. The standing cost is a second
lock file (`devenv.lock` beside `flake.lock`) to bump in step.

## Worked plan B: the exec-pool family, one later move

These five units go together because they call each other: exec-pool's lane wrappers write platform records,
guest-records ships the spool platform-record writes, the push filter reads the pool's slot list, and the runner
reads the scheduled gate's lock. Figures are over 31 Oct to 30 Nov, from issue #295, comment
7279500797, except the family totals, counted here the same way.

| Unit | Moves | Module options | Stays here | Lines | PRs | Both |
|---|---|---|---|--:|--:|--:|
| exec-pool | `pkgs/exec-pool/` (74 files: the crate, `tests/*.rs`, 49 migrations), `flake-modules/exec-pool.nix`, `tests/execution-pool-vm.nix`; as its module, `modules/homelab/exec-pool.nix`, `exec-pool-runner.nix`, `exec-pool-legacy-sessions.nix`, `exec-pool-options.nix`, `lib/exec-pool-ssh.nix` and the lane wrappers in `modules/workers/execution-pool.nix` | the `homelab.execPool.*` options in `exec-pool-options.nix` (17 top-level, 24 with the 3 nested under `slot` and the 4 under `light`), names kept | `flake-modules/exec-pool-db-check.nix` (acer's Postgres, firewall and sops wiring), `modules/homelab/monitoring/rules/exec-pool.yaml` and its test, each host's option values | 21333 | 76 | 32 |
| exec-pool-push-filter | `pkgs/exec-pool-push-filter/`, `scripts/test-exec-pool-push-filter.py`, `flake-modules/exec-pool-push-filter-check.nix`, the `exec-pool-push-filter` unit now in `modules/workers/default.nix` | the socket and metrics paths; the per-instance `egress.github.ownRefs` stays a workers option | the Caddy egress matchers in `modules/workers/default.nix` | 1288 | 5 | 5 |
| scheduled-gate | `pkgs/scheduled-gate/`, `scripts/test-scheduled-gate.py`, `modules/homelab/scheduled-gate.nix` | `enable` today; the repository URL it hard-codes becomes an option | acer's `homelab.scheduledGate.enable`, `flake-modules/shipping-check.nix`, the ScheduledGateRed and ScheduledGateOverdue rules | 494 | 9 | 7 |
| platform-record | `pkgs/platform-record/`, the writer half of `scripts/test-platform-records.py`, `scripts/fixtures/platform-record-parity.json` | none: a package its callers run | `metrics/records.json` and the schema half of the test (dashboard kinds against callers); `pool_merge_check.py` and `deferred-checks.py`, which run or read `platform_record.py` by path and take it from the input | 543 | 13 | 11 |
| guest-records | `scripts/guest-records.py`, `scripts/test-guest-records.py`, the `dev-env-records` units in `modules/workers/core/records.nix` | `services.devEnvironments.records` (`url`, `address`, `kinds`, `usage`, `fleet`, `program`, `recorder`) | Loki's address from `sam.fleet`, the kinds list | 798 | 8 | 8 |

Family totals: 24456 lines. 107 PRs touched at least one of the five (the per-unit sum, 111, counts a PR once per
unit), and 72 of them also touched a consumer of any of the five (70 without `devenv.nix`). Counted with
`git log --first-parent --since=2026-10-31T14:10+01:00 5955a92f -- <tool paths>`, then
`git diff --name-only <parent> <commit> -- <consumer paths>` per commit, over the paths in the shortlist rows.

Hosts, from the toplevel closures: exec-pool on lenovo (its client), acer and msi; the push filter on acer and msi;
scheduled-gate on acer; platform-record on lenovo, acer, msi and asus; guest-records on acer, msi and asus. black-pi
carries only the pool's alert rules, which stay.

Eval assertions that stay: `exec-pool-db-check` as it is; one assertion per option set on acer and msi
(`slots`, `queueListener`, `remoteRunners`); `scheduledGate.enable` on acer alone. Post-deploy: the generic unit
check already covers `exec-pool-runner-*`, `exec-pool-push-filter`, `scheduled-gate.timer` and `dev-env-records`.

**What blocks it.** The pool lane waits behind two higher topics: goals.md gives slots to #295 first, then Paddock,
then the agent runtime. Its open work changes exactly the files that would move. PR 997 (open, `pkgs/exec-pool/src/bin/exec-pool.rs`,
graded 8/10 on an older head, `0933fff6`; its head `5199c1e7` is ungraded) and issue #1006 (open, unpushed work lost at a slot reset, row 0a) both land in `pkgs/exec-pool`
and its modules. Moving first would force each to be cut again in the new repository. The move waits until PR 997 is
merged, #1006 is closed and the lane is released: plan B stays unscheduled until then. At 76 tool PRs a month, exec-pool alone would be about 2.5 bump PRs
here a day.

## Home: a new agent-runtime repository or devenv-platform

The candidates, on their consumers today:

| | devenv-platform (existing) | agent-runtime (new) |
|---|---|---|
| Flake outputs | none: no `flake.nix`, a library of devenv modules (`modules/*.nix`: sdlc, gate-record, fleet-pins, factum, pi and others) | `packages` and `nixosModules`, as section 1 asks |
| Repos that consume it | 6, each through its own `devenv.yaml` pin: factum, nix-audit, llm-gateway, herman, pi-harness, nixos-config | 0 |
| Hosts | through nixos-config only: a source-only flake input (`flake = false`, locked at `e0e13205`) whose files the Pi module (`modules/programs/cli/pi`) puts on every host it imports; no unit, service or NixOS module | the hosts in the next table |
| Change rate | 27 merges to main from 31 Oct to 30 Nov | the units below: 107 PRs here in the same window |

What the first movers are consumed by:

| Unit | Repos | Hosts |
|---|---|---|
| heavy-lock (the program) | 1, nixos-config: `devenv.nix` (two gate tasks and a test) and `scripts/drv_parity.py`. factum's dogfood and evidence-matrix scripts only tell the reader to run them under the heavy-work lock. | 0 of 6: it is in no toplevel's closure |
| the lock lanes (`work-locks.nix`) | nixos-config (heavy-lock, the lane wrappers, exec-pool's runner, which reads `scheduled-gate.lock` to claim on fewer slots, and `scripts/nix-audit-candidate.sh`, which takes the heavy lane with `flock -o`); skills reads them (its `host:locks` task) | 6 of 6 |
| scheduled-gate | 1, nixos-config, the repository it gates | 1: acer |
| platform-record | 1, nixos-config (`devenv.nix`, the workers, the lane wrappers, `coordinator-wakeup.nix`, two gate scripts). devenv-platform's pi-offload README uses it when it is on PATH. | 4: lenovo (the coordinator's delivery record), acer, msi and asus (the workers' records) |

**Decision (coordinator, 30 Nov 2026): the home is a new agent-runtime repository.** The coordinator creates
sammasak/agent-runtime (private) when plan A starts. Plan A (heavy-lock) goes first; plan B (the exec-pool family)
stays unscheduled behind PR 997 and #1006. The reasons:

- Every unit in plans A and B except the heavy-lock program is a NixOS module or a package a host runs.
  devenv-platform has no flake and exports no package or module. It reaches hosts today only as Pi agent files read
  from its source. Giving it both outputs would make it the home of host services (the pool's runner units and its
  Postgres migrations among them) for 6 consumers, 5 of which pin it only for their dev shells.
- The family's change rate is about 4 times devenv-platform's (107 PRs against 27 merges in 30 days). Each of the
  five other consumers would see that churn in every devenv-platform bump, for code none of them runs.
- No repository other than nixos-config runs any of these units today. A home shared with 5 unrelated consumers buys
  nothing now.
- heavy-lock alone would fit devenv-platform, since its only program consumer is a dev shell. But its lock lanes are
  a host module, and the scheduled gate and the lane wrappers share those lanes. Splitting the lock between two
  repositories would put one protocol behind two pins.

The cost of the new repository is its own devenv, gate and pin.
