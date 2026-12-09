# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A NixOS + Home Manager configuration repository using **flake-parts**. Manages Linux servers and laptops from a single flake.

## Build & Deploy Commands

```bash
# ── Verification: devenv tasks, also run by the git hooks. nixos:qa runs every gate; most
#    gates also have their own nixos:* task, listed with descriptions in devenv.nix `tasks`. ──
devenv tasks run nixos:qa           # every gate (= just check): lints, secrets-verify, the probe, flake check, then the tests; on asus the flake check and the four slowest tests run side by side
devenv tasks run nixos:workers-eval-test  # scripts/test-workers-eval.py; run it only so (needs caddy, nft on PATH), never as bare python
devenv tasks run nixos:flake-check  # what nix flake check --all-systems checks, one output per nix process (a node's two deploy checks share one; a host's toplevel is evaluated inside its deploy-activate check): evaluates every output and builds every x86 check (incl. the QEMU tests; it, and so `just verify`, refuses on lenovo, which must not boot them) except one that would compile against CUDA off its own node, which is deferred to that node's gate and listed; evaluates the Pis (= just verify)
# Hooks: the shims in .githooks/ (core.hooksPath) run prek on the checkout's .pre-commit-config.yaml,
# which entering the devenv generates (.envrc does it on cd); without one, the main checkout's:
#   pre-commit: comment-ban, lint-pointers, lint-nix-ratchet (statix, deadnix), lint-glue-ratchet, lint-shell, deploy-rs-pins; commit-msg: subject <= 72 chars, a body needs a `Why:` line;
#   pre-push:   no-force guard, one ref with new commits per push, the commit-msg rules on each origin/main..pushed commit, + the fast set on the PUSHED commit in a temp
#               worktree, at any hour: the lints, nix fmt --ci, secrets-verify and nixos-push-eval (the flake check's
#               `nix flake show --all-systems` with its checks 8 to a nix process under a 3G heap cap, a batch over it one check
#               per process, each under the light lane; 3.65 GiB at most and about 6 min of runs on msi on 2 Dec, lane waits
#               apart (devenv.nix flakeShow, #1161), import-from-derivation off: no check's derivation, no build;
#               its own gate-step record; skipped, result=cached, for a tree whose flake show passed before under the
#               same nix for this user, or for a pushed ancestor's with only its UNREAD files modified since (basis=; its
#               tree is recorded as inferred, which the flake check and pool-merge-check never take for a pass):
#               scripts/eval_record.py, NIXOS_EVAL_RECORD=0 reads none), plus, for each pkgs/<name>/ changed (every one without a merge base or with a flake.lock change), the ruff lines its package.nix runs (`nixos:lint-pkgs-ruff`). It prints `full QA not run for <sha>, owed to the scheduled gate on main`
#               and records `gate … result=owed mode=fast` (`basis=` too after a basis skip): never a pass, no green tree; `just qa-owed` lists them.
#               Lints only when everything changed since origin/main is docs/ or a top-level *.md, plus the
#               tests whose scripts/test-* names a changed file; also lints only for a tree a full gate passed here
#               under the same gate and system generation, or it plus such docs. After the fast set, the gates running
#               a changed scripts/test-*, or one naming a changed path, run once each; one only sideBySide or a flake check runs is owed.
#               nixos:qa runs scripts/test-qa-push.py on the hook's own text, without Nix.
#   The full gate: `scheduled-gate.timer` on acer (modules/homelab/scheduled-gate.nix, three times a day) runs
#               nixos:qa on origin/main in a fresh worktree when main has moved, mode=scheduled, under the heavy
#               lock; ScheduledGateRed and ScheduledGateOverdue report it (docs/shipping.md#the-scheduled-full-gate).
#               For a risky change before merging: `just full-gate [REF]` (a clean worktree at REF, nixos:qa).
#               A manual nixos:qa that passes on a clean checkout, unchanged through the run, records its tree
#               (scripts/qa-green.sh, in the common git dir's nixos-qa-green), so pushing that commit afterwards runs
#               the lints only; with any change no commit holds it records nothing.
#               Tracked files only: what .gitignore hides is not compared.
#               nixos:qa takes /run/work-locks/heavy-work.lock itself (pkgs/heavy-lock); an ancestor that
#               holds it (`flock -o`) counts, and a launcher holding it across systemd-run sets NIXOS_QA_LOCKED=1.
#               "Is a heavy job running on this host?" is `just heavy-busy` (the lock, and its holder; exit 0 busy,
#               1 free), not pgrep: the gate's process is nixos-qa, and a `flock -o` job has any name.
#               A check deferred to its own host is printed as `nixos-qa: deferred-checks head=<sha>
#               checkout=clean|dirty <owner>:<check>…` and in the gate record (head=, checkout=, deferred_checks=);
#               the flake check records every check it builds, an owner's own deploy checks included, as
#               `check=<check> owner=<host> seconds= eval_seconds= compiled=<n> fetched=<n>
#               result=built|fetched|present|fail|dry head=<sha> drv=<drv>`, the deferral as `result=deferred … drv=<drv>`;
#               Shipping's "where a gate's time goes" panels read them.
#               `just deferred-checks <full sha>` lists them and exits 1 while one still waits for its owner; merge on 0.
# The tests read the hosts through one probe evaluation (scripts/gate-probe.nix), built once by nixos:qa.
# ── Gate runner: a host gating a branch it did not write ──
#   Fetch the branch (from its bundle when handed one) and add a fresh worktree at it, HEAD checked against the sha
#   handed over; `devenv shell -- true` in it first, or the hook shims use the main checkout's config.
#   Movers, two forms. `just parity` without BASE compares with the merge base with origin/main (the commit the branch
#   was cut from, or main as last merged in); passing a newer origin/main counts main's own commits as movers. The
#   hand-off form compares, per host, the branch head merged locally with current origin/main against current
#   origin/main, so main's own commits never show; it is what the gate runner reports. Parity's lines, per host,
#   `node <host>` and `deploy-settings`: `same`, `MOVED` (base:/tree: below), `ADDED`/`REMOVED`, `none` (no node).
#   No gate while that host is deployed or switched: `just deploy` takes no heavy lock, and the green is keyed on
#   /run/current-system, so a switch mid-run leaves its green unrecorded and the next push of that tree gates in full.
#   `gh` is not signed in on asus-b460m and msi-ms7758 (no sam.workers.ghHostsFile there): git pushes over SSH work,
#   `gh` (PRs, comments, reviews) fails; leave the PR text in a file for a host with a login to post.
# ── Check lane (#1208): msi runs gates and narrow checks by day, with no model ──
#   On acer (lukas, or another exec_pool_submit user; the coordinator through its wrapper):
#   `exec-pool check --repo https://github.com/OWNER/REPO --rev <40-hex> --gate NAME --timeout SECS
#   --requires host-msi-ms7758 [-- COMMAND...]` (COMMAND by default `devenv tasks run NAME`; one of your own only under
#   `--gate check:NAME`, so no record claims a gate that did not run). msi clones the commit
#   fresh in a slot and runs it; check waits, writes the gate record and prints its path, exit, host, seconds and
#   log (`exec-pool logs ID`); exit 0 only for a command that exited 0. Then, on acer,
#   `devenv tasks run gate:verify --input gate=NAME --input repo=github.com/OWNER/REPO --input head=<sha>`.
#   A heavy gate takes the heavy lock itself (nixos:qa) or in COMMAND (`flock -o /run/work-locks/heavy-work.lock ...`),
#   and must fit msi's slot limit below: a gate over 3600 s (a cold nixos:qa) cannot finish in the lane.
#   msi off (21:00 to 08:30, weekends): the task waits queued, nothing wakes msi; `--wait SECS` returns 124 meanwhile
#   and the same flags later find the task. Not worth the wait: run it in the acer lane as before.
#   The same flags always find the same task, a failed one too: a rerun needs a new `--key`. msi's slot stops a run at
#   homelab.execPool.timeoutSecs (3600 s) whatever `--timeout` says (then no passing exit); a `--requires` no slot seen
#   in the last 4 days offers is refused.
#   Pool sessions run their checks in their own slot: a guest has no queue access.

