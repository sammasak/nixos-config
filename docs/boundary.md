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
| 11 | guest-records | `scripts/guest-records.py` | `modules/workers/core.nix`, `modules/workers/default.nix`, `modules/workers/execution-pool.nix`, `hosts/acer-swift/configuration.nix` | 798 | 8 | 8 | agent-runtime (new), with platform-record, whose spool it reads |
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