nix fmt                             # nixfmt over every .nix file except the flake-modules/hosts.nix table; nixos:qa runs it
                                    # in CI mode (nixos:fmt-check), so an unformatted file fails the gate

# Or manually verify specific host:
nix build .#nixosConfigurations.<hostname>.config.system.build.toplevel --no-link

# QEMU proof (a package, not a check):
nix build -L .#packages.x86_64-linux.rf-hwsim-dataplane

# ── Deployment (switch is plain nixos-rebuild; build/diff use nh) ──
just switch [HOST]            # Build and activate
just build  [HOST]            # Build only
just diff   [HOST]            # Build and print the package diff vs the running system

# Push from lenovo with deploy-rs (magic rollback; logs in as `deploy`, no password).
# --skip-checks; the deploy-rs client and the evaluations run as a system unit in the nix-daemon's slice (6G, no swap;
# scripts/nixwork_run.py through deploy@127.0.0.1's sudo), outside user.slice. The scheduled gate runs the
# flake check on main; a dirty tree or a HEAD not on origin/main is refused (DEPLOY_UNGATED=1 breaks glass).
just deploy HOST              # HOST: a deploy-rs node, any other name is refused
#   then, whatever deploy-rs returned, it checks the target (scripts/post-deploy-check.sh: running,
#   no unit in a restart loop, condition-skipped units listed; /run/current-system = the system profile's
#   generation; no home shadowing a NixOS user unit, per the activation's /run/shadowed-user-units) and exits
#   non-zero if any fails: a host left degraded, looping, off that generation or with a shadowed user unit (deploy-rs rolls back a failed activation itself; naked-pi not until #474).
#   A failed check rolls nothing back, and a host degraded for an unrelated, pre-existing reason
#   fails every deploy: read `systemctl --failed` on the target.
#   A deploy of a HOST already being deployed is refused at once (result=locked, naming the holder); one of another host waits
#   while one runs its checks, drain and deploy-rs (a Pi's build on a cache miss included), up to DEPLOY_LOCK_WAIT s (default 1800; result=waited, or result=lock-timeout).
#   Unattended: `coordinator-act deploy:host` on lenovo runs it for a host on an approved needs-live issue's `deploy-hosts:`
#   line that the owner gave a thumbs-up (main as of that reaction, one deploy per host per issue; docs/rollout-coordinator.md),
#   or, with sam.herdr.coordinatorWakeup.mayDeploy on (default off), the coordinator's own chat-order issue (main's head), from the
#   interactive session only (the wake-up session is refused).
#   Daily: lenovo's user timer daily-deploy (hourly 09:00 to 20:00, option homelab.dailyDeploy.calendar, modules/homelab/daily-deploy.nix, pkgs/daily-deploy; off with
#   homelab.dailyDeploy.enable = false) deploys origin/main's current head by sha, no green full gate required (owner, 9 Dec: a merged head is deployed at once, the scheduled gate is only a backstop);
#   nothing only when the scheduled gate's last run failed on exactly that head,
#   with `just deploy` to acer-swift, msi-ms7758, asus-b460m, black-pi in that order from its own checkout (black-pi
#   after `just prebuild black-pi`, for each sam.fleet `prebuilt` host on sam.fleet.aarch64Builder, capped at 3 h and
#   msi's power-off apart from the deploy's bound, skipped at once when msi is down or powers off within the hour;
#   when it fails the deploy builds on the Pi), stopping at
#   the first failure, rollback or failed check; a down or current host is skipped, msi and asus never after 20:30,
#   lenovo never. After each it checks failed units, on acer exec-pool-migrate and on acer and msi the slot probe's
#   second run, recorded as a deploy record result=verified|verify-failed (verify-skipped when msi's power-off leaves no
#   time for the probe; the run goes on); a deploy past its bound gets SIGTERM to its process group, which stops its
#   nixwork unit and clears the drain (`journalctl --user -u daily-deploy`).
#   lenovo      loopback self-push, proves the deploy-rs path
#   acer-swift  builds on acer (remoteBuild)
#   msi-ms7758  builds on msi; only in its Mon-Fri ~08:30-21:00 power window
#   asus-b460m  builds on the asus (Windows dual-boot worker); only in its Mon-Fri ~08:30-21:00 power window
#   black-pi    builds on the Pi; run inside zellij, it takes hours on a cache miss. Inside msi's window, first
#               `just prebuild black-pi`: msi builds its deploy profile (aarch64 under binfmt, its heavy lock, never
#               woken, refused within an hour of its poweroff or on a tree deploy would refuse) from the Pi's own
#               substituters, store-upload hands it to acer, and the recipe waits until acer's cache serves every
#               output; the Pi substitutes from acer's and lenovo's caches (sam.fleet storeCacheCaller), so its deploy
#               downloads the closure signed by acer and copies nothing unsigned
#   naked-pi    Pi 3 rf-lab; builds on the Pi, cache hits only, except the patched deploy-rs (not cached, a
#               2.3 GiB Rust build): first, from lenovo,
#               nix copy --no-check-sigs --from ssh-ng://deploy@black-pi \
#                 --to 'ssh://deploy@naked-pi?remote-program=sudo%20nix-store' \
#                 $(ssh deploy@black-pi nix-store -qR /nix/var/nix/profiles/system | grep -- '-deploy-rs-')
#               (black-pi deployed first; the path is unsigned and naked-pi trusts only root, hence sudo).
#               Owed (#474): naked-pi was offline when this landed, so its next deploy needs this step first.
just checks HOST              # Realise HOST's system.checks where its deploy builds and print, per check, built or
                              # substituted (and the cache keys that signed it); deploy and dry-activate run it first, and stop on a failure;
                              # lenovo only, as deploy and dry-activate: its evaluations run through scripts/nixwork_run.py
just dry-activate HOST        # Same build and copy, then the units a switch would stop/restart/reload/start
                              # and the closure diff vs the running system; activates nothing, and exits
                              # non-zero when the dry activation fails (it reruns it: deploy-rs ignores the status)
just role-vm-test [BREAK=1]   # QEMU boot of the runtime-host role (msi only); BREAK=1 must fail. The VM tests are
                              # flake checks, so the gate boots them when their inputs change
```

Current hostnames: `acer-swift`, `lenovo-21CB001PMX` (flake attribute `lenovo`), `msi-ms7758`, `asus-b460m`,
`black-pi` (aarch64; evaluated but not built on x86 hosts, build it on the Pi),
and `naked-pi` (Pi 3 `rf-lab` node; `just deploy naked-pi`;
runbook `~/knowledge/homelab/runbooks/naked-pi-rf-lab.md`).
`HOST` is the **flake attribute**, which for lenovo is not its hostname — the
`host` variable at the top of the Justfile does that mapping, so `switch`, `build`, `diff` and `audit-candidate` need
the argument only when targeting another machine; `deploy`, `dry-activate` and `checks` always need it.

Host roles set by the owner (7 Dec, #1215): acer = hosted model sessions; msi = builds and checks with no model
(#1208; until it is live msi's slots still take claude); asus = Paddock and Pi agents (#1209, #1210). `exec-pool`
makes a sammasak/paddock pool task require `paddock`, which only asus's slots offer once #1221 is live (refused until
then), unless `--no-gpu` (`docs/records/execution-pool-contract.md`, Submitting).

## Architecture

`flake.nix` imports every file under `flake-modules/` (import-tree);
`modules/roles|home/*.nix` auto-register; hosts are 3 files under
`hosts/<name>/` wired by an entry (roles and deploy fields) in `flake-modules/hosts.nix`; all host metadata
flows through the strict `sam.profile` submodule (unknown fields are build
errors) and GUI-ness keys off `sam.desktop.enable` alone. Full detail:
`docs/architecture.md` (profile field table, registry, desktop
specialisations, module layout).

### Secrets

SOPS-nix with age-based encryption. Config in `secrets/.sops.yaml`. Secrets decrypt at activation (every switch and boot) to `/run/secrets/`.

Two SOPS modules:
- **`modules/homelab/sops.nix`** (`homelab.secrets.enable`): the host-key age identity for the homelab secrets. The Cloudflare API token and Tailscale authkey are declared by `acme.nix` and `tailscale.nix`: lenovo decrypts both, acer (edge.nix's ACME) the token. The OTLP token is declared by `native-otel-relay.nix` on `nativeOtel` hosts.
- **`modules/core/sops.nix`** (`sam.hostSecrets.enable`): per-machine operator credentials (Claude Code OAuth token on `devTools` hosts and hosts with a claude worker instance, Pi gateway key on `pi` hosts, nix access token) on lenovo, black-pi and the runtime-host role (acer-swift, msi-ms7758, asus-b460m); not naked-pi. Uses `mkDefault` for age config to avoid conflicts with the homelab module.

Secret scopes in `secrets/.sops.yaml`:

| Path pattern | Recipients | Purpose |
|--------------|-----------|---------|
| `homelab/nix-signing-key.yaml` | Personal + lenovo | deploy-rs closure-signing private key (workers trust the public half) |
| `homelab/wifi.yaml` | Personal + lenovo, acer-swift, acer `lukas`, black-pi, naked-pi (msi is wired) | Home Wi-Fi PSK |
| `homelab/open-webui.yaml` | Personal + acer-swift | open-webui's gateway and session keys |
| `homelab/llm-gateway.yaml` | Personal + acer-swift | llm-gateway's provider and project keys |
| `homelab/authentik.yaml` | Personal + acer-swift | Authentik's secret key and the Grafana OIDC pair its blueprint reads |
| `homelab/exec-pool-runner.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m | The `exec_pool_runner` role's scram password: acer sets it, msi's, asus's and lenovo's runners log in with it |
| `homelab/grafana.yaml` | Personal + black-pi | Grafana's admin, OIDC client and secret key |
| `homelab/cloudflare.yaml` | Personal + lenovo, acer-swift, acer `lukas` | ACME DNS token (lenovo, and acer's Caddy) |
| `homelab/tailscale.yaml` | Personal + lenovo, acer `lukas` | Tailscale authkey |
| `homelab/*.yaml` | Personal + lenovo, acer-swift, acer `lukas`, msi-ms7758, asus-b460m, black-pi | GitHub access token |
| `claude/llm-cloud.yaml` | Personal | factum `dev/cloud-env.sh` cloud keys. Pi holds no provider key (llm-gateway), see `docs/pi.md` |
| `claude/oauth.yaml` | Personal + lenovo, acer-swift, acer `lukas`, msi-ms7758, asus-b460m | Claude OAuth token |
| `claude/native-otlp-auth.yaml` | Personal + lenovo, acer-swift, msi-ms7758, asus-b460m | OTLP auth |
| `claude/coordinator-login.yaml` | Personal | the coordinator agent's own Authentik login for checks; no host reads it |
| `claude/llm-gateway-pi-lane.yaml` | Personal + asus-b460m | the asus Pi lane's llm-gateway key (`pi-lane` in `homelab/llm-gateway.yaml`'s project keys) |
| `claude/*.yaml` | Personal + lenovo, acer-swift, acer `lukas` | Pi's gateway key |

Every acer-swift recipient except `native-otlp-auth.yaml`, `open-webui.yaml`, `llm-gateway.yaml`, `authentik.yaml` and `exec-pool-runner.yaml` also includes acer's own `lukas` user
key. A fleet host is a recipient only of files it declares a secret from (`nixos:known-hosts-test`); trimming a
recipient revokes nothing already in git history, only rotating the secret does.

The `CLAUDE_CODE_OAUTH_TOKEN` is decrypted to `/run/secrets/claude_oauth_token` and exported in fish shell init via `modules/programs/cli/claude-code/mcp.nix`.

### Claude Code

Configuration lives in `modules/programs/cli/claude-code/`:

| File | Scope | Purpose |
|------|-------|---------|
| `mcp.nix` | All `devTools` hosts (shared HM module) | Settings, plugins, MCP servers, shebang fixes, SOPS token sourcing |
| `default.nix` | All `devTools` hosts (shared HM module) | Tool-permissions block, `programs.fish.enable` |
| `skills.nix` | All `devTools` hosts (shared HM module) | Symlinks skills and agents from the `skills` flake input; an agent's `agents/...` paths point at that input in the store (`role-adapters` check) |

**Plugin configuration** (`mcp.nix`): Declares `enabledPlugins` (superpowers, rust-analyzer-lsp, frontend-design, ralph-loop) and MCP servers (playwright/chromium) in `programs.claude-code.settings`.

**Personal skills and agents** are managed via the [`sammasak/skills`](https://github.com/sammasak/skills) repo, added as a non-flake input (`flake = false`). The `skills.nix` module auto-discovers all directories in `skills/` and `.md` files in `agents/` from that input and creates Home Manager symlinks:

- `skills/<name>/SKILL.md` → `~/.claude/skills/<name>/SKILL.md`
- `agents/<name>.md` → `~/.claude/agents/<name>.md` (role adapters included: plain subagents whose prompt states the one allowed command form; Claude Code's permission prompt is the gate, see `docs/herdr.md` and the skills repo `docs/operator-runbook.md`)
- The coordinator adapter only on the coordinator host (the one with `sam.herdr.machines`, lenovo), which also declares Codex's `[agents.coordinator] config_file` in `~/.codex/config.toml` as the skills input's `agents/coordinator/codex.toml` (never a symlink under `~/.codex/agents`: Codex opens it with O_NOFOLLOW); operation in `docs/rollout-coordinator.md`


**Update workflow**:
```bash
# In ~/claude-code-skills: add/edit skills or agents, push to GitHub
# In ~/nixos-config:
nix flake update skills
just switch
```

**Bulk reader** (`sam.claude.bulkReader`, off by default): registers the skills input's shunt hooks, a `Read`
PreToolUse entry (`shunt-check-read.sh`) and `shunt-check-bash-read.sh` appended to the `Bash` list after the
existing hooks. A whole-file read estimated over 8000 tokens (`minTokens`, null = the skills default; source code and
instruction files are never redirected) is redirected once to
the skills repo's `scripts/bulk-read.sh` (bulk-reader skill), which summarises it with headless `claude -p` on `model` (null =
haiku) under the session's own auth. `spillOutput` (default on with `enable`) adds a `Bash` PostToolUse entry
(`shunt-spill-output.sh`): a successful command output over 12000 chars is saved under `~/.cache/claude-spill/` and
the session gets the path with a head and tail excerpt; failed commands are untouched. With a skills pin that lacks the hooks it registers nothing.
- Host: `sam.claude.bulkReader.enable = true;` in `hosts/<host>/configuration.nix`.
- Environments: a guest does not inherit its host's value; the host adds a guest module, e.g. for one instance
  `services.devEnvironments.guestModules = [ ({ devEnvironment, ... }: { sam.claude.bulkReader.enable = devEnvironment.name == "canary"; }) ];`
- Rollback: set it false and switch, or `SHUNT_DISABLE=1` in the environment Claude starts from (no rebuild).
- On now: lenovo and acer's pool slot pool1; acer's host and its other slots are the off side. `homelab.shuntMetrics` labels every
  series `shunt="on|off"` (and `worker` for a guest) from this option, so on and off compare; ShuntSilent guards the on side.
- Running sessions keep the hooks they started with: settings are read at session start, so restart a session to
  pick up a change. `notifyHookGeneration` pings ntfy only when the skills store path changes (a pin bump), not
  when this option flips.

**Auto-compaction** (`sam.claude.autoCompactWindow`, null by default): sets Claude Code's `autoCompactWindow`; a guest
sets it through a guest module like the bulk reader. No slot sets it today: 300000 was tried on acer's pool slot pool2
and rejected by #626's rule (PR 875). `homelab.shuntMetrics` writes `claude_auto_compact_window_info{worker,variant,shunt}`,
each slot's runner records its arm with every turn (`EXEC_POOL_ARM`), so the pool's usage series carry `variant` and `shunt`, and
`modules/homelab/monitoring/rules/exec-pool.yaml` records them per arm for the Agent harnesses table and
ExecPoolCompactionWindowCostlier (#626), which stays quiet until a slot sets a window again.

### Codex

Configuration lives in `modules/programs/cli/codex/`:

| File | Scope | Purpose |
|------|-------|---------|
| `default.nix` | All `devTools` hosts (shared HM module) | Codex config, hooks, shared skill links, activation-time skill sync |
| `context-hook.sh` | All `devTools` hosts | Injects workspace routing hints for `~/knowledge`, workflows, and `skills` |
| `validate-bash.sh` | All `devTools` hosts | Blocks force pushes and other unsafe bash patterns |
| `sync-codex-skills.sh` | All `devTools` hosts | Regenerates Codex-local workflow skill wrappers after each activation |
| `workspace-routing/` | All `devTools` hosts | Base Codex skill for ICM workspace routing |

**Skill delivery model**:
- `~/.agents/skills/` holds the shared portable subset from the `skills` flake input
- `~/.codex/skills/` mirrors that portable subset for compatibility
- `sync-codex-skills.sh` then overlays Codex-local wrappers for canonical workspace workflows from `~/knowledge/workflows/*/CONTEXT.md`

The overlay is regenerated automatically by Home Manager activation on every rebuild. No manual Codex skill sync step is required after `nixos-rebuild switch`.

**Pi lane on asus** (#1209, not live yet): an `agent:pi-ready` issue is implemented first by a Pi agent in an
asus-b460m pool slot (`pi-ticket run --on pool`, Mon-Fri 08:30-21:00, asus never woken, sharing Paddock at batch
priority) and escalates to Claude or Codex on a 429, two failed checks or `invalid`; see `docs/pi.md#pool-lane-on-asus`.

### Tailscale Remote Access

`modules/homelab/tailscale.nix`: lenovo is the
subnet-router for the LAN; acer runs **no client** (owner decision
2026-08-26 — remote access rides lenovo, and lenovo-death needs physical
recovery anyway). Features, DNS flow, and auth-state handling:
`~/knowledge/homelab/runbooks/tailscale-operations.md`.

The one gotcha worth carrying here: a dead tailnet can hold deploys hostage
(the wanted unit is *started* by every switch); recovery steps are in the
runbook above — never rotate the authkey while an auth URL is pending.

### Key Inputs

See `flake.nix`. factum, nix-audit, llm-gateway and herman are pinned by `?rev=` in their URL, so `nix flake update`
does not move them: edit the rev.

## Comment Ban

New code carries no comments. `platform.commentBan` (devenv-platform's comment-ban module) counts the comment lines
of every tracked code file (Nix, Python, shell, Rust, JavaScript, YAML, TOML, jq; a `#` inside a Nix `''` string is
not one) and fails when a file holds more than its entry in `comment-ban-baseline.json` (a file with no entry, a new
one included, holds zero), or when an entry or the total rises over the merge base with origin/main. Text a tool
reads is not a comment: shebangs, lint and type directives, Python docstrings on public API, Nix option descriptions.
The pre-commit hook `comment-ban` checks the staged files against HEAD; `nixos:lint-comments` (in `nixos:qa` and the
push's fast set) runs `platform:comment-ban` against the merge base. Deleting comments, lower the baseline with
`devenv tasks run platform:comment-ban:baseline` (it never raises or adds an entry) and commit it;
`devenv tasks run platform:comment-ban:estimate` prints the counts per file and language.

What a comment would have said goes elsewhere: a decision to an ADR in `docs/adr/` (`NNNN-title`, Markdown), a hack or
workaround to an issue labelled `comment-excuse`, the history to the commit message. `nixos:lint-pointers` fails a
repo path in a `.nix` file, a doc or a `.sh`/`.py` comment that names no tracked file (paths in other repositories go
in `scripts/path-pointers.allow`, with their reason). `nixos:lint-nix-ratchet` (`scripts/lint_ratchet.py nix`) holds
each changed `.nix` file's statix and deadnix findings to its text at the merge base; a new file holds none.
`nixos:lint-glue-ratchet` (`lint_ratchet.py glue`) does the same for glue: `python` statements (ast) and `shell`
commands (shlex: a line plus each `;`, `&&`, `||`) in every `.py` and `.sh` file, and any other with a `sh`, `bash`
or `python` shebang, wherever it moves, and in `.nix` files
(`nix-instantiate --parse`, strings stripped) the `writeShellScript` and `writeShellApplication` names and `Exec*`
values running `sh -c` or `bash -c`. Tests (test-*, test_*, tests/) are counted apart and not held, except one renamed
from a non-test, and one new or grown in a diff where held glue of its language shrank (a move into a test; its exception's category is `python-test` or `shell-test`); a held
file renamed to a name it no longer reads fails; totals split by top-level directory (`scripts/`
build tooling, `pkgs/` and `modules/` application code). An exception is a tab-separated `scripts/glue-ratchet.allow`
line: path, category, ceiling, `#issue` or a `docs/adr/` file, retirement condition (malformed: exit 2); its ceiling
must equal the file's count and sit above the count at the merge base, so it ratchets down with the file.
The allow file is read from the PR itself, not from main: a PR can raise its own ceiling, so review must read its diff.
Limits: a quoted body (`eval '...'`) is one command, a writer counts once per name, not per call; the pre-commit hook
sees an extensionless script only when it is executable (the gate reads every one).

`just parity [BASE]` evaluates every host's toplevel drvPath and deploy-rs node
(as JSON, profile paths as drvPaths), plus `deploy` minus `nodes`, at BASE (default the merge base with
origin/main) and in the working tree (tracked files incl. uncommitted edits, not
untracked ones), one evaluation at a time. Hosts and nodes are the union of
`nixosConfigurations` and `deploy.nodes` names on both sides; one on one side only
is reported ADDED or REMOVED without being evaluated. It exits non-zero if anything
moved, was added or removed, or any evaluation failed; a host with no node on
either side is only reported.

## Conventions

- **Namespace boundary**: `homelab.*` is a homelab service capability, mostly
  turned on by a role (dns, acme, ntfy, tailscale, the rebuild trigger);
  `sam.*` is host identity and personal-machine concern (profile, desktop,
  thermal, hostSecrets). When both scopes need the same noun, the leaf
  states its scope — `homelab.secrets` (homelab services) vs `sam.hostSecrets` (machine)
  — because an option path is usually read without its module.
- **No specialArgs**: Host data flows through `sam.profile` typed options, not `specialArgs` pass-through.
- **Desktop is per-host, not a role**: Lenovo imports `modules/specialisations/desktop.nix` in its default boot; Acer imports it as an optional specialisation. Gate GUI config on `sam.desktop.enable`.
- **User identity**: `lib/users.nix` holds git config and SSH keys, referenced as `sam.userConfig`.
- **`git diff` is difftastic** for the Home Manager user (`diff.external`, `modules/programs/cli/git/default.nix`):
  its side-by-side output has no unified `+`/`-` lines, so pipe `git diff --no-ext-diff` into grep or a script.
- **Firewall**: the trusted LAN CIDR is `sam.fleet.lanCidr` (`192.168.10.0/24`). SSH is key-only, no root login.
  A port one host serves another is a `sam.fleet.listeners` entry (`modules/core/fleet.nix`: host, port, the calling
  hosts in `from`); `modules/core/network.nix` renders its rule and fails any host whose firewall opens, trusts or
  accepts anything that is neither such a rule nor a `sam.fleet.public` entry with its reason (an upstream
  `openFirewall` included). The serving module takes its port from its listener
  (`config.sam.fleet.listeners.<name>.port`), so a new listener is that one entry plus the module. A port for
  non-fleet LAN clients is a `lan` public entry plus the module's `sam.firewall.lanPorts`, which network.nix renders.
- **Unfree is opt-in**: `nixpkgs.config.allowUnfree` is `false`. Adding an unfree package means adding its name to `allowUnfreePredicate` in `core/system.nix` (antigravity-cli, claude-code, open-webui, unrar, and on asus the NVIDIA driver and the CUDA runtime ollama-cuda needs); otherwise eval fails and names it. Redistributable firmware is unaffected (separate nixpkgs knob).
- **Workers are not trusted-users**: `modules/roles/homelab-agent.nix` and `rf-lab.nix` set `sam.trustedNixUser.enable = false`, and `core/users.nix` then fails evaluation if any `trusted-users` entry (the user, `@` one of its groups, `*`) still trusts the login user. Deploys are push-from-lenovo; lenovo itself keeps `root` + `lukas` from `core/users.nix`.
- **stateVersion**: Set to `25.11` in `core/system.nix`.
- **Check reporting**: every session reply states the minutes of each check it ran and what any failure caught; an
  escape gets a row in goals.md's Check tuning section and a narrow check, not a longer gate.
  For test-owning changes, use `python3 scripts/pool_merge_check.py --runtime-plan PATH...` with changed paths
  from the session's starting commit to its exact candidate head (including renamed/deleted paths).
  It selects the existing execution-pool or post-deploy assertion where directly owned; it runs nothing.
  Empty output is not proof that other checks are unnecessary, and `legacy-qemu` is not an admission to boot.
  Prefer native nspawn for new service tests; keep legacy runtime assertions until equivalent native proof.
  For a selected check, record its exact attribute, admitted builder, result and elapsed on the session head;
  without capacity mark it owed/UNTESTED and name the owner/constraint. A drvPath or debug session is not PASS.
  No extra current-main merge check or change to the scheduled gate.

## Adding a New Host

- `hosts/<dir>/` (`configuration.nix` with its `sam.profile`, plus the hardware scan);
- an entry with its roles in `flake-modules/hosts.nix` (`hostDir` and
  `deploy.hostname` default to the entry name; `deploy.remoteBuild` is
  required, true unless lenovo can build it);
  its deploy-rs node follows from the entry;
- its pinned key in `hosts/<dir>/ssh_known_hosts` (read by `modules/core/ssh-known-hosts.nix`, which fails every
  host while a deploy node has none; `docs/ssh-host-keys.md`) and its sops
  recipient, both also in `scripts/test-ssh-known-hosts.py`;
- its rows in this file's deploy block and hostnames, `docs/architecture.md`, and for a runtime host
  `docs/nspawn-workers.md` (checked by the same test);
- a host with `sam.storeCache.enable` (runtime-host and lenovo): its key as `storeCacheKey` on its `modules/core/fleet.nix`
  entry, which derives its listener (admitting its callers, docs/adr/0085-store-cache-callers.md) and makes it a caller of the awake caches (asserted both ways);
- a runtime host: its `sam.herdr.machines` entry and `services.devEnvironments.jumpHosts` name on lenovo (asserted against
  this table, so adding or removing a runtime host without them fails lenovo's evaluation);
- its LAN address in `modules/core/fleet.nix` if another module reads it or it ships its journal (black-pi's Loki
  admits the fleet's addresses; asserted), and `sleeps = true` there if it
  may be powered off (the store caches skip it; `HostExpectedOff` covers it instead of `NodeChronicNotReady`);
  for a work-hours window also `power` there (MAC, NIC, wake and off times): lenovo wakes it and it powers
  itself off, arming Wake-on-LAN on that NIC (`modules/core/power-schedule.nix`, its `wol-<nic>` unit);
- optionally `sam.cliTools.*` (factum, nix-audit) in its `configuration.nix`;
- the hand-kept host lists in `docs/new-host.md` step 5 (`nixos:known-hosts-test` checks most; step 5 names the ones it does not).

`just parity` picks the host up on its own. Full procedure, including a Windows
dual boot: `docs/new-host.md`.

## Further Documentation

The vault (`~/knowledge`) owns concepts, runbooks, and ADRs for everything
this repo touches — route via `~/knowledge/CLAUDE.md`; start at `nix/` for
NixOS concepts and `homelab/` for runbooks and decisions (ADR-024 rebuild
trigger and ADR-025 kernel choice are referenced from code here).
