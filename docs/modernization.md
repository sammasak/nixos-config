# Modernization: inventory, grades and the PR plan

Tracker for #295 (charter: the owner's comment of 30 Nov 2026 on that issue). The same text is the issue body and
`docs/modernization.md`; each tracker PR updates both.

Facts as read at 1 Dec 2026 08:08 UTC (09:08 CET), main `61348304`: the PRs merged by then (up to #1072), the #295
comments posted by then (the last is 7289114257) and the deploy records in Loki by then are in; anything opened, merged,
posted or deployed later is not.

The inventory was read at main `411f422c` (30 Nov 2026). Method: six reviewer subagents, none of which wrote anything
in this repo or in this document, read one folder group each (core, roles and hardware; homelab services; monitoring;
programs, home and desktop; workers and rf-lab; hosts, flake-modules and lib) and graded each unit against five
criteria: correctness, readability, simplicity, reusability, maintainability. A row keeps their grade and deficiencies,
condensed, until a later review replaces them; the counts, the host evaluation times and the plan are this tracker's.
What each inventory reviewer read in full and what it only inferred is listed under "Coverage" at the end.

Grade scale: 9 or more means "approve unchanged". Host names are short: lenovo, acer, msi, asus, black-pi, naked-pi.
"all" means imported through `modules/roles/base.nix` or `flake-modules/nixos-configurations.nix`. CAREFUL marks
DNS/AdGuard on lenovo, secrets, firewall rules or stateful data.

## Count

Confirmed 4 (independent regrade at 9 or more with no criterion under 8), in closing 20, reviewed 31 of 181.

- Confirmed (DONE under "Unit to done"), none changed on main since its regrade: modules/homelab/monitoring/lib.nix
  (R9 and R11, 9/9/9/9/9 both), modules/core/kernel-hardening.nix (R10, 9/9/9/9/8; R12, 10/9/9/9/8),
  modules/homelab/monitoring/dashboards.nix (R11, 9/9/9/9/8, overall 9) and modules/core/resource-hygiene.nix (R12,
  10/9/9/9/8, overall 9). R12 also gave flake-modules/resource-hygiene-check.nix 9/9/9/9/8, overall 9, at main
  `aaa1c511`; PR 1054 (RH2-5) changed it after that, so the grade no longer grades its head and it is counted in
  closing until a regrade of its current head.
- In closing: a reviewed unit that a merged PR changed after its last independent review, so that review no longer
  grades its head and the regrade is owed: modules/programs/cli/claude-code/ (PRs 999, 1032),
  modules/workers/default.nix (PR 1032), hosts/asus-b460m/ (PRs 1032, 1053), flake-modules/shipping-check.nix (PR
  1016), modules/core/no-suspend.nix (PRs 1042, 1045, 1065), modules/roles/laptop.nix (PRs 1042, 1065),
  modules/homelab/edge.nix (PRs 1040, 1067, 1092), modules/homelab/open-webui.nix (PR 1069),
  modules/homelab/cluster-watchdog.nix (PR 1040), modules/homelab/authentik.nix (PR 1024),
  modules/homelab/monitoring/prometheus.nix (PRs 1043, 1092, 1134), flake-modules/resource-hygiene-check.nix (PR 1054),
  modules/roles/base.nix (PRs 1054, 1065), modules/homelab/llm-gateway.nix (PR 1069),
  modules/hardware/pi-sd-image.nix and modules/hardware/windows-dual-boot.nix (PR 1053), hosts/black-pi/ (PRs 1043,
  1053), hosts/msi-ms7758/ (PRs 1032, 1053, 1072), modules/homelab/monitoring/alloy-otlp.nix (PRs 1050, 1067) and
  modules/core/fleet.nix (PRs 1067, 1092). Read with `git log --first-parent <review sha>..61348304 -- <unit>`.
- Reviewed: units with an independent whole-unit review that states an overall grade; the latest grade, with its
  review: modules/programs/cli/claude-code/ 6 (comment 7273679238), modules/workers/default.nix 5 (7276135394),
  hosts/asus-b460m/ 5, provisional (7276227389), modules/desktop/common/scripts/ 4 (7276248950),
  flake-modules/shipping-check.nix 7 (7276426767); R1: modules/core/no-suspend.nix and modules/roles/laptop.nix 7 (one
  grade, as always-on.nix with the laptop modules), modules/homelab/nav-metrics.nix 7,
  modules/homelab/shunt-metrics.nix 6, modules/homelab/edge.nix 7, modules/homelab/open-webui.nix 7,
  modules/homelab/cluster-watchdog.nix 6, modules/homelab/authentik.nix 7; R7: modules/homelab/monitoring/prometheus.nix
  6; R11: modules/homelab/monitoring/dashboards.nix 9, modules/homelab/monitoring/lib.nix 9; R12:
  modules/core/resource-hygiene.nix 9, modules/core/kernel-hardening.nix 9, flake-modules/resource-hygiene-check.nix 9,
  modules/roles/base.nix 7; R3: modules/homelab/llm-gateway.nix 5; R4: modules/programs/cli/codex/ 5; R8:
  modules/core/agent-assertions.nix 5, modules/programs/cli/cli-tools/ 6, modules/hardware/pi-sd-image.nix 7,
  modules/hardware/windows-dual-boot.nix 7, hosts/black-pi/ 6, hosts/msi-ms7758/ 6; modules/workers/core.nix 5
  (comment 7280633002); modules/homelab/monitoring/alloy-otlp.nix 6 (comment 7283435861); modules/core/fleet.nix 6
  (comment 7289114257). R8 also graded agent-options.nix 6 before PR 1032 deleted it; it is not counted.

The reviews named here, all on #295: R1 is four comments, 7279160754 at main `95f48506` with its OVERALL addendum
7279187527 (the files unchanged at `62c842cf`), and 7279335155 and 7279360923 at `62c842cf`; R7 is 7280320742 at
`ffd26bdd`; R3 7280400045 and R4 7280522217 at `1643293b`; R8 7282995720 at `7d7ef2ef`; R9 7283566636 and R10
7283755112 at `36be6333`; R11 7286604129 at `852ef88a` (dashboards.nix and lib.nix); R12 7286743039 at `aaa1c511`
(resource-hygiene.nix, kernel-hardening.nix, resource-hygiene-check.nix and base.nix, 7 as one whole). The
workers/core.nix, alloy-otlp and fleet.nix (7289114257, `dc758f16`) reviews and the backup and rotation inventory
(7283324255, `36be6333`) are named by their comments.

Summary: 181 units: the 178 of the last count, minus the two PR 1068 deleted (the app-manifest
check and library), plus five new ones (modules/core/hang-watchdog.nix, modules/homelab/alloy.nix,
modules/homelab/sqlite-backup.nix, flake-modules/rf-lab-boundary-check.nix and flake-modules/sqlite-backup-check.nix).
174 graded (flake-modules/x86-check.nix has per-criterion grades only; failure-pages.nix and the five new units have no
review yet); mean 6.8. Grades: 4 (1 unit), 5 (20), 6 (49), 7 (62), 8 (31), 9 (11: the four confirmed;
flake-modules/resource-hygiene-check.nix from R12, in closing; modules/roles/homelab-agent.nix from PR 1029's reviewer,
provisional; five from the inventory: flake-modules/systems.nix, flake-modules/templates.nix,
flake-modules/flake-parts-modules.nix, modules/programs/cli/tui, modules/programs/gui/viewers). Lowest: modules/desktop/common/scripts/ (4).

Comment lines (tracked .nix and .py files), 30 Nov 2026 at main `9e422031`: 3094 (2353 in .nix, 741 in .py), from
brief 292's "Enforcement baseline totals" comment on #295. "The enforcement PR" below is PR 1008, brief 292's PR (not
GitHub #292), merged 30 Nov 2026.

statix and deadnix findings, 30 Nov 2026 at main `9e422031`: statix 112 in 65 files, deadnix 2 in 2 files, from the
same comment.

## Unit to done

1. Review: a read-only whole-unit review of the unit on main, by a reviewer that did not review the PR that last
   touched it and wrote nothing in the unit. It grades the five criteria under the rubric below, states an explicit
   overall, and lists the remaining deficiencies with the plan rows that close them. It is posted on #295, headed with
   the unit and the main sha.
2. Rows: the next tracker update turns every deficiency into a plan row or adds it to one. A reviewer's id that clashes
   with an existing row gets a prefix (B-, C-, LG- for llm-gateway, CX- for codex, R8- for R8's U ids, RH- for R10's,
   RH2- for R12's).
3. Closing: PRs close the rows at the #295 bar.
4. Regrade: once the unit's rows have merged, an independent reviewer (as in 1) regrades it on main. The unit is DONE
   only when that regrade states an overall of 9 or more with no criterion under 8; otherwise its deficiencies go back
   to 2.

The instrument fix (the owner's rubric of 30 Nov, 15:45 CET): a PR's reviewer grades the diff only, never the whole
unit; each grade names the rubric anchor (docs/review-rubric.md's caps) it applies; and only the independent regrade decides a
unit's grade and its DONE. The whole-unit grades PR reviewers gave before the fix (PRs 999, 1000, 1002, 1014, 1016,
1017, 1020, 1021, 1022, 1029) are provisional and never count: R7, R8 and R10 put units at 5 to 8 that those
reviewers had given 9. The grade column holds a unit's latest independent grade where one exists, and otherwise its
latest provisional or inventory grade.

### Review rubric: caps

The shared rubric caps a criterion when the unit has a listed defect; a reviewer may grade lower, never higher. Its
text, with the caps as the reviews of 30 Nov applied them, is [docs/review-rubric.md](review-rubric.md), which each
reviewer reads.

R3, R4, R7 and R8 state the overall as the lowest criterion, R9 and R10 mostly so; R1 and the workers/core.nix review
state one above it or more (always-on.nix: lowest 6, overall 7; edge.nix and open-webui.nix: lowest 5, overall 7;
workers/core.nix: lowest 4, overall 5). The DONE rule takes the stated overall as written and also needs every criterion at 8 or more.

## Owner rules for closing PRs

- 15:00 CET, data and migrations: we are the only users. State is not deleted for no reason; a closing PR builds no
  migration machinery, no import shims or option aliases and no data guards, and removes an existing shim or alias
  when it touches one. PR 1032 removed `sam.workers.*`'s five `mkAliasOptionModule` entries and the agent-options.nix
  shim; the ntfy closing PR (NT-1) removed modules/homelab/ntfy.nix's `mkRemovedOptionModule` for `homelab.ntfy.port`.
  Left: the migration module modules/homelab/exec-pool-legacy-sessions.nix (B8). The backup and rotation inventory counts 3 of
  18 rows at risk (exec-pool, open-webui and llm-gateway backups): PR 1069 (W1, B5, LG-1) closes the open-webui and
  llm-gateway ones with one restore-checked backup that refuses a copy under half the newest kept copy's rows
  (since SB-1 and SB-2 of #295, the largest kept archive's rows and files, docs/adr/0045-sqlite-backup-floor.md);
  exec-pool's is left. K1 merged as PR 1024.
- 15:45 CET, the instrument fix above.

Boundary (docs/boundary.md, PRs 1023 and 1031): nixos-config holds configuration and does not develop apps or tools.
Its four classes at its read time (main `5955a92f`): class 1, configuration, 6 units; class 2, checks of this repo, 13;
class 3, host glue under about 150 lines, 29; class 4, tools and apps that move to their own repository, 14. No move has
started: plan A (heavy-lock into sammasak/agent-runtime) is parked on issue #1039, a needs-owner gate, because pool
slots cannot fetch, push or call the API on that repository.

## Host measures

Read at main `61348304`. Lines: every file under `hosts/<dir>/` (`wc -l`); mkForce: `lib.mkForce` in code, comments
excluded; raw: raw configuration lines outside this repo's options, the one definition from this update on. Counted in
the host's `configuration.nix` (and msi's `exec-pool.nix`; the hardware scan is not counted): every non-blank,
non-comment line of a top-level `let` binding or of a binding whose attribute path is none of `imports`,
`specialisation`, `sam.*`, `homelab.*` and `services.devEnvironments.*`. Lines inside a `''` string, from its first
content line to the line that closes it, are not counted; the line that opens it is. The earlier raw column counted
only `''` string lines, so its figures do not compare with these.

| host | lines | mkForce | raw |
|---|---|---|---|
| lenovo | 260 | 0 | 37 |
| acer | 217 | 0 | 41 |
| msi | 130 | 0 | 13 |
| asus | 379 | 2 | 140 |
| black-pi | 51 | 0 | 0 |
| naked-pi | 52 | 2 | 8 |

## 1. Inventory

Columns: lines (`wc -l`, whole unit with its data files), responsibility, hosts, custom options declared (option
leaves), grade /10, top deficiencies (at most three; a row with a whole-unit review lists that review's items, numbered,
and names its plan rows).

### modules/core

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/core/agent-assertions.nix | 66 | surface pin of the sam.herdr, sam.claude and sam.cliTools options | all, guests | 0 | 5 | R8 (comment 7282995720, main 7d7ef2ef): 7/7/5/7/5, overall 5; not done. PR 1021's reviewer had given 9 (provisional). (1) :12-37 types and defaults copied by hand from three options files, and :55 compares `type.description` strings, so a nixpkgs rewording fails every host (R8-U4); (2) the header says every leaf, but `herdr.machines` is pinned only as `listOf (submodule {})` (R8-U5); (3) the name does not say it is a pin (R8-U6). All three are row D24 |
| agent-options.nix (deleted by PR 1032) | 8 | imported the herdr, claude-code and cli-tools options files | all, guests | 0 | gone | R8: 9/7/6/9/7, overall 6, at main 7d7ef2ef; PR 1032 deleted the shim (D23, R8-U1 to R8-U3), and modules/roles/base.nix and modules/workers/default.nix import the three options files. Not counted as a unit |
| modules/core/automation.nix | 113 | nix gc/optimise, HM backup cleanup, autoUpgrade ban | all | 0 | 7 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/7/6/6/7. Gone: the `nix.gc` values others forced; the GC and optimise calendars now derive from the host's fleet power window at mkDefault, so msi's `nix.gc.dates` and `nix.optimise.dates` mkForce are gone (PR 1053, R8-U20, A21). Left: scheduled `nix.optimise` and the copied nice/IO block (A7); three concerns with no enable, and `home-manager.users.${username}` read unconditionally (A17, after which its two remaining concerns need no enable to reach 9: the review gave resource-hygiene.nix 9 with the same gap) |
| modules/core/boot.nix | 45 | bootloader, kernel, binfmt | all | 0 | 7 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/8/7/7/7. Gone: `systemd-boot.enable` is now mkDefault; one `generations = 4` sets the limit for systemd-boot, GRUB and generic-extlinux-compatible (PR 1053, A15). Left: hand-written appimage binfmt (A7); long `efi.*` comments (A14); kernel, filesystems, binfmt and loader in one file (A16) |
| modules/core/fleet.nix | 662 | read-only fleet LAN facts and schema | all | about 54 (the review's count) | 6 | In closing: fleet.nix review (comment 7289114257, main dc758f16): 7/7/6/7/6, overall 6; not done; PR 1067 (`otlpPort`) changed it since. (1) about 375 lines of data inline, its text regex-parsed by a lint (FL-D1, in flight (PR 1132): the lint deleted, its scan reads the probe's evaluated pairs, the data stays a typed Nix declaration); (2) storeCaches and port 5000 also in store-cache.nix (FL-D2, which is A5, in flight (PR 1132)); (3) the store-cache listeners admit hosts that never call them (FL-D3); (4) the Sunshine ports also derived in gaming.nix (FL-D4, in flight (PR 1132)); (5) `loki` and `edgeMetrics` declared twice (FL-D5, done PR 1088); (6) `lanCidr`, `deployer` and `edge` plain str (FL-D6, done PR 1088); (7) the SSH port 22 a literal (FL-D7); (8) ticket, restating and status comments (FL-D8); (9) no `defaultText`, the `public` shape checked elsewhere (FL-D9); (10) stale docs (FL-D10, this update) |
| modules/core/fonts.nix | 42 | desktop fonts and fontconfig | desktop boots (lenovo, acer spec, msi/asus gaming spec, inferred) | 0 | 6 | Duplicates Stylix fonts in themes/Catppuccin, with a different monospace; desktop-only config in core |
| modules/core/memory-budget.nix | 148 | memory caps and summed-budget assertion | all; active on lenovo only | 6 | 7 | Only lenovo sets `sam.memory.ram`, while runtime-host.nix sets nix-daemon MemoryMax directly; hand-rolled size parser cannot read `infinity` or `%` |
| modules/core/network.nix | 203 | hostname, NM, firewall rendering (`sam.firewall.lanPorts` included) and audit | all | 2 | 6 | CAREFUL firewall. Audit regex-parses rendered extraCommands (:47-57); comment at :104 will go stale; SSH port written in services.nix, fleet.nix and here |
| modules/core/hang-watchdog.nix | 15 | `sam.hangWatchdog`: the hardware watchdog, 2min at runtime and 5min across a reboot (PR 1045; its own file since PR 1065) | lenovo, acer, msi, asus (enabled by homelab-server, runtime-host) | 1 | n/r | No whole-unit review yet; not counted in the graded units. scripts/test-power-roles.py checks its values per host (WD-2) |
| modules/core/no-suspend.nix | 114 | `sam.noSuspend`: sleep.conf refuses suspend and hibernation (and so hybrid sleep and suspend-then-hibernate); asserts nothing defined outside nixpkgs hangs off a sleep target (the wantedBy, requiredBy or upheldBy of a unit of any kind, mounts included, a sleep target's wants, requires or upholds, a system-sleep script, `powerManagement.resumeCommands`) | lenovo, acer, msi, asus, black-pi (enabled by homelab-server, homelab-agent, runtime-host) | 1 | 7 | In closing (PRs 1042, 1045, 1065). Renamed from always-on.nix (U2). U6 (PR 1065): an enable option imported from base, `systemd.sleep.settings.Sleep.Allow*` instead of masked targets, the restated logind defaults and the lid lines gone, an assertion and scripts/test-power-roles.py; the hang watchdog moved to its own file. Left: `systemd.packages` [Install] sections are not read (NixOS does not link them); the lid on lenovo and acer is checked only after deploy. Awaiting the whole-unit regrade |
| modules/core/packages.nix | 89 | system package set, and the `documentation` switches (from resource-hygiene.nix, PR 1049) | all | 0 | 6 | Lists split around `just` only to keep drvPaths; `git` duplicates `programs.git.enable`; about 15 desktop tools gated here, not in modules/desktop |
| modules/core/power-schedule.nix | 173 | Wake-on-LAN waker, poweroff, night throttle | all; active lenovo, msi, asus, acer | 3 | 7 | Custom `wol-<nic>` unit beside upstream `networking.interfaces.<if>.wakeOnLan` it also sets; unit prefix re-derived in gaming.nix:80; three behaviours in one file |
| modules/core/resource-hygiene.nix | 15 | zram, journald, oomd | all | 0 | 9 | DONE, confirmed: R12 (comment 7286743039, main aaa1c511): 10/9/9/9/8, overall 9, no criterion under 8 (R10 had 8). Gone (PR 1049): `MaxRetentionSec` at mkDefault (RH-5), and the `documentation` block, now in modules/core/packages.nix. Left: none past this row (RH2-2) |
| modules/core/kernel-hardening.nix | 8 | dmesg_restrict, ptrace_scope (kptr_restrict is upstream's) | all | 0 | 9 | DONE, confirmed: R10 (comment 7283755112, main 36be6333): 9/9/9/9/8, overall 9; R12 (comment 7286743039, main aaa1c511): 10/9/9/9/8, overall 9; new in PR 1030. Left: none past this row (RH2-2) |
| modules/core/services.nix | 61 | sshd hardening plus desktop services | all | 0 | 6 | Desktop services (pipewire, blueman, gvfs) in core behind `sam.desktop.enable`; `ports = [ 22 ]` and `PubkeyAuthentication` restate defaults |
| modules/core/sops.nix | 64 | per-machine operator secrets | all; enabled lenovo, black-pi, acer, msi, asus | 1 | 8 | CAREFUL secrets. Reads `services.devEnvironments` without importing modules/workers |
| modules/core/ssh-known-hosts.nix | 73 | pinned host keys, StrictHostKeyChecking | all, guests | 0 | 7 | A NixOS module imports flake-modules/hosts.nix (:16), a layering inversion; regex parsing of known_hosts; fragile mkOrder/mkAfter on `extraConfig` |
| modules/core/store-cache.nix | 86 | harmonia cache and LAN substituters | all; enabled lenovo, acer, msi, asus | 1 | 8 | A5 in flight (PR 1132): the keys are `sam.fleet.hosts.<h>.storeCacheKey` and the port and URL its `store-cache-<h>` listener's; the enable is asserted against the key. Left: the listeners admit hosts that never call them (FL-D3) |
| modules/core/store-upload.nix | 277 | post-build-hook upload queue to acer | all; active msi, asus, acer | 0 | 5 | No enable, `receiver = "acer-swift"` hard-coded; about 200 lines of inline bash; writes /run/node-exporter-textfile and reads knownHosts without importing either |
| modules/core/system.nix | 207 | profile/desktop schema, locale, nix, unfree | all | 12 | 6 | Core schema options share a file with locale and nix settings; nix-ld X/GTK libs and gnupg agent on headless Pis |
| modules/core/systemd-verify.nix | 165 | build-time systemd-analyze verify | all | 0 | 7 | About 130 lines of shell in two heredocs belong in scripts/ with a test; fixture setup repeated (:58-97) |
| modules/core/users.nix | 108 | primary user, HM base, shadowed-unit activation | all | 0 | 8 | Whole-unit review on PR 1029's head 201cbf6c (comment 7281533847): overall 8. Gone (A2): the role mkForce on `trusted-users`, now `sam.trustedNixUser.enable` with an assertion. Left: dconf, BROWSER, TERMINAL, video/audio groups on headless hosts |
| modules/core/wifi.nix | 41 | home Wi-Fi profile from sops | lenovo, acer, black-pi, naked-pi | 0 | 8 | CAREFUL secrets. Active on import while homelab-agent.nix probes `profiles ? home-wifi`; runbook text in the header |
| modules/core/work-locks.nix | 24 | /run/work-locks shared with guests | all (via modules/workers/default.nix, which sets it as `services.devEnvironments.sharedLocks`) | 0 | 8 | A core module imported from modules/workers, not base; path repeated in workers/default.nix, workers/execution-pool.nix and pkgs/heavy-lock |

### modules/roles, specialisations, themes, hardware, embedded

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/roles/base.nix | 29 | common role: core, no-suspend.nix, hang-watchdog.nix, thermal.nix and the native-otel relay | all | 0 | 7 | In closing: R12 (comment 7286743039, main aaa1c511): 9/9/8/7/8, overall 7 (R10 had 6); PRs 1054 and 1065 changed it since. Gone: the rf-lab boundary regex, the `options.sam ? rfLab` probe and the `(#42)` message (PR 1049, RH-1, RH-4); the theme's forced Stylix (PR 1054, RH2-1) and deploy-target.nix under homelab/ (PR 1054, RH2-4). Left: four roles import base.nix again (RH2-3). Since PR 1065 it also imports no-suspend.nix, hang-watchdog.nix and thermal.nix, which declare `sam.noSuspend`, `sam.hangWatchdog` and `sam.thermal` off on every host |
| modules/roles/embedded.nix | 8 | ESP32 dev role | naked-pi | 0 | 8 | Header describes modules/embedded, not the role; re-imports base.nix (RH2-3) |
| modules/roles/homelab-agent.nix | 18 | worker hardening | acer, msi, asus, black-pi | 0 | 9 | Whole-unit review on PR 1029's head 201cbf6c (comment 7281533847): overall 9. Gone (A2): the ModemManager and `trusted-users` mkForce. Left: `autoconnect-retries` depends on wifi.nix without importing it; re-imports base.nix (RH2-3) |
| modules/roles/homelab-server.nix | 30 | lenovo control-plane services, watchdog | lenovo | 0 | 7 | Statix clean; two comment lines, the rebuild trigger's trust choice and its ADR-024 pointer; it sets `sam.noSuspend` and `sam.hangWatchdog` (modules/core/hang-watchdog.nix), whose values scripts/test-power-roles.py checks per host; re-imports base.nix (RH2-3) |
| modules/roles/laptop.nix | 12 | laptop power and tray; imports wifi.nix and turns on sam.thermal | lenovo, acer | 0 | 7 | In closing (PRs 1042, 1065). A4 folded the laptop core module into it. U1 and U5 (PR 1065): the dead touchpad block and `hardware.acpilight` gone; scripts/test-power-roles.py checks its daemons, Wi-Fi profile, tray gate and fan control. Awaiting the whole-unit regrade |
| modules/roles/rf-lab.nix | 73 | 1 GiB Pi appliance constraints | naked-pi | 0 | 8 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/8/7/6/7. Gone: the journald mkForce, and (A2; PR 1029's review at head 201cbf6c, comment 7281533847: overall 8) the ModemManager and `trusted-users` mkForce; the base.nix import (PR 1049, RH-1); the Stylix mkForce (PR 1054, RH2-1); `min-free`, `max-jobs` and journald, now Pi defaults in pi-sd-image.nix (PR 1053, R8-U10). Left: the "SE" regdom inside the modprobe text and the heavy-tool assertion matching names by regex (A20) |
| modules/roles/runtime-host.nix | 88 | headless nspawn worker host | acer, msi, asus | 0 | 7 | Gone: the Stylix mkForce (PR 1054, RH2-1). Left: imports base.nix again (RH2-3); nix-daemon caps bypass sam.memory; RFC1918 list not from sam.fleet |
| modules/specialisations/desktop.nix | 14 | desktop session plus imports | lenovo (default), acer (spec), msi/asus via gaming | 0 | 7 | `services.xserver.enable` for "some GUI apps" is the wrong tool on niri (Xwayland suffices) |
| modules/specialisations/gaming.nix | 127 | gaming boot entry, Sunshine | msi, asus | 1 | 7 | Reads `homelab.ollama.gpuPowerLimit` and `sam.powerSchedule` without importing them; duplicated timer-name logic; Sunshine ports listed again in fleet.nix |
| modules/themes/Catppuccin | 62 | Stylix theme, fonts, cursor | all import; effective on desktop boots | 0 | 6 | Gone: the unconditional `stylix.enable`, now `sam.desktop.enable`, so black-pi leaves Stylix (PR 1054, RH2-1, A8 in part). Left: fonts duplicate core/fonts.nix; capitalised folder name |
| modules/hardware/disko-single-ext4.nix | 37 | dormant disko layout | lenovo, acer | 0 | 7 | A function of a device path, not a module with an option; `enableConfig = false`, nothing checks it against the hardware scan |
| modules/hardware/pi-sd-image.nix | 69 | `sam.hardware.piSdImage`: Pi SD boot, filesystems, root lock, the Pi nix and journald defaults | black-pi, naked-pi | 1 | 7 | In closing: R8 (comment 7282995720, main 7d7ef2ef): 8/8/8/7/7, overall 7; PR 1053 changed it since (PR 1022's reviewer had given 9, provisional). Gone (PR 1022, A18 in part): `min-free` and `max-jobs` as defaults. Gone (PR 1053): (1) one set of Pi defaults (`min-free`, `max-free`, `max-jobs`, `cores`, GC and journald) at mkDefault, and black-pi keeps 4 extlinux generations from modules/core/boot.nix's `generations` (R8-U10, R8-U19); (2) `cut` by store path (R8-U11); (3) `hardware.enableRedistributableFirmware` instead of the `not-detected.nix` import (R8-U12); (4) an enable option the hosts set (R8-U13); (5) scripts/test-pi-sd-image.py (R8-U14). Left: none named; the regrade decides |
| modules/hardware/thermal.nix | 120 | thermald/thinkfan, EPP | lenovo, acer (`sam.thermal.enable`, set by the laptop role) | 3 | 6 | Awaiting the whole-unit regrade. U3 (PR 1065): its sleep-target hooks gone, no-suspend.nix asserts none comes back, and thermal.nix asserts its EPP setting only on a host with `sam.noSuspend`; an enable option imported from base; scripts/test-power-roles.py checks thinkfan, thermald and cpu-power-tuning per host. Left: on acer's desktop boot power-profiles-daemon, once something activates it over D-Bus, also writes EPP (its balanced profile writes the same value); the thinkfan curve is the thinkpad platform's, generated inline (a 5 degree step) |
| modules/hardware/video/intel.nix | 14 | Intel VA-API | lenovo, acer, msi | 0 | 8 | Ships both media drivers regardless of generation; comment names the wrong gaming host |
| modules/hardware/windows-dual-boot.nix | 45 | `sam.hardware.windowsDualBoot`: GRUB on the Windows ESP | msi, asus | 1 | 7 | In closing: R8 (comment 7282995720, main 7d7ef2ef): 10/8/7/7/7, overall 7; PR 1053 changed it since (PR 1022's reviewer had given 9, provisional). Gone (PR 1022): the `"/boot"` literal (A19), `useOSProber`. Gone (PR 1053): (2) its own `configurationLimit` 5, so msi and asus keep modules/core/boot.nix's 4 (R8-U16, A15); (3) on by import: an enable option the hosts set (R8-U13). Left: (1) the `mirroredBoots` mkForce, kept: PR 1053 shows upstream adds the entry itself with `device = "nodev"`, and its comment now says so (R8-U15, answered) |
| modules/embedded/default.nix | 54 | ESP32 USB-serial and probe udev | naked-pi | 0 | 8 | Active on import, no enable; hand-built udev strings may overlap probe-rs-tools' rules (unverified) |

### modules/homelab (services)

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/acme.nix | 45 | Cloudflare DNS-01 defaults | lenovo, acer | 1 | 7 | CAREFUL secrets. Gone (PR 1064, deglue): the ordering on `sops-nix.service`, a unit that never exists. Left: 6-line resolver essay; enable set in the role and in edge.nix; resolvers set two ways |
| modules/homelab/sops.nix | 24 | homelab sops age identity | lenovo, acer | 1 | 7 | CAREFUL secrets. Internal toggle no host sets; `sops.age` owned by this file and modules/core/sops.nix through a mkDefault truce |
| modules/core/deploy-target.nix | 40 | deploy-rs user, NOPASSWD sudo | all | 0 | 7 | CAREFUL privilege. Active on import; key found by string suffix `lukas@${deployer}` with the user name hard-coded |
| modules/homelab/ntfy.nix | 59 | ntfy-sh server | lenovo | 1 | 7 | CAREFUL firewall. Regrade on main 6f7d7807 (comment 7312476083): 8/9/7/8/7, overall 7; the closing PR takes NT-1 to NT-5: the `homelab.ntfy.port` shim and the `baseUrl` option gone (base-url derived from `sam.fleet.domain`, lenovo's override dropped), the port rendered by network.nix from `sam.firewall.lanPorts` (docs/adr/0045-lan-ports-listed-by-their-module.md), the attachment path left to upstream's default, the unit hardened. Left: `read-write` default access reachable through the edge's ntfy site (owner gate); `cache-file` keeps its `cache.db` name so lenovo's cached messages survive |
| modules/homelab/authentik-offhost.nix | 45 | lenovo pulls acer's Authentik dump | lenovo | 0 | 7 | CAREFUL backups. Active on import; verify/rotate script repeats authentik.nix:258-266 and exec-pool.nix:201-209; separate postgresql_16 pin |
| modules/homelab/backup-metrics.nix | 81 | backup timestamps to the textfile | lenovo, acer (inferred) | 1 | 8 | A job-name typo silently creates a stub service (:34); asserts node-exporter without importing it |
| modules/homelab/adguardhome.nix | 312 | AdGuard DNS/DoT, rewrites, textfile, sandbox test | lenovo | 5 | 6 | CAREFUL DNS, firewall. 70-line runtime sandbox test (:150-203) inside the service module; file name vs `homelab.dns`; `tls.domain` only ever its default |
| modules/homelab/tailscale.nix | 116 | subnet router, autoconnect | lenovo | 0 | 6 | CAREFUL secrets, firewall. Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/6/6/5/7. Gone: the ntfy.nix import; with #1115 (B21) the missing enable, the route and SSH prefs (upstream `extraSetFlags`) and the comments (ADR 0069). Left: the bash auth branch beside upstream `authKeyFile`, kept by ADR 0069 |
| modules/homelab/cluster-watchdog.nix | 125 | off-host Prometheus/Alertmanager check | lenovo | 0 | 6 | In closing: R1 (comment 7279360923, main 62c842cf): 8/6/7/5/6, overall 6; PR 1040 (B3) changed it since, so the regrade is owed. Gone (B2, PR 1015; B3, PR 1040): the :9090/:9093 literals, the `localhost` page URL (now its `homelab.clusterWatchdog` topic option). Left: no enable and essay comments (B22); a heartbeat nothing reads (B-C3); root with no sandbox (B-C4) |
| modules/homelab/failure-pages.nix | 53 | `homelab.failurePages`: one OnFailure pager for caddy, journal-collector and loki | acer, lenovo, black-pi | n/c | n/r | New in PR 1040 (B3); no whole-unit review yet. Not counted in the graded units |
| modules/homelab/sqlite-backup.nix (+ sqlite-backup.py) | 286 (142 + 144) | `homelab.sqliteBackups.<name>`: a nightly restore-checked SQLite backup unit and timer per service, refusing a copy under half the rows or a directory under half the files of the largest kept archive (kept past the 7), or an absent directory (docs/adr/0045-sqlite-backup-floor.md) | acer (open-webui, llm-gateway) | n/c | 7 | In closing: regrade (#295 comment 7312476083, main 6f7d7807): 7/8/8/8/8, overall 7. Checked by flake-modules/sqlite-backup-check.nix (the seeded unit's argv, job and assertion) and scripts/test-sqlite-backup.py (18 fixture cases). Closing PR (this row's update): SB-1 (an absent or emptied directory refused), SB-2 (the floor from the largest kept archive, which rotation keeps past the 7, so a slow drain of any rate is refused at half the high-water mark), SB-3 (the eval check), SB-4 (`counts`, the `.sqlite3` floor and the doubled dest gone), SB-5 (the restore-mismatch test; CapabilityBoundingSet, SystemCallFilter and ProtectProc; the contract in the ADR, not the vault, which a pool slot cannot reach), SB-6. Left: the regrade of the merged head |
| modules/homelab/nixos-rebuild-trigger/ | 349 | path-triggered pinned rebuild, rollback | lenovo | 1 | 7 | `hostAttr = "lenovo"` and flakeRef hard-coded behind a generic enable; script env contract kept by convention only (:98-100); 25% comment density |
| modules/homelab/edge.nix | 234 | Caddy edge, forward auth, metrics site | acer | 0 | 7 | CAREFUL firewall. In closing: R1 (comment 7279360923, main 62c842cf): 8/7/7/5/7, overall 7; PRs 1040 and 1067 changed it since. Gone (B2, PR 1015; B3, PR 1040): the 8081, 3000 and 9000 literals, its own copy of the pager; (1) the 4318 literal, now `sam.fleet.otlpPort` (PR 1067, B-E1). Left: (2) Authentik's metrics address parsed from its rendered config (B-E2 with K4); (3) on by import (B-E4); (4) the OTLP allow-list leaves out `extraAddresses` (B-E5); (5) the `(#420)` header and a two-in-one comment (B19) |
| modules/homelab/open-webui.nix | 195 | open-webui on a socket, its backup declared through modules/homelab/sqlite-backup.nix | acer | 0 | 7 | CAREFUL secrets, state. In closing: R1 (comment 7279360923, main 62c842cf): 8/8/7/5/7, overall 7; PR 1069 changed it since. Gone (B2, PR 1015): the 8081 literal. Gone (PR 1069, superseding PR 1059): (1) a backup of an emptied database no longer rotates the good archives away (W1); (3) the near-duplicate backup script, now one shared script (B5). Touched by PR 1069, open until the regrade says: (2) the counted and the tarred upload lists (W2); (7) the backup's sandbox (W7). Left: (4) `/var/lib/private/open-webui` three times (W4); (5) no `restartUnits` on the env template (W5); (6) on by import, the domain a literal (W6); (7) a thin backup sandbox (W7; the backup half hardened by the #295 SB-5 PR: capability bounding set, system call filter, ProtectProc); (8) version-tied and ambiguous comments (B19) |
| modules/homelab/authentik.nix (+ authentik/) | 602 | native Authentik units, blueprints, backup | acer | 1 | 7 | CAREFUL secrets, backups. In closing: R1 (comment 7279360923, main 62c842cf): 7/8/7/6/7, overall 7; PR 1024 (K1) changed it since. Gone (K1, PR 1024): the backup refuses to rotate the dumps of an empty or shrunk database. Left: (1) the pg_dump/rotate script duplicated (B4); (2) thin unit hardening (K3); (3) metrics ports as literals edge.nix parses (K4 with B-E2); (4) the lo-only assertion in five modules (K5); (5) lenovo hard-coded in `pullKey` (K6); (6) Python by list position (K7); (7) no enable (K8); (8) restating blueprint comments (B19) |
| modules/homelab/llm-gateway.nix (+ .toml) | 494 | llm-gateway service, config validation, its backup declared through modules/homelab/sqlite-backup.nix | acer | 1 | 5 | CAREFUL secrets, state. In closing: R3 (comment 7280400045, main 1643293b): 6/6/6/5/5, overall 5; PR 1069 changed it since. Gone (PR 1069): (1) the rotation without a floor (LG-1); (2) the duplicated backup script (B5); (10) the backup's only test was ruff F: scripts/test-sqlite-backup.py runs 18 fixture cases (LG-1). Left: (3) :32-40 sops keys regex-pulled from the TOML (B9); (4) :41-86 the gateway's catalog.rs rules hand-copied, no failing seed (B9); (5) its option inline in `imports`, no `homelab.llmGateway.enable` (B9); (6) ports and host names sam.fleet owns as literals (B9); (7) a wrong TOML comment (:12-13) and history narrative (B9); (8) a header restating fleet.nix (B9); (9) thin hardening (LG-4; the backup unit hardened by the #295 SB-5 PR, the service unit left); (11) the trusted-interface assertion repeated (K5) |
| modules/homelab/llm-gateway-asus.nix (+ .toml) | 159 | assertion function over asus provider facts | acer | 0 | 6 | A bare function of 7 fact arguments; asserts a default; substring scan of serialised JSON for "asus" (:42) |
| modules/homelab/exec-pool-options.nix | 211 | execution pool option set | all declare; acer, msi enable | 24 | 6 | `light.*` set only by acer; five options never leave defaults; `queueModule` probe encodes the role twice; homelab file imported by workers on every host |
| modules/homelab/exec-pool.nix | 227 | pool queue: DB, migrate, metrics, backup | acer | 0 | 6 | CAREFUL DB, secrets: runner password secret declared here and in exec-pool-runner.nix:233; `users = [ "lukas" ]`; own textfile dir; duplicated pg_dump |
| modules/homelab/exec-pool-runner.nix | 265 | per-slot runner units, drain CLI | acer, msi | 0 | 6 | Conninfo block duplicated in legacy-sessions; shutdown timer name from splitting hostName (:70, also paddock.nix:16); `containers.pool1` as the model for every slot |
| modules/homelab/exec-pool-legacy-sessions.nix | 172 | one-off old-layout cleanup | acer, msi | 0 | 5 | Migration with no removal trigger; duplicated conninfo; 60-line bash remover writing its own textfile dir |
| modules/homelab/journal-collector.nix + journal-metrics.nix | 318 | journal shipping as a fragment of modules/homelab/alloy.nix, delivery counters | lenovo, acer, msi, asus, black-pi | 3 | 6 | Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/5/6/6/6. Gone: the `homelab.ntfy.port` read; its own alloy unit and the 12345 literal, now a fragment of the host's one instance read through `homelab.alloy.url` (PR 1067, C7, B2, B11 in part). Left: 24-line header essay, journal-metrics' node-exporter dependency only asserted, lenovo's alloy swap cap in its host file (B23); imported and enabled by hand on each of them (B11) |
| modules/homelab/alloy.nix | 162 | `homelab.alloy`: the host's one upstream `services.alloy` instance; each module that ships through it adds a fragment | lenovo, acer, msi, asus, black-pi (through journal-collector.nix and alloy-otlp.nix) | n/c | n/r | New in PR 1067 (C7, superseding PR 1057); no whole-unit review yet. Not counted in the graded units |
| modules/homelab/loki.nix | 242 | Loki via upstream services.loki | black-pi | 5 | 7 | CAREFUL state (schema periods). Gone (PR 1092): the `port` option, Loki binds `sam.fleet.listeners.loki.port` (C11). Left: hand-rolled retention parser |
| modules/homelab/native-otel-relay.nix | 144 | credential-isolated OTLP nginx relay | all import; active lenovo, acer, msi, asus | 0 | 6 | CAREFUL secrets. Gone (PR 1064, deglue): the ordering on `sops-nix.service` and the `ExecStopPost` rm that repeated `RuntimeDirectory`'s cleanup. Gone (deglue row 32): the heredoc nginx config rendered at start; the config is a store file and the Authorization header a `sops.templates` file handed over by `LoadCredential`. Left: gated on `sam.profile.nativeOtel` |
| modules/homelab/nav-metrics.nix | 129 | transcript nav counts to textfile | lenovo, acer, msi, asus | 1 | 7 | R1 (comment 7279335155, main 62c842cf): 8/8/8/6/7, overall 7; not done (PR 1017's per-criterion grades are superseded). Left: (1) guest units as uid 0 with a thin sandbox (NS1); (2) pool-slot guests read from the live home only (N1); (3) `enable` defaults to true, which blocks B11 (N2); (4) retired files unlike shunt-metrics (NS2); (5) the directory declared twice (C2b); (6) about 40 lines of scaffold copied with shunt-metrics (NS3); (7) the test reads `MemoryMax` from the module text (B24); (8) docs say guests run only on acer (N3); (9) B25 |
| modules/homelab/shunt-metrics.nix | 173 | shunt hook decisions to textfile | imported lenovo, acer, msi, asus; on lenovo, acer | 1 | 6 | R1 (comment 7279335155, main 62c842cf): 8/7/6/5/6, overall 6; not done. Left: (1) retired guest files deleted by an activation script that also runs on lenovo (NS2); (2) uid 0 units, thin sandbox (NS1); (3) the compaction-window info series tied to `shuntMetrics.enable` (B-S1); (4) imported but off on msi and asus (AS7); (5) a needless `mkMerge`, `sandboxed` holding `MemoryMax` (B25); (6) the test reads `MemoryMax` from the module text (B24); (7) a restating header (B-S1); (8) the copied scaffold (NS3) |
| modules/homelab/shipping-metrics.nix | 76 | GitHub/Loki shipping metrics | lenovo | 0 | 7 | Active on import, pinned by assertion; `--deploy-repo nixos-config` hard-coded; another hand-rolled textfile collector |
| modules/homelab/ollama-host.nix (+ ollama-pull-pinned.sh) | 230 | Ollama tuning, power cap, pinned pulls, created models | acer, msi, asus | 7 | 6 | Gone (PR 1053, R8-U23): msi's `mkAfter` loader script, now the typed `homelab.ollama.createdModels`. Left: single-host options (`gpuPowerLimit`, `modelDigests` asus only, `promptCacheMiB` never set); mkForce over upstream model loader |
| modules/homelab/paddock.nix | 186 | Paddock GPU MoE server | asus | 4 | 6 | asus facts in a reusable-looking module; shutdown unit name by splitting hostName; ad-hoc migration in pre-start |
| modules/homelab/postgresql.nix | 159 | one PostgreSQL, peer/scram roles | acer | 5 | 7 | CAREFUL DB, firewall. Active on import; three justified mkForce over upstream auth; global `ip_nonlocal_bind`; PG 16 pin repeated |
| modules/homelab/scheduled-gate.nix | 75 | timed full nixos:qa on main | acer | 1 | 8 | Hard-coded repo URL (:47); hand-built login-shell PATH; textfile boilerplate |
| modules/homelab/alert-investigations.nix (+ .json) | 128 | investigator sessions per alert | lenovo | 3 | 7 | Data file under modules/ loaded by the host with `importJSON ../../modules/...`; `repo`, `maxPerDay` never set; reads sam.herdr.coordinatorWakeup |

### modules/homelab/monitoring

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/monitoring/prometheus.nix | 197 | Prometheus, scrape jobs, rules loaded by directory | black-pi | 0 | - | CAREFUL state. In closing: R7 (comment 7280320742, main ffd26bdd): 8/7/7/7/6, overall 6; regrade on main 6f7d7807 (comment 7312476083): 9/7/7/8/8, overall 7 for the server unit. Gone (C14, PR 1020): the import of dashboards.nix. Gone (PR 1043): (1) the hand-kept rule list (C13); (4) no enable (C6); (6) the Loki scrape reads `sam.fleet.listeners.loki` (C11, readers). Gone (PR 1092): (2) the probes derived from `sam.fleet.sites` under `sam.fleet.domain`, only `probeExceptions` by hand (C13); the enable option declared in modules/homelab/monitoring/server.nix (C6); rules/upstream/ loaded by directory (C13). Gone (CB-2 part 4, PR 1108): the comments, to docs/adr/0046 to 0056. Gone (PR 1134, MS-1 to MS-3): (3) `insideNames` reads `reaches` from lib/firewall.nix, whose public-entry half is the `publicOn` and `opens` network.nix renders from (C-R2; the `from` half is C-R2b); (5) the blackbox exporter and probe policy in modules/homelab/monitoring/blackbox.nix (C-R3); every scrape job a typed `homelab.monitoring.server.scrapeConfigs` entry, so the scrape-key half of the configText assertion is the type. Grade owed: the server unit's regrade. Left: the server unit's MS-4 to MS-8 (NON-BLOCKING) |
| modules/homelab/monitoring/blackbox.nix | 161 | blackbox exporter, probe policy, probe jobs (as `homelab.monitoring.server.scrapeConfigs` entries, after prometheus.nix's) | black-pi | 0 | - | Split out of prometheus.nix (PR 1134, MS-3); imports server.nix itself and is imported by prometheus.nix, so black-pi's imports are unchanged. Ungraded: the server unit's regrade is owed |
| modules/homelab/monitoring/server.nix | 67 | `homelab.monitoring.server.enable` and the typed `scrapeConfigs` (static targets, no per-job limit keys) prometheus.nix renders into configText | black-pi, checks | 2 | - | Regrade 7312476083: 9 (then the enable alone). PR 1134 adds `scrapeConfigs`, written by prometheus.nix and blackbox.nix, its type seeded in flake-modules/monitoring-check.nix. Ungraded since |
| modules/homelab/monitoring/alertmanager.nix | 193 | routes, inhibitions, ntfy webhook | black-pi | 0 | 7 | Gone: no enable, now under `homelab.monitoring.server.enable` (PR 1043, C6), declared in server.nix, which it imports instead of prometheus.nix (PR 1092). Left: reads modules/homelab/alert-investigations.json from outside its folder; dense Go-template strings |
| modules/homelab/monitoring/grafana.nix | 183 | Grafana, OIDC, provisioning | black-pi | 1 | 7 | CAREFUL secrets, state. Gone (PR 1043): on by import, now under `homelab.monitoring.server.enable` (C6); the Loki datasource reads `sam.fleet.listeners.loki` (C11). Gone (PR 1092): the auth URL and domain read `sam.fleet.domain`; imports server.nix, not prometheus.nix. Left: readOnly option used as a constant for one check; datasource validator belongs in dashboards.nix |
| modules/homelab/monitoring/dashboards.nix | 43 | parse dashboards, fill the `node` variable from the fleet | black-pi, checks | 0 | 9 | DONE, confirmed: R11 (comment 7286604129, main 852ef88a): 9/9/9/9/8, overall 9, no criterion under 8 (R9 had 8). Gone (PR 1047): (1) the check asserts every filled `node` variable against the fleet (R-D1); (2) `multi` and `includeAll` required, the single-select branch gone (R-D2); (3) the header's wording (R-D3). Left: (1) this row and its plan rows were stale (RD-DOC, this update); (2) three guard branches with no fixture (RD-T) |
| modules/homelab/monitoring/lib.nix | 12 | `jsonFiles`: parse every `*.json` entry of a directory; one that is not a JSON file fails evaluation | black-pi, checks | 0 | 9 | DONE, confirmed: R9 (comment 7283566636, main 36be6333) and R11 (comment 7286604129, main 852ef88a): 9/9/9/9/9, overall 9 both (R7 had 8). Left: a nit at no cost, no direct test that a non-file `*.json` fails (R-D4, optional) |
| modules/homelab/monitoring/node-exporter.nix | 50 | node exporter, textfile dir and writer | lenovo, acer, msi, asus, black-pi | 0 | 7 | Hidden import of gpu-exporter.nix on every host; textfile writer is an activation script with `\|\| true`, invisible to alerts; no enable |
| modules/homelab/monitoring/gpu-exporter.nix | 69 | nvidia-gpu exporter | via node-exporter; active asus (inferred) | 2 | 8 | Header trimmed (PR 1050, C12). Left: `fields` readOnly constant for one consumer; enable default from fleet data and test seed; port fallback only for a check |
| modules/homelab/monitoring/alloy-otlp.nix (+ .alloy) | 458 | OTLP intake on acer, a fragment of modules/homelab/alloy.nix | acer | 2 | 6 | CAREFUL secrets, firewall. In closing: review (comment 7283435861, main 36be6333): 7/6/7/6/6, overall 6; PRs 1050 and 1067 changed it since. Gone (PR 1067, superseding PR 1057): its own hand-written unit, now a fragment of the host's one alloy instance (C7); (2) the wait on a unit that does not exist, the restart on a rotated token, the port literals (AO-1); (3) the scrapers read Nix values, and `homelab.alloyOtlp.enable` (AO-2). Gone (PR 1050): the ticket in the header. Left: (1) drops no alert reports: the exporters' non-retried drops, the delta-to-cumulative limit, Loki write failures (AO-3); (4) essay comments, values labelled PROPOSED, a no-op block (AO-4) |
| modules/homelab/monitoring/rules/homelab.nix | 80 | planned-off PromQL from power windows | black-pi, checks | 0 | 6 | Header essay cut and the statix W08 fixed (PR 1050, C12). Left: text substitution depending on a 10-space indented placeholder; three call sites with the same args |
| modules/homelab/monitoring/rules/shipping.nix (+ shipping-policy.json) | 378 | shipping alerts from policy JSON | black-pi, checks | 0 | 7 | A long block cut (PR 1050, C12). Left: Nix-generated rules compete with static YAML; policy JSON read in three places, quiet hours split across alertmanager and here |
| modules/homelab/monitoring/rules/ (9 yaml) | 1581 | static alert and recording rules; the kube-prometheus-stack mixins in rules/upstream/ | black-pi | n/a | 7 | Loaded by directory, rules/upstream/ too, checked by monitoring-check (C13, PRs 1043 and 1092); homelab.yaml a 531-line catch-all; `query:` annotations hand copies of `expr` |
| modules/homelab/monitoring/rules/tests/ (18 yaml) | 2712 | promtool rule unit tests | checks | n/a | 8 | Found by directory copy, so a rule file without a test is not noticed |
| modules/homelab/monitoring/dashboards/ (14 json) | 9496 | Grafana dashboards | black-pi, checks | n/a | 6 | Very large hand-edited JSON (llm-gateway.json 1723 lines); panels repeat across files; single wiring point is good |
| modules/homelab/monitoring/loki-rules/ | 94 | LogQL rules for Loki's ruler | black-pi | n/a | 7 | Owned by loki.nix but lives under monitoring/; `fake` tenant name baked into the path |

### modules/workers, modules/rf-lab

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/workers/core.nix | 1710 | nspawn dev environments: homes, reset, egress proxy, records, gcroots, firewall | all import; active acer, msi; asus retired only; lenovo jump client | 54 | 5 | CAREFUL firewall. Review (comment 7280633002, main 1643293b): 6/5/5/4/4, overall 5; not done. (1) guests reach `blockedNetworks` while the firewall reloads and stay unfiltered if a reload fails; `ve-+` matches every veth (WC-D1); (2) `prepareDirs` truncates the shared `known_hosts` in place (WC-D2); (3) the busy-agent check knows only claude and codex (WC-D3); (4) the header claims fleet-free but hard-codes fleet details (WC-D7); (5) stateful work in the activation script (WC-D6); (6, 7) wrong, misplaced and narrative comments (WC-D4); (8) duplication (WC-D5); (9) option hygiene (WC-D5, WC-D7); (10) 1843 lines, seven concerns (B17) |
| modules/workers/default.nix | 1093 | fleet adapter: GitHub/monitoring/codex egress, Herdr hook | all import; effective on lenovo (`services.devEnvironments.user` for its jumpHosts, two topology assertions), acer, msi; asus holds retired names only | 17 | 5 | CAREFUL tokens. In closing: PR 1032 (W-D1, the five aliases) changed it since this review; the regrade is owed. Gone (PR 1032): the SSH-key half of (1) and (11)'s five aliases; the rest of (1) is W-D16. Whole-unit review at main fb40fbbc (#295 comment 7276135394): correctness 7, readability 4, simplicity 4, reusability 4, maintainability 4; not done. (1) :686-689 with :608-610: the host user's private SSH key and gh login bound into every instance without `egress.github.repos` (null `credentials` means all, core.nix:669); (2) :792-803, :853-899: the anthropic, openai and llm-gateway routes, which hold the owner's tokens, have no odd-path guard, and the two `@odd` regexes (:109, :235) differ; (3) GitHub egress hand-built: `@graphql` four times (:65, :176, :738, :828), the forward-or-sign choice three times (:746-758), Caddy joined from `"\n"` strings (:825, :828), a fleet pseudo-instance read through `or` (:18, :134), dead `@adminRepo` (:121-133); (4) :88-91: `fleetSlots` imports hosts/msi-ms7758/exec-pool.nix; (5) dormant on every host: `shutdownNotice` (:639-644, :994-1012), the Herdr hook and restart notice (:384-453); (6) :669-987 with no gate, and the herdr-machines and jumpHosts assertions (:1092-1104) import flake-modules/hosts.nix, their comment (:271) saying hostName for hostDir; (7) :973-975: relay port 4319 and guest ports 4100-4107 as literals; (8) :289-302: the gh token taken from hosts.yml with awk, which can pick another account on gh's multi-account layout; (9) :806 `? claude_oauth_token` always true, `refsHeld` and the `ghServes` assertion (:1136) count paused instances, `fleetFrom` (:96-102) repeats network.nix:31; (10) comments: :271 wrong, :721-723 stacked, :110 misplaced, :931-932 incident narrative, host names at :83, :88, :92, :678, :827, :665 wrong scope; (11) two `guestModules` options and five aliases split across `sam.workers.*` and `services.devEnvironments.*`; (12) :705-717: `records.kinds` a hand copy of metrics/records.json held by a source regex (scripts/test-guest-records.py:33); (13) :146-149: `@write` lets a slot PATCH another task's PR or issue; (14) :366-382: the no-verify guard is advisory but reads as a control; (15) :477-500: the guest Claude pin inside the module. Plan rows W-D1 to W-D16 |
| modules/workers/execution-pool.nix | 339 | pool slots as instances, light-lock wrappers | acer, msi | 0 | 5 | About 230 lines of inline bash argv parsing belong in pkgs/ with tests; filters definitions by path suffix (:22); `slotNames` duplicated in exec-pool-runner.nix |
| modules/workers/codex-auth.nix | 318 | Codex egress tokens, refresh timer | acer | 2 | 6 | CAREFUL secrets. 165-line inline Python not linted by ruff; writes another module's textfile dir; sets `homelab.execPool.*` from `sam.workers` |
| modules/workers/nested-sandbox.nix | 84 | guest procfs workarounds for bwrap, podman | guests on acer, msi (inferred) | 0 | 7 | Every guest gets podman with vfs storage; bwrap argv rewrite depends on Claude's layout, no test named; managed-settings.json written whole |
| modules/rf-lab/default.nix | 340 | capture, sweep, scan, sim wrappers behind NOPASSWD sudo; asserts `sam.rfLab.enable` only with role rf-lab (PR 1049, RH-1) | naked-pi | 1 | 5 | Comments swept (PR 1048, A14). Left: CAREFUL privilege: `$filter` unquoted in rf-capture (:102) run as root, so any tcpdump option (`-w`, `-z`) passes; 130-line inline rfSim; sudo rule block four times |
| modules/rf-lab/ap.nix | 221 | owned WPA2 test AP, DHCP | none (`sam.rfLab.ap.enable` unset) | 8 | 5 | CAREFUL secrets, firewall. Comments swept (PR 1048, A14). Left: hand-rolled hostapd and dnsmasq where `services.hostapd`, `services.dnsmasq` exist; untyped str options; unescaped ssid |
| modules/rf-lab/bluetooth.nix | 104 | BlueZ disconnect experiments | naked-pi | 2 | 7 | Gone (PR 1048, A14): the ticket narrative. Left: controller probe repeated three times and in default.nix; `pairedDevices` unvalidated |
| modules/rf-lab/hil.nix | 181 | two-radio kick test | naked-pi | 0 | 6 | Comments swept (PR 1048, A14). Left: hard-codes wlan0, 10.77.0.1/24, channel 6 instead of reading `sam.rfLab.ap.*`; repeats rf-sim's conf and poll loops |
| modules/rf-lab/net-watchdog.nix | 174 | NetworkManager management-path self-heal | naked-pi | 2 | 6 | Gated on `sam.rfLab.enable` too (PR 1049, RH-1); comments swept (PR 1048, A14). Left: `managementInterfaces = [ ]` constant leaves dead branches; generic watchdog under sam.rfLab; no unit hardening |
| modules/rf-lab/radio.nix | 7 | shared adapter lock, USB finder | naked-pi | 0 | 8 | `findUsb` is a spliced shell fragment, not a tested program |
| modules/rf-lab/fixtures/ (+ its README.md), modules/rf-lab/README.md | 181 text, 5 pcaps; 116 | crafted 802.11 test captures | none (checks, devenv) | 0 | 7 | Test data inside modules/; README repeats modules/rf-lab/README.md; issue narrative |

### modules/programs, modules/home, modules/desktop

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/home/default.nix | 35 | HM entry point, imports by osConfig flags | all | 0 | 6 | Gates imports on osConfig while nixos-configurations.nix:18-38 gates more HM modules on the same flags: two wiring points |
| modules/home/pi-harness/ | 480 | pi binary and vendored extension bundle | lenovo, acer, msi, asus | 0 | 5 | Gated on devTools, not `profile.pi`; pi-coding-agent also in programs/cli/pi:135; 468-line generated bundle vendored |
| modules/programs/cli/fish.nix | 36 | fish, starship, fzf | all | 0 | 6 | fastfetch in every interactive shell, binary from cli-tools; fzf needs fd from core/packages.nix |
| modules/programs/cli/cli-tools/ | 26 | fastfetch, tree; the `sam.cliTools` options | all | 2 | 6 | R8 (comment 7282995720, main 7d7ef2ef) on options.nix with the directory: 9/8/7/9/6, overall 6; not done. (1) the options sit beside a module that never reads them; their consumers are factum.nix and nix-audit.nix, wired from flake-modules/nixos-configurations.nix (R8-U7, D3); (2) hand-rolled bool options where `mkEnableOption` fits (R8-U8); (3) every change needs the pin changed too, and no test checks which hosts get the tools (R8-U9) |
| modules/programs/cli/git/ | 28 | git identity, difftastic | all | 0 | 8 | Reads `osConfig.sam.userConfig`; long comment for one setting |
| modules/programs/cli/direnv/ | 15 | direnv whitelist | all | 0 | 7 | Hard-codes /home/lukas; whitelists checkouts absent on most hosts |
| modules/programs/cli/comma/ | 8 | comma via nix-index-database | lenovo, acer | 0 | 8 | Desktop-gated though a CLI tool |
| modules/programs/cli/dev-tools/ | 33 | dev tooling packages | lenovo, acer | 0 | 8 | statix also in nvim; desktop-gated |
| modules/programs/cli/tui/ | 10 | yazi, lazygit, zoxide | lenovo, acer | 0 | 9 | None material |
| modules/programs/cli/dev-init/ | 55 | stamp a devShell template | lenovo, acer, msi, asus | 0 | 8 | Hard-codes $HOME/nixos-config as template flake |
| modules/programs/cli/flake-update/ | 76 | weekly flake.lock commit timer | lenovo, acer, msi, asus | 0 | 5 | Runs on all four devTools hosts, making divergent local commits on workers; inline script unlike siblings |
| modules/programs/cli/repo-sweep/ | 125 | weekly idle-checkout deletion | lenovo, acer, msi, asus | 0 | 7 | Protected list differs from modules/programs/cli/claude-code/mcp.nix:367; destructive `--apply` unattended on every devTools host |
| modules/programs/cli/herdr/ | 472 | herdr server, launcher | lenovo, acer, msi, asus | 12 | 8 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 9/8/8/8/8. Left: deprecated `$DRY_RUN_CMD` (default.nix:137-140, D2); the fish `pi` wrapper unconditional while the .ts beside it is gated on `profile.pi` (default.nix:71 vs :92); untyped `interval` and a regex-string `maxBudgetUsd` (options.nix:58-67) (D25) |
| modules/programs/cli/claude-code/ | 694 | Claude Code settings, hooks, skills links | lenovo, acer, msi, asus, guests | 8 | 6 | In closing: PRs 999 and 1032 changed it since the independent review at 226f4a93 (6). Re-graded by PR 999's review (comment 7275271165, head f39cf4ee): 9/7/7/7/7; it adds (14) the telemetry assertion probing Home Manager config and `pname == "codex"` (options.nix:88-123) and `sam.herdr.trustedDirs` under the herdr namespace (options.nix:9) (D22), and (15) mcp.nix misnamed: settings, hooks and five activations in 443 lines (D10). Gone: the repeated PATH-prefixed hook block (D1, PR 995). Earlier: Whole-unit review at main 226f4a93 (#295 comment 7273679238): correctness 7, readability 5, simplicity 6, reusability 5, maintainability 6; not done. (1) mcp.nix:194, 209, 214, 256, 261: five base hooks registered with no pathExists assertion or PATH prefix, though a missing one blocks every Bash call (:64-71 asserts only check-heavy-build.py); (2) skills.nix:27-43: hand-built `home.file` for CLAUDE.md, skills and agents where upstream `programs.claude-code.context/skills/agents` exist; (3) mcp.nix:5, skills.nix:3: curried `skillsSrc` instead of an option read through `osConfig` or `_module.args`; (4) mcp.nix:359 vs :367: comment says four .githooks repos, the loop names three, and the block belongs with git or repo-sweep; (5) mcp.nix:380-382: literal `/run/secrets/claude_oauth_token` where `osConfig.sops.secrets` is in scope, and ~/.env is a fallback, not the override the comment says; (6) mcp.nix:285-337: prunePluginState data-dir match unanchored (:304), `@` split twice (:288, :325), names unquoted in regex and shell, `rm -rf` in activation, upstream `plugins`/`marketplaces` unweighed; (7) mcp.nix:106-276: settings a long `//` chain instead of `mkMerge`/`mkIf`; `permissions` set in default.nix:26 and again in mcp.nix:119 (`{}` when hostOtel is off); (8) mcp.nix:44-46: resource-attribute join copied from native-otel.nix:20; (9) mcp.nix:75 restates upstream's default package and modules/core/packages.nix:41 installs claude-code again; (10) mcp.nix:415 (`2.1.300`) and comments at :118, :123, :140 pinned to a version with no check against the package; (11) mcp.nix:192-196, 207-216, 229-233, 254-263: raw hook records six times, no plain `hook name timeout` helper (`pathHook name t [ ]` would put the current directory on PATH); (12) mcp.nix:427-429 banner and restatement, :330 em dash in output, :436 bare `find`, `head`, `grep` from the activation PATH; (13) mcp.nix:342-357: notifyHookGeneration writes its state before the curl, so a failed ping is never retried, and the comment does not say so. Plan rows D10 to D20, D22 |
| modules/programs/cli/codex/ | 522 | Codex config, hooks, skill sync | lenovo, acer, msi, asus, and the acer and msi guests | 0 | 5 | CAREFUL secrets. R4 (comment 7280522217, main 1643293b): 5/6/5/5/5, overall 5; not done. (1) `OPENAI_API_KEY` from `~/.env` exported into every interactive shell (D4, widened as CX-C1); (2) dead code for a secret nothing declares (D4); (3) `rm -rf` of skill directories it did not create (CX-C4); (4) config.toml, hooks.json, AGENTS.md, the skills links and the package by hand where `programs.codex` has all five (CX-C2); (5) validate-bash.sh a weaker, untested copy of the skills hook (CX-C3); (6) the gate condition kept in step by hand (D4); (7) ROLE.md parsed by string-scraping; (8) a hand-kept workflow list (CX-C5); (9) `/home/lukas` and 4319 literals (CX-C6); (10) no enable (CX-C2); (11) routing rules in three places (CX-C5); (12) a manifest loop twice (CX-C4); (13) dead shell (CX-C5); (14) no behaviour test (CX-C7); (16) notice state frozen into config.toml (CX-C2) |
| modules/programs/cli/coordinator-wakeup.nix (+ coordinator-report.sh) | 455 | coordinator timer, report units | imported 4 devTools hosts; active lenovo | 0 | 6 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 8/6/6/7/6. None of its deficiencies is gone: the daily report runs twice (:34, :388, :404); a 2000-character prompt on one `printf` line (:256); the Environment block three times (:300, :354, :369) and the platform-delivery-record timer repeating `reportTimer` (:384-391) (D26) |
| modules/programs/cli/native-otel.nix | 29 | codex wrapper with OTEL attributes | lenovo, acer, msi, asus (inferred) | 0 | 5 | hiPrio wrapper competes with codex's package; attribute join duplicated in mcp.nix; gate condition kept "in step" by hand |
| modules/programs/cli/pi/ | 236 | pi provider, pi-offload, pi-view | lenovo, acer | 0 | 7 | msi Ollama URL built by hand beside sam.fleet.listeners; duplicates pi-harness:9; curried input |
| modules/programs/cli/factum.nix | 4 | factum package | lenovo | 0 | 7 | Own sharedModules entry for one package |
| modules/programs/cli/nix-audit.nix | 8 | nix-audit, grype, vulnix | lenovo | 0 | 7 | Same pattern as factum |
| modules/programs/editor/nvim/ | 89 | neovim, LSP, LazyVim links | lenovo, acer, msi, asus | 0 | 7 | Out-of-store links to ~/nixos-config dangle where absent; init.lua shadowed by `initLua` |
| modules/programs/browser/firefox/ | 56 | Firefox profile, Tridactyl | lenovo, acer | 0 | 7 | Legacy configPath unexplained; dark prefs overlap Stylix's target |
| modules/programs/terminal/ghostty/ | 33 | ghostty settings | lenovo, acer | 0 | 8 | Binds restate ghostty defaults |
| modules/programs/gui/viewers/ | 6 | zathura, imv | lenovo, acer | 0 | 9 | None material |
| modules/desktop/common/default.nix | 11 | portal, thunar, gvfs | lenovo, acer | 0 | 8 | Blunt portal `default = "*"` |
| modules/desktop/common/home.nix | 18 | desktop HM aggregate | lenovo, acer | 0 | 7 | Imported from modules/home/default.nix, not the specialisation: two wiring points for one desktop |
| modules/desktop/common/programs/gtk/ | 36 | gtk/qt dark theme | lenovo, acer | 0 | 5 | `GTK_THEME` overrides Stylix; mkForce fights; identical gtk3/gtk4 blocks |
| modules/desktop/common/programs/hypridle/ | 50 | idle, lock, DPMS | lenovo, acer | 0 | 7 | ThinkPad-only kbd backlight on acer; two listeners share one timeout |
| modules/desktop/common/programs/hyprlock/ | 65 | lock screen | lenovo, acer | 0 | 6 | Three mkForce over Stylix target instead of disabling it; hard-coded font |
| modules/desktop/common/programs/rofi/ | 42 | launcher | lenovo, acer | 0 | 7 | `package` restates default; terminal and icon theme duplicated |
| modules/desktop/common/programs/swaync/ | 237 | notification center | lenovo, acer | 0 | 7 | Stylix colours here, hard-coded Catppuccin in waybar; long hand CSS |
| modules/desktop/common/programs/waybar/ | 475 | status bar | lenovo, acer | 0 | 5 | Hard-coded palette with mkBefore competing with Stylix; blueman duplicates core/services.nix; "minimal" at 476 lines |
| modules/desktop/common/scripts/ | 198 | screenshot, record, clipboard, wallpaper | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation: modules/specialisations/gaming.nix imports the desktop; the review's "msi, asus none" missed it, inferred by grep) | 0 | 4 | Whole-unit review at main 566801a5 (#295 comment 7276248950): correctness 4, readability 6, simplicity 5, reusability 3, maintainability 3; not done. (1) screen-record.sh:20-27: the stop run names its own timestamp, not the recorded file, and `pkill wf-recorder` kills every user's recorder without waiting for the mp4; (2) :30-37: Esc in slurp still reports "Recording Started"; (3) wallpaper-select.sh:5-6, :51-52: `awww init` does not exist in awww 0.12.1, and success is notified unchecked; (4) :10-15, :48: four runtime directory probes, one a mutable checkout path, and the basename fed unescaped into an fd regex; (5) ClipManager.sh:4-8: a fixed shared /tmp/cliphist_rofi_previews: a second instance deletes the first's icons, another local user can pre-create it and read clipboard images; (6) `set -euo pipefail` breaks ClipManager.sh:10 and :21-29 and `$1` in screen-record.sh:29 and screenshot.sh:24, and four SC2086 findings fail shellcheck, so a writeShellApplication wrap is not mechanical; (7) screenshot.sh: the `m` mode needs hyprctl, broken on niri, and :9-10 rewrite swappy's config every run; (8) default.nix:4-21: raw `xdg.configFile` under a stale `hypr/scripts/`, tools implicit in modules/core/packages.nix (ClipManager's `match` is gawk-only); (9) restating comments. Plan rows D8, D8a to D8e |
| modules/desktop/niri/ | 174 | niri, xwayland-satellite, config.kdl | lenovo, acer | 0 | 6 | Duplicate binds; hard-coded colours ignore Stylix; polkit agent started twice |
| modules/desktop/sddm/ | 31 | SDDM theme | lenovo, acer | 0 | 7 | Dependencies installed twice; cursor hard-coded beside Stylix |

### hosts/

| path | lines | responsibility | opts | grade | top deficiencies |
|---|---|---|---|---|---|
| hosts/lenovo-21CB001PMX/ | 260 | control plane: desktop, deployer, DNS, ntfy, coordinator | 0 | 5 | Comment "Wake msi" above the authentik-offhost import (:17); herdr.machines and jumpHosts restate the runtime-host table (:61-80); alloy swap cap and its assertion belong in journal-collector.nix |
| hosts/acer-swift/ | 217 | edge, queue, runner, CPU Ollama, Authentik, gateway, gate | 0 | 5 | PR 1067 adds `homelab.alloyOtlp.enable`; line numbers below are the inventory's. wifi-selfheal unit hard-codes `wlp0s20f3` (:116-141); `lib.optional (codexAuthFile != null)` always true (:80); RAM assertion with magic numbers instead of sam.memory (:156-161) |
| hosts/msi-ms7758/ | 130 | work-hours runner, Ollama tier, gaming | 0 | 6 | In closing: R8 (comment 7282995720, main 7d7ef2ef): 9/8/6/7/6, overall 6; PRs 1032, 1053 and 1072 changed it since. Gone (PR 1022): the `nix.gc.dates` mkForce. Gone (PR 1053): (1) the hand calendars and the `nix.optimise.dates` mkForce, now derived from the power window (R8-U20); (4) the factum Modelfile, now `homelab.ollama.createdModels` (R8-U23). (2) the shunt-metrics import: PR 1053 dropped it (R8-U21) and PR 1072 restored it, since scripts/test-shunt-metrics.py needs msi as the imported-but-off host (#825). Left: (3) the trustedDirs block copied on lenovo, acer, msi and asus (R8-U22) |
| hosts/asus-b460m/ | 379 | NVIDIA inference, Paddock, gaming, power quirks | 1 | 5 | In closing: PRs 1032 and 1053 (`sam.hardware.windowsDualBoot.enable`, GRUB at boot.nix's 4 generations) changed it since its review; its line numbers below are at 01d2b5bd. Provisional 5/10, power-schedule.nix unread; the next review after its first PR reads every file (#295 comment 7276227389, main 01d2b5bd: correctness 6, readability 5, simplicity 4, reusability 3, maintainability 5). Live: (1) with Paddock on, Ollama runs under `MemoryMax = "6G"` (:254-258), below the 6.1G gemma4:e4b-it-qat needs; (2) modules/homelab/llm-gateway-asus.toml:57 routes asus's Ollama traffic to qwen3.5:4b, which nothing pulls: the inline option `homelab.ollama.toolModel.enable` (:120-123, :246-249) is never set. Also: the Paddock RAM assertion parses MemoryMax with `removeSuffix "G"` and hard-codes 19 and 3 (:261-273); five assertions and the GPU check are module material (:87-108, :274-327); the NVIDIA block (:162-178) belongs in a hardware module; 120 lines of board quirks re-slice Nix-made argv in shell (:14-86, :180-224); grub2_efi belongs in windows-dual-boot.nix; an unused shunt-metrics import; the `retired` list (:145-149). Plan rows AS1 to AS8 |
| hosts/black-pi/ | 51 | monitoring stack, journal shipping | 0 | 6 | In closing: R8 (comment 7282995720, main 7d7ef2ef): 9/6/8/9/7, overall 6; PRs 1043 and 1053 changed it since (PR 1022's reviewer had given 9). Gone (PR 1022): the journald mkForce (A21), `min-free` and `max-jobs`. Gone (PR 1053): (1) the ticket and history lines, the fragment rewritten (R8-U17); (2) the split `nix.settings`, its `sam.*` keys one attrset (R8-U18); (3) `max-free`, journald and cores now Pi defaults, and 4 extlinux generations instead of 20 (R8-U10, R8-U19). PR 1043 sets `homelab.monitoring.server.enable`. Left: none named; the regrade decides |
| hosts/naked-pi/ | 52 | Pi 3 rf-lab node | 0 | 8 | Its extlinux limit line gone and `sam.hardware.piSdImage.enable` set (PR 1053). Left: hand-rolled `sops.age` block core/sops.nix already has; mkForce SSID literal in the host |

### flake.nix, flake-modules/, lib/

| path | lines | responsibility | affects | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| flake.nix | 75 | inputs, mkFlake over import-tree | all | 0 | 8 | `removeAttrs ... [ "modules" ]` without a reason; stylix does not follow root nur/flake-parts; skills and devenv-platform unpinned while other private inputs pin a rev |
| flake-modules/hosts.nix | 26 | hosts table | all | 0 | 8 | Excluded from nixfmt; `remoteBuild = true` five times with near-duplicate reasons |
| flake-modules/hosts-option.nix | 43 | typed table option | all | 5 | 8 | Vague description; `roles` is `listOf str`, not an enum of registry names |
| flake-modules/nixos-configurations.nix | 109 | nixosSystem per host, fleetModules, fleetHome | all | 0 | 6 | HM module selection reads OS config at flake level, "keep in step" with codex (:16-38); pointless `roleNames` alias; inline overlay lambda |
| flake-modules/module-registry.nix | 36 | roles and home files into flake.modules | all | 0 | 6 | Exists partly for its effect on merge order; the homeManager registry wraps one file; flake.modules stripped from outputs |
| flake-modules/deploy.nix | 82 | deploy-rs nodes and checks | all | 0 | 8 | A third nixpkgs per system for activate (:14); opaque nested patch overlay |
| flake-modules/overlays.nix | 80 | fleet overlay, perSystem pkgs, formatter | all | 0 | 6 | `inputs.paddock.packages.x86_64-linux` in a system-generic overlay; misleading `factumRustPlatform`; formatter in the overlay file |
| flake-modules/flake-parts-modules.nix | 6 | import flakeModules.modules | outputs | 0 | 9 | None material |
| flake-modules/systems.nix | 6 | systems list | outputs | 0 | 9 | None |
| flake-modules/exec-pool.nix | 8 | exec-pool package | outputs | 0 | 7 | Stale "only acer runs it"; name list duplicated in pkgs-dir.nix |
| flake-modules/templates.nix | 19 | dev templates | outputs | 0 | 9 | None material |
| flake-modules/pkgs-dir.nix | 29 | legacyPackages.pkgsDir | outputs | 0 | 6 | Hand-kept name lists mirror overlays.nix and drift silently |
| flake-modules/rf-hwsim-test.nix | 13 | QEMU proof package | outputs | 0 | 8 | Named "test", is a package |
| flake-modules/rf-beacons-rs.nix | 69 | rf-beacons-rs package, parity check | checks | 0 | 7 | Package recipe outside pkgs/; `find \| head -1` install; issue narrative |
| flake-modules/llm-bench.nix | 307 | llm-bench package and two checks | checks | 0 | 6 | Package and unrelated checks in one file; inline Python heredoc |
| flake-modules/nixos-textfile-check.nix | 13 | textfile writer parity | checks | 0 | 8 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): none. Row C16 states its overall |
| flake-modules/alert-investigations-check.nix | 12 | alert trigger test | checks | 0 | 8 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): none. Row C16 states its overall |
| flake-modules/monitoring-baseline-check.nix | 4 | baseline script lint and test | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/10/9/9. Gone: its own x86 guard and scaffold (C8). Left: the name written three times (attribute key, `pythonCheck` name, `scripts` key). Left (inventory): none. Row C16 states its overall |
| flake-modules/exec-pool-push-filter-check.nix | 23 | push filter through Caddy | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): runs Python without `-I` (:18) (C17). Row C16 states its overall |
| flake-modules/authentik-backup-check.nix | 29 | cross-host backup wiring | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): `hasInfix` on script text (:17-18) (C17). Row C16 states its overall |
| flake-modules/journal-metrics-check.nix | 41 | journal-metrics units, script | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: its shellcheck, ruff and test steps stay hand-written (it tests a .sh). Left (inventory): none. Row C16 states its overall |
| flake-modules/backup-metrics-check.nix | 35 | backup-metrics units, script | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: inline shell quoting; relies on the test script creating `$out`. Left (inventory): unit list hand-kept against the modules (C17). Row C16 states its overall |
| flake-modules/backup-metrics-vm-check.nix | 74 | backup-metrics VM | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): a 37-line Python test in Nix (C17). Row C16 states its overall |
| flake-modules/runtime-host-vm-test.nix | 44 | six VM tests | checks | 0 | 6 | Same roleModules block three times; takes msi's roles but imports only two |
| flake-modules/authentik-task-history-check.nix | 46 | Authentik broker regression | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: its ruff step stays hand-written (justified). Left (inventory): `builtins.head ...buildInputs` assumes order (:25); python found by splitting ExecStart (C17). Row C16 states its overall |
| flake-modules/journal-collector-check.nix | 65 | Alloy validate, ntfy receipts | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): the same writeText built three times; two owners in one file (C17). Row C16 states its overall |
| flake-modules/role-adapters-check.nix | 78 | adapters reference only their closure | checks | 0 | 6 | Re-calls skills.nix outside HM, "keep in step"; grep over markdown |
| flake-modules/asus-capacity-check.nix | 60 | slot trial policy | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: three `extendModules` evaluations make it costly to evaluate. Left (inventory): hard-codes 130 and 32768 against host values (:42-43) (C17). Row C16 states its overall |
| flake-modules/loki-check.nix | 80 | loki module seeded on msi, ruler | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): assertions matched by message prefix (:37) (C17). Row C16 states its overall |
| flake-modules/llm-gateway-asus-check.nix | 129 | gateway asus fragment seeds | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: uses the host's `pkgs` (`inherit (host) pkgs`), not the entry's. Left (inventory): expectations are message substrings; 11 seeds on one assert chain (C17). Row C16 states its overall |
| flake-modules/exec-pool-db-check.nix | 151 | queue Postgres remote access | checks | 0 | 5 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: a 151-line inline test body. Left (inventory): one 100-line assert chain hides later failures; hard-coded "Mon-Fri 21:00" (:134) (C17). Row C16 states its overall |
| flake-modules/alert-fire-resolve-vm-check.nix | 207 | Prometheus to ntfy VM | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: a long (207-line) VM test body. Left (inventory): waits up to 420 s (:155) (C17). Row C16 states its overall |
| flake-modules/monitoring-check.nix | 462 | five monitoring checks | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). PR 1043 adds the C6 case (imported, not enabled: every service off) and the C13 cases (every rules file loaded, the probed sites equal to the edge's). PR 1134: blackbox.nix imported alone runs the exporter and its four jobs; a scrape job off the `scrapeConfigs` type fails. Left: 462 lines, large but cohesive. PR 1092: the inventory's magic `substring 33` named once as `storeName`, the upstream rule names read from rules/upstream/, which may share no name with rules/. Row C16 states its overall |
| flake-modules/grafana-dashboards-check.nix | 687 | dashboard and rule metrics traced to sources | checks | 0 | 5 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/7/7/8/8. Gone: its own x86 guard and scaffold (C8). PR 1047 adds the `node` value assertions and the `multi`/`includeAll` fixtures (R-D1, R-D2). Left: 687 lines in one file; readability and simplicity 7 keep it from counting even once an overall is stated (C15). Left (inventory): about 15 regex extractors over module sources: touching nearly any module can break it (C17). Row C16 states its overall |
| flake-modules/shipping-check.nix | 120 | shipping rules, promtool cases | checks | 0 | 7 | In closing: PR 1016 changed it since. Whole-unit review at main 566801a5 (#295 comment 7276426767), up from 4 after C3 (PR 1001): correctness 8, readability 7, simplicity 6, reusability 6, maintainability 7; not done. (1) :10-22, :85-86: rebuilds the rule file black-pi loads and asserts the two equal, where monitoring-check.nix:58-62 restores the loaded file's context; (2) :100-110 and scripts/shipping-names.py largely repeat grafana-dashboards-check's name check; (3) :107-110: the seeded negatives check only the exit status, the panel seed is positional, `tunedBy` has no seed; (4) PrLeadTimeHigh, ReviewFirstPassLow, ShippingCollectorStale's age path and the `shipping.policy` records have no case; (5) `sizedFor` has no completeness check; (6) the `rule_files` parse repeats monitoring-check.nix's (its x86 wrapper went with C8); (7) to (9) repeated YAML series, a case name hiding half its coverage, a 145-character header line; and the cases keep their own promtool runner (:111-118) over their 610 lines under modules/homelab/monitoring/rules/tests/shipping instead of monitoring-check's `rules/tests` loop. Unread: 17 of the 19 sibling flake-modules/*-check.nix files (monitoring-check.nix read in full, grafana-dashboards-check.nix in part), so C8's duplication claim rests on their line counts. Plan rows S1 to S4; PR 1016's review (comment 7278224879) gives 9/9/9/8/9 per criterion with no overall and no deficiency; the whole-unit review above stays the row's grade |
| flake-modules/x86-check.nix | 80 | `x86Checks` option and `pythonCheck` helper for the check files | checks | 1 | n/s | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/9/8/9. New in PR 1016. Left: a missing `scripts` gives a bare error; arguments are unquoted shell words and a custom `after` must create `$out`; entries get a fixed argument set; the self-test covers the system guard only. Whether it stays is C8b's call |
| flake-modules/resource-hygiene-check.nix | 64 | zram, oomd, journald and the sysctls on every host, with seeds | checks | 0 | 9 | In closing: R12 (comment 7286743039, main aaa1c511): 9/9/9/9/8, overall 9 (R10 had 8); PR 1054 changed it since. Gone (PR 1049, RH-3): the pinned zram default, the unnamed seed host, the `or null !=` precedence, the missing seeds. Gone (PR 1054, RH2-5): `MaxRetentionSec` pinned to the module's literal: the check now refuses only an unbounded retention (unset, zero, `infinity`), so a host may override the mkDefault. Left: none named; the regrade of its head decides |
| flake-modules/rf-lab-boundary-check.nix | 32 | `sam.rfLab.enable` without role rf-lab fails; modules/rf-lab imported off leaves acer's toplevel unchanged | checks | 0 | n/r | New in PR 1049 (RH-1); no whole-unit review yet. Not counted in the graded units |
| flake-modules/sqlite-backup-check.nix | 96 | ruff, scripts/test-sqlite-backup.py's fixture cases and a seeded `homelab.sqliteBackups` entry on msi (argv order, the `scratch_restore` job, the `user` assertion, the capability sets, the system call filters and the sandbox directives) | checks | 0 | 7 | Graded with modules/homelab/sqlite-backup.nix (#295 comment 7312476083, overall 7); SB-3 added the seed |
| lib/exec-pool-ssh.nix | 37 | ssh wrapper to the remote pool | lenovo | 0 | 7 | A package builder in lib/, not pkgs/; refuses `'` and `\` instead of quoting |
| lib/firewall.nix | 98 | dual-backend rules, admitting-line parser, the public-entry and reachability predicates (`publicOn`, `opens`, `reaches`) | all | 0 | 6 | CAREFUL firewall. Gone (C9, PR 1041): the uncalled `admitsPort`. Left: regex iptables parser; bare-set form kept only for byte parity |
| lib/users.nix | 12 | user identity | all | 0 | 8 | Header lists importers, which rots |

Check boilerplate across flake-modules (reviewer's count): 23 of 35 files repeat the
`lib.optionalAttrs (system == "x86_64-linux")` perSystem wrapper (about 90 lines a shared option would save); the
ruff, mypy and `python3 -I` scaffold appears 6 times in 5 files (about 45 lines); the `extendModules` expect-failure
helper 4 times (about 15 lines). Total about 150 to 170 of 3,900 check lines, 4%: the size is test data, not scaffold.

## 2. Hosts

The inventory's snapshot at `411f422c`, counted by the hosts reviewer over `configuration.nix` (plus msi's
`exec-pool.nix`), hardware scans and key files excluded; the moves since done are marked. A switch is an `imports` entry, a `*.enable` line, a `sam.profile` line, a specialisation import or a
capability selection (an execPool role, `thermal.platform`); every other non-comment line is detail (units, sizes,
data lists, assertions, inline options, braces).

| host | switches | detail | comment or blank | what must move for the file to read as an overview |
|---|---|---|---|---|
| lenovo | 31 | 120 | 61 | `nix_signing_key` and `secret-key-files` to modules/core/deploy-target.nix (or a deploy-signer module the homelab-server role imports); `ollama-portforward` to a modules/programs/cli module; DNS rewrites derived from `sam.fleet.edge` inside modules/homelab/adguardhome.nix (CAREFUL DNS); `ntfy.baseUrl` (done: derived in modules/homelab/ntfy.nix, NT-4); the alloy swap cap and its assertion to modules/homelab/journal-collector.nix; `herdr.machines` and `jumpHosts` derived from the hosts table |
| acer | 58 | 77 | 32 | wifi-selfheal unit and the two powersave settings to a core Wi-Fi self-heal module with an interface option, imported by the laptop role; Ollama MemoryMax/CPUQuota and the RAM assertion to `sam.memory` (modules/core/memory-budget.nix); slot data and `light` stay |
| msi | 34 | 44 | 20 | done (PR 1053): the factum Modelfile as `homelab.ollama.createdModels`, the gc/optimise window derived from the fleet power window (in modules/core/automation.nix); kept: the shunt-metrics import, the probe's imported-but-off case (PR 1072) |
| asus | 27 | 158 | 56 | NVIDIA block, persistenced fix and the driver-vs-CUDA assertion to a new hardware/video NVIDIA module; the four Ollama assertions and `asus-ollama-gpu-check` into modules/homelab/ollama-host.nix; xhci-unbind and rgb-off to an asus hardware quirks module; Paddock RAM assertion to modules/homelab/paddock.nix; delete or move the inline `toolModel` option |
| black-pi | 22 | 11 | 16 | done (PRs 1022, 1053): `min-free`, `max-free`, jobs and journald as modules/hardware/pi-sd-image.nix defaults (naked-pi shares them) |
| naked-pi | 11 | 12 | 14 | the `sops.age` block to an age-only mode of modules/core/sops.nix (CAREFUL secrets) |

All hosts: modules/homelab/monitoring/node-exporter.nix and modules/homelab/journal-collector.nix (every host but naked-pi),
modules/homelab/nav-metrics.nix and modules/homelab/shunt-metrics.nix (four each) are imported host by host; moving
them into the homelab-agent and homelab-server roles drops about 18 import lines and 5 enable lines.

## 3. Structure

### As it is (tracked files, counted at `61348304`)

```
flake.nix                 inputs, mkFlake over import-tree ./flake-modules
flake-modules/ (38)       hosts table, nixosConfigurations, deploy, overlays, 24 check or test files
hosts/<dir>/ (6)          configuration.nix, hardware-configuration.nix, ssh_known_hosts (msi: exec-pool.nix)
lib/                      users.nix, firewall.nix, exec-pool-ssh.nix
modules/
  core/ (24)              every host: schema, nix, users, network, fleet facts, caches, power
  roles/ (7)              base, laptop, homelab-agent, homelab-server, runtime-host, rf-lab, embedded
  hardware/ (5)           disko layout, Pi SD image, thermal, video/intel, Windows dual boot
  embedded/ (1)           ESP32 udev rules
  specialisations/ (2)    desktop, gaming
  themes/Catppuccin/ (1)  Stylix
  desktop/ (16)           common/ (NixOS and HM halves), niri/, sddm/
  home/ (3)               default.nix (the HM entry), pi-harness/
  programs/ (36)          HM programs: cli/ (32), browser/, editor/, gui/, terminal/
  homelab/ (100)          services; authentik/, nixos-rebuild-trigger/, monitoring/ (54, incl. 14 dashboards)
  rf-lab/ (14)            RF kit modules, fixtures/ (test data)
  workers/ (5)            nspawn environments (core.nix 1843 lines, default.nix 1167)
pkgs/ (15 dirs), scripts/, tests/ (7 VM tests), docs/, templates/, dotfiles/
```

### Competing patterns

- How a module turns on, three ways: an enable option (modules/core/store-cache.nix, modules/homelab/ntfy.nix,
  modules/homelab/loki.nix, modules/homelab/nav-metrics.nix since B6), active on import (modules/homelab/edge.nix,
  modules/homelab/postgresql.nix, modules/core/wifi.nix), or derived from other config (modules/core/store-upload.nix,
  modules/homelab/native-otel-relay.nix on `sam.profile.nativeOtel`, modules/homelab/ollama-host.nix on
  `services.ollama.enable`). journal-collector is imported and enabled.
- Options apart from their implementation: agent-options.nix (deleted by PR 1032) for modules/programs/cli/*;
  modules/homelab/exec-pool-options.nix for modules/workers/execution-pool.nix; asus declares an option in its host file.
- Home Manager wired in two places: the `sharedModules` list in flake-modules/nixos-configurations.nix and the imports
  in modules/home/default.nix, both gating on the same OS flags.
- Desktop in four places: modules/desktop, the desktop halves of modules/core/fonts.nix, modules/core/services.nix and
  modules/core/packages.nix, modules/specialisations/desktop.nix, and modules/themes/Catppuccin.
- programs/ against home/: modules/home/pi-harness next to modules/programs/cli/pi.
- Fleet-wide modules imported host by host (node-exporter, journal-collector, nav-metrics, shunt-metrics) instead of
  through a role.
- Data and test files inside modules/: modules/rf-lab/fixtures, modules/homelab/alert-investigations.json (loaded by
  the lenovo host file), modules/homelab/monitoring/loki-rules (owned by modules/homelab/loki.nix).
- Two `guestModules` options: `sam.workers.guestModules` (the fleet's, internal) beside `services.devEnvironments.guestModules` (W-D11).
- Layering inversions: modules/core/ssh-known-hosts.nix imports flake-modules/hosts.nix; modules/workers/core.nix imports
  modules/core/work-locks.nix; modules/workers/default.nix reads hosts/msi-ms7758/exec-pool.nix.
- Inputs reach modules two ways: curried (`import .../mcp.nix inputs.skills`, `import .../pi inputs.devenv-platform`)
  and through module arguments.
- Scripts three ways: inline Nix strings of 100 to 230 lines (modules/workers/execution-pool.nix,
  modules/core/store-upload.nix, modules/workers/codex-auth.nix), companion files beside the module, and pkgs/.
- Defaults imposed then fought: Stylix enable, systemd-boot, `nix.gc`, journald and `trusted-users` are set plainly and
  overridden with `mkForce` in roles and hardware modules.

### Target hierarchy (smallest set of moves)

The top level and most folders stay. Moves, each its own PR (section 6):

1. done (A4): the laptop core module into modules/roles/laptop.nix (the role stops being a shim).
2. modules/embedded/default.nix to a new `esp32-probes` file in modules/hardware (udev for devices; one folder fewer).
3. modules/themes/Catppuccin/default.nix to a new `stylix` file in modules/desktop, its enable gated on `sam.desktop.enable`.
4. modules/home/pi-harness into modules/programs/cli/pi (one home for pi).
5. modules/homelab/exec-pool*.nix (four files) into modules/homelab/exec-pool/, as authentik/ already is.
6. modules/homelab/monitoring/loki-rules to sit beside modules/homelab/loki.nix.
7. modules/rf-lab/fixtures to tests/fixtures/rf-lab (no host imports it).
8. The desktop halves of core fonts, services and packages into modules/desktop/common.
9. Options in agent-options.nix (deleted by PR 1032) and modules/homelab/exec-pool-options.nix into the files that implement them.

### Naming and placement rules

1. core: every host, no service. roles: imports and role-wide defaults only. hardware: a device or board.
2. homelab: a service a person or another host calls. workers: nspawn environments. rf-lab: the RF kit.
3. desktop: anything gated on `sam.desktop.enable`, NixOS and HM halves side by side. programs: HM program modules.
4. home/default.nix is the only HM entry; flake-modules adds no HM modules.
5. One file is `<folder>/<name>.nix`; a module with companions is `<folder>/<name>/default.nix` with them beside it.
6. Lower-case kebab-case, named for the capability; a host name only in a hardware quirks file.
7. A module a host imports is switched on by that import; a module imported fleet-wide (base, a role, fleetModules)
   has an enable option. Nothing imported on every host acts without one.
8. Options are declared in the file that implements them.
9. Data sits with the module that reads it; test data goes under tests/.
10. A fact two modules read is in `sam.fleet`; a port another host calls is a `sam.fleet.listeners` entry, never a literal.
11. Defaults others override are `mkDefault`; `mkForce` only against an upstream module, with a one-line reason.
12. A script over about 20 lines is a pkgs/ package or a scripts/ file with its test, not a Nix string.
13. Host files hold imports, `sam.profile`, enable switches and host-only values; no units, scripts, assertions or options.

## 4. Flake

- Inputs (20 in flake.nix, 41 nodes in flake.lock). None is unused: every input has a reader (import-tree in
  flake.nix itself). disko is effectively inert: in fleetModules on all six hosts, but the only two layouts set
  `disko.enableConfig = false` (modules/hardware/disko-single-ext4.nix).
- Duplicated by design: paddock (its flake, own nixpkgs for CUDA 13) and paddock-serve (source only, the runner's src)
  are one repo at two refs (flake.nix:48-49). The lock's second nixpkgs (`nixpkgs_2`) and `rust-overlay_2` are
  paddock's.
- Follow root nixpkgs: home-manager, stylix, sops-nix, nur, nix-index-database, rust-overlay, disko, deploy-rs. Do not:
  paddock (deliberate). Stylix's own `nur` and `flake-parts` do not follow the root's (lock nodes `nur_2`,
  `flake-parts_2`); two `follows` lines would drop two nodes, a flake.lock change that runs alone.
- Pinning: factum, nix-audit, llm-gateway, rf-proto, herman and paddock pin `?rev=`; skills and devenv-platform do not,
  so `nix flake update` moves them (intended for skills per CLAUDE.md's update workflow).
- nixpkgs is instantiated three times: perSystem (flake-modules/overlays.nix), once per system for deploy-rs's activate
  (flake-modules/deploy.nix:14), and each host's own.
- Host registration: flake-modules/hosts.nix (typed by flake-modules/hosts-option.nix: hostDir, roles,
  deploy.hostname, a required deploy.remoteBuild) is mapped by flake-modules/nixos-configurations.nix to `nixosSystem`
  (host configuration, a roles-pinning module, the roles looked up in `flake.modules.nixos.role-<name>`, then
  fleetModules) and by flake-modules/deploy.nix to deploy-rs nodes and their checks.
- Module composition, four mechanisms: role import lists (base imports 19 modules), fleetModules (stylix, sops-nix,
  HM, disko, modules/workers, the overlay and fleetHome), host imports (about 70 lines, four modules repeated on four
  or five of the hosts), and import-tree over flake-modules/ only.
- flake-parts is already in use: mkFlake, perSystem, `flakeModules.modules`, a custom top-level option
  (`configurations.nixos`) and `_module.args.fleetModules`. `flake.modules` serves only as a name lookup and is stripped
  from the outputs.
- Dendritic layout: no change. The reviewer's count: wrapping the 129 module files as `flake.modules.nixos.<x>` adds
  about 2 to 3 lines each (260 to 390 lines), and removes flake-modules/module-registry.nix (36 lines) and nothing else;
  the roughly 20 import lines it could save are saved without it by moving the repeated monitoring modules into roles.
  It would move every toplevel through import depth (docs/flake-wiring.md, "Known fragility"), so parity could not
  check it. This confirms docs/records/keep-hosts-table-no-dendritic.md (17 Nov); no measured problem reopens it.
- What does remove code: the flake-modules check scaffold (section 1, about 150 to 170 lines) and the single HM wiring
  point (rule 4 in section 3).

## 5. Parity tool

What exists today: `just parity [BASE]` (scripts/bench.sh, `cmd_parity`). It evaluates, one nix process at a time and
never building, every host's `config.system.build.toplevel.drvPath` and deploy-rs node (profile paths as drvPaths) at
BASE (default the merge base with origin/main) and in the working tree (tracked files with uncommitted edits, not
untracked ones), plus `deploy` minus `nodes`. Hosts are the union of both sides' `nixosConfigurations`, so all six are
covered, the aarch64 black-pi and naked-pi included: evaluation needs no aarch64 builder. Per host and node it prints
`same`, `MOVED` (with base: and tree:), `ADDED` or `REMOVED` (one side only, not evaluated) or `none` (no deploy node on
either side), then one `deploy-settings` line. It exits non-zero if anything moved, was added or removed, and exits 1
when an evaluation fails. The recipe runs under the Justfile's `capped` (`systemd-run --user`, MemoryMax=7G,
MemorySwapMax=0, the caller's environment not inherited), so it needs a user systemd manager. Run it in the heavy lane:
`flock -o /run/work-locks/heavy-work.lock just parity`. `just pool-merge-check BRANCH` also evaluates each host's
drvPath (gate step `pool-merge-eval`, kept in scripts/eval_record.py's record) but does not compare with a base.

Time: measured by this session on the msi pool slot `msi-pool1` (8 cores, 15 GiB), not on acer, with plain
`nix eval --raw .#nixosConfigurations.<host>.config.system.build.toplevel.drvPath --option eval-cache false`, one at a
time, outside `capped`, main `411f422c`:

| host | seconds |
|---|---|
| black-pi | 14 |
| naked-pi | 8 |
| lenovo | 16 |
| acer-swift | 51 |
| msi-ms7758 | 37 |
| asus-b460m | 29 |
| one side, six toplevels | 155 |

Parity evaluates each host four times (toplevel and node, base and tree), so a full run is inferred at about 10 to
11 minutes on this slot (4 x 155 s plus the name listings, measured outside `capped`; the 7G cap's effect is not
measured). That is not a timed `just parity` run.

The plan's evaluator is the parity command (brief 275), not `just parity`: one devenv task or script entry that prints
every host's toplevel drvPath for a ref without building, compares two refs, exits non-zero and lists the differing
hosts. Its exact command line is posted on #295 when its PR lands, and that PR is PR 1 of the plan (section 6). Every
"parity" below means that command.

The parity command is `just drv-parity origin/main HEAD` (scripts/drv_parity.py, docs/flake-wiring.md, "Proving a
refactor moves no host"). On acer (`acer-pool3`, 30 Nov, main `226f4a93` against PR 989's head, both trees cold) it
evaluated each tree in 111 and 114 s: acer-swift 34/36, asus-b460m 23/26, msi-ms7758 30/29, lenovo 10/11, black-pi
8/7, naked-pi 6/6. That is 445 s wall, the rest waiting for the locks behind other slots, with a 4.25 GB peak. A tree
already in the eval record costs no host evaluation.

## 6. PR plan

PR 1 is the parity command (brief 275); no refactor PR starts before it lands. Each PR after it: its narrow check
on its own head, the parity command's output for base and head in the body, an independent 9/10 on the exact head, then its
inventory rows updated here. "drvPath none" means the parity command lists no differing host; a PR that
moves a host names it and why, and is deployed and checked. Four lanes own disjoint paths, so four sessions can run at
once, one PR per lane at a time. A PR that reaches into another lane's path names the PRs it must wait for under
"not beside". Rules across lanes:

- A host file is touched by one PR at a time, whatever its lane.
- A PR that changes flake.lock, flake.nix, flake-modules/nixos-configurations.nix or flake-modules/module-registry.nix
  runs alone: no other PR in flight.
- A PR expected to move a host does not run beside another PR that moves the same host, so each move has one cause.
- A whole-unit review that comes back under 9 turns its deficiency list into plan rows in the same tracker update. The
  unit is not re-reviewed until those rows are merged; the unit's last such PR triggers the whole-unit re-review, once
  its lane's sweep row (A14, B19, C12, D21) has also merged (a unit in no lane, under hosts/, scripts/, pkgs/ and the
  like, waits for no sweep).
- A slot with no #295 PR to take runs a read-only whole-unit deficiency review of the lowest-graded unit not yet
  reviewed. The one unit at grade 4, modules/desktop/common/scripts/, is reviewed (section 1); hosts/asus-b460m/ is
  re-reviewed whole after its first PR.
- Every PR passes the comment ban (CLAUDE.md, Comment Ban): no file over its `comment-ban-baseline.json` entry, a
  new file with no comment line, and the baseline lowered with `platform:comment-ban:baseline` where it deletes
  comments. It leaves zero statix and deadnix findings in the .nix files it touches (`nixos:lint-nix-ratchet`).

A PR that misses its stated purpose by as much as C8 did (about 150 lines planned, 13 saved) is held, not merged on its
grade.

CAREFUL PRs name their extra check; that check runs on the deployed host, not only in evaluation.

### Lane A: modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| A1 | done (PR 1014): mkDefault the defaults others force (systemd-boot, journald `SystemMaxUse`, `nix.gc`), drop the matching mkForce | modules/core/boot.nix, modules/core/resource-hygiene.nix, modules/core/automation.nix, modules/hardware/pi-sd-image.nix, modules/hardware/windows-dual-boot.nix, modules/roles/rf-lab.nix | none | |
| A2 | done (PR 1029, superseding PR 1025): `trusted-users` and ModemManager: one mkDefault in modules/core/users.nix, roles set plain values; drop the duplicated pair | modules/core/users.nix, modules/roles/homelab-agent.nix, modules/roles/rf-lab.nix | none | A1, B11, A20 |
| A3 | done (PR 1003): delete the lid settings always-on overrides; drop always-on's mkForce | the laptop core module (now in modules/roles/laptop.nix), modules/core/no-suspend.nix (then always-on.nix) | none | |
| A4 | done (PR 1042, superseding PR 1033): fold the laptop core module into modules/roles/laptop.nix; with U2, always-on.nix renamed modules/core/no-suspend.nix | modules/roles/laptop.nix, modules/core/no-suspend.nix, the three roles importing it | none expected; import depth can reorder, parity decides | A3, A10, any lenovo or acer mover |
| A5 | in flight (PR 1132): store-cache keys and port from modules/core/fleet.nix only | modules/core/store-cache.nix, modules/core/fleet.nix | none | B2, C1, AS4, B20 |
| A6 | store-upload: enable option, receiver from sam.fleet | modules/core/store-upload.nix | none | |
| A7 | real duplicates: drop scheduled `nix.optimise` (auto-optimise-store stays), appimage via `programs.appimage`, drop `pkgs.git` beside `programs.git` | modules/core/automation.nix, modules/core/boot.nix, modules/core/packages.nix | all six move (one timer and binfmt fewer) | A1, A9, D8, every other mover, A16, A17 |
| A8 | in part (PR 1054, RH2-1: the theme enables Stylix on `sam.desktop.enable`, the mkForce in runtime-host and rf-lab gone, black-pi off Stylix); left: Stylix gated on `sam.desktop.enable` (moved to a `stylix` file in modules/desktop), one font set; drop the mkForce in runtime-host and rf-lab | modules/themes/Catppuccin, modules/desktop, modules/core/fonts.nix, modules/roles/runtime-host.nix, modules/roles/rf-lab.nix | black-pi (headless Stylix off), lenovo and acer if fonts merge | D2, D7, D8, A20 |
| A9 | desktop halves of core services and packages into modules/desktop/common | modules/core/services.nix, modules/core/packages.nix, modules/desktop/common | lenovo, acer, msi, asus (list order) | A7, D2, D7, D8, D8a to D8e |
| A10 | Wi-Fi self-heal module from acer's host file | a new `wifi-selfheal` file in modules/core, modules/roles/laptop.nix, hosts/acer-swift/configuration.nix | none expected (lenovo gains nothing while the interface option is unset) | A4, any other acer host-file PR |
| A11 | esp32 udev to an `esp32-probes` file in modules/hardware, delete modules/embedded | modules/embedded, modules/roles/embedded.nix, modules/hardware | none | AS5, AS6 (B13 is split into the AS rows) |
| A12 | rf-capture filter passed as one quoted argument; one sudo-wrapper helper for the four rule blocks | modules/rf-lab | naked-pi. CAREFUL privilege: a filter starting with `-` or holding `-w` is refused on the board | other naked-pi movers |
| A13 | rf-lab fixtures to tests/fixtures/rf-lab | modules/rf-lab/fixtures, devenv.nix, flake-modules/rf-beacons-rs.nix | none (checks only); rf-beacons-parity | A12, C8b |
| A15 | done (PR 1053, as R8-U16: one `generations = 4` in modules/core/boot.nix): boot.nix and windows-dual-boot.nix reviews (PR 1014): one `configurationLimit`, not boot.nix's 4 against windows-dual-boot.nix's 5 | modules/core/boot.nix, modules/hardware/windows-dual-boot.nix | msi and asus (to 4) or the systemd-boot hosts (to 5); asus deploys only while the paddock agent is not measuring | A7, A16, A19, AS7, every other mover of those hosts |
| A16 | boot.nix review (PR 1014): kernel and filesystem settings apart from the loader, one file per concern | modules/core/boot.nix, a new file in modules/core | none expected; import order can reorder, parity decides | A7, A15 |
| A17 | automation.nix review (PR 1014): the Home Manager backup cleanup, which reads `home-manager.users.${username}` (:12), moves into modules/home, leaving gc and the autoUpgrade ban | modules/core/automation.nix, modules/home | none expected, parity decides | A7, D3, D5 |
| A18 | done (PR 1022: `min-free` and `max-jobs` are pi-sd-image defaults; the rest with R8-U10 to R8-U14, PR 1053) | modules/hardware/pi-sd-image.nix, hosts/black-pi/configuration.nix | none | |
| A19 | done (PR 1022): `efiSysMountPoint` read from `boot.loader.efi` | modules/hardware/windows-dual-boot.nix | none | |
| A20 | rf-lab role review (PR 1014): the "SE" regdom (:27-29) a value the modprobe text is rendered from; the heavy-tool assertion (:54-56) by package, not a name regex | modules/roles/rf-lab.nix | naked-pi (modprobe text) | A2, A8, A12, A18 |
| A21 | done (PR 1022, and PR 1053 with R8-U20): black-pi's journald `SystemMaxUse` and msi's `nix.gc.dates` are plain values; msi's `nix.optimise.dates` mkForce stays until modules/core/automation.nix sets it with mkDefault, which R8-U20 does | hosts/msi-ms7758/configuration.nix, modules/core/automation.nix | none | R8-U20 (fold in) |
| A22 | done: R1 (comments 7279160754, 7279187527), overall 7; its rows are U1 to U6 | none | none | none |
| U1 | done (PR 1065, superseding PR 1046): R1: delete the dead touchpad block, with U5 | modules/roles/laptop.nix | lenovo, acer (desktop specialisation) | A7, A8, A9, any other lenovo or acer mover |
| U3 | done (PR 1065, superseding PR 1046): R1: thermal.nix's sleep-target hooks dropped | modules/hardware/thermal.nix | acer | A10, any acer mover |
| U5 | done (PR 1065, superseding PR 1046): R1, inferred: drop `hardware.acpilight` | modules/roles/laptop.nix | lenovo, acer | as U1 |
| U6 | done (PR 1065, superseding PR 1046): R1: no-suspend drops restated logind defaults and turns sleep off through `systemd.sleep.settings`, with an enable option | modules/core/no-suspend.nix | lenovo, acer, msi, asus, black-pi | every mover of those hosts |
| WD-1 | done (PR 1065): PR 1045's review: the watchdog option sat in modules/core/no-suspend.nix; now modules/core/hang-watchdog.nix | modules/core/hang-watchdog.nix, modules/core/no-suspend.nix | none | |
| WD-2 | done (PR 1065): PR 1045's review: no gate tested the watchdog values; scripts/test-power-roles.py checks them per host through the gate probe | scripts/test-power-roles.py, scripts/gate-probe.nix | none (checks only) | |
| R8-U7 | R8 (U7, U8, U9): the cliTools options beside factum.nix and nix-audit.nix as `mkEnableOption`, the pin rows dropped, one probe check of which hosts get the tools; with D3 | modules/programs/cli/cli-tools, modules/programs/cli/factum.nix, modules/programs/cli/nix-audit.nix | none for the options; D3's reorder | D3 (owns it), D24 |
| R8-U10 | done (PR 1053): R8 (U10, U11, U12, U14), the rest of A18: one set of Pi defaults in pi-sd-image.nix as mkDefault (`max-free`, journald, cores and `generic-extlinux-compatible.configurationLimit`, so black-pi stops keeping 20 extlinux generations on its card), `cut` by store path, `hardware.enableRedistributableFirmware` instead of the not-detected import, a probe check for both Pis | modules/hardware/pi-sd-image.nix, hosts/black-pi/configuration.nix, hosts/naked-pi/configuration.nix, a scripts/ test | black-pi (extlinux limit 20 to the default, activation script), naked-pi | A12, C6, R8-U17, other Pi movers |
| R8-U13 | done (PR 1053: `sam.hardware.piSdImage.enable` and `sam.hardware.windowsDualBoot.enable`): R8 (U13): enable options for pi-sd-image and windows-dual-boot, set by the hosts; a change of the hardware convention | both modules, the black-pi, naked-pi, msi and asus host files, modules/roles/rf-lab.nix, scripts/test-dual-boot.py, docs/new-host.md | none expected, parity decides | A15, R8-U10, R8-U15, AS7 |
| R8-U15 | answered, kept (PR 1053): upstream adds the `mirroredBoots` entry itself with `device = "nodev"`, so the mkForce stays and its comment says why. R8 (U15): drop `device = "nodev"` and the `mirroredBoots` mkForce; set `mirroredBoots` plainly | modules/hardware/windows-dual-boot.nix | msi, asus possibly; parity decides, scripts/test-dual-boot.py stays green | A15, AS7, R8-U13 |
| R8-U17 | done (PR 1053): R8 (U17, U18, U19): black-pi's ticket and history comments and the :29 fragment cut; `nix.settings` merged | hosts/black-pi/configuration.nix | none | R8-U10, C6 |
| R8-U20 | done (PR 1053): R8 (U20), with A21's rest: the gc and optimise window derived from `sam.fleet.hosts.<host>.power`, automation.nix's optimise at mkDefault, msi's calendars and mkForce dropped | modules/core/automation.nix, modules/core/power-schedule.nix or modules/roles/runtime-host.nix, hosts/msi-ms7758/configuration.nix | msi if the calendar differs; asus gains an in-window schedule | A7, AS rows, any other msi host-file PR |
| R8-U22 | R8 (U22): one home-relative trustedDirs option instead of the copies on lenovo, acer, msi and asus | modules/programs/cli/herdr/options.nix or modules/programs/cli/claude-code/options.nix, the lenovo, acer, msi and asus host files, scripts/gate-probe.nix | none expected, parity decides | D22, every host-file PR on those hosts |
| R8-U23 | done (PR 1053: `homelab.ollama.createdModels`): R8 (U23): msi's factum Modelfile as a typed ollama-host option | modules/homelab/ollama-host.nix, hosts/msi-ms7758/configuration.nix | msi unless it renders the same | AS rows, R8-U20 |
| RH-1 | done (PR 1049): R10 (1): rf-lab owns its boundary: an assertion inside modules/rf-lab on `sam.rfLab.enable` without the rf-lab role; base.nix drops its regex guard; rf-lab.nix stops importing base.nix | modules/roles/base.nix, modules/rf-lab/default.nix, modules/roles/rf-lab.nix | none (assertions) | other base.nix and rf-lab PRs |
| RH-3 | done (PR 1049): R10 (3): the check stops pinning nixpkgs' zram default, names its seed host, adds the missing seeds | flake-modules/resource-hygiene-check.nix | none (checks only) | |
| RH-4 | done (PR 1049): R10 (4): base.nix's message ticket and restating comment | modules/roles/base.nix | none | RH-1 |
| RH-5 | done (PR 1049; `documentation` moved to modules/core/packages.nix): R10 (5): `MaxRetentionSec` at mkDefault; `documentation` named where it sits | modules/core/resource-hygiene.nix | none (a priority change) | |
| RH-6 | done (PR 1054, as RH2-4): R10 (6): deploy-target.nix out of homelab/, since every host gets it | modules/core/deploy-target.nix, modules/roles/base.nix | none expected | RH-1 |
| RH2-1 | done (PR 1054): R12 base.nix (1): the theme enables Stylix on `sam.desktop.enable`, so no role forces it off; the mkForce in runtime-host.nix and rf-lab.nix gone | modules/themes/Catppuccin/default.nix, modules/roles/rf-lab.nix, modules/roles/runtime-host.nix | black-pi (its headless Stylix leaves); deployed 30 Nov | |
| RH2-2 | R12 (2): the stale rows (resource-hygiene.nix, kernel-hardening.nix, resource-hygiene-check.nix, packages.nix's `documentation` block, base.nix, a row for rf-lab-boundary-check.nix): this update | docs/modernization.md | none (markdown only) | other docs/modernization.md PRs |
| RH2-3 | R12 base.nix (3): role base wired once: the base.nix import dropped from embedded.nix, homelab-agent.nix, homelab-server.nix and runtime-host.nix (hosts.nix gives every host role base, nixos-configurations.nix asserts it) | modules/roles/embedded.nix, modules/roles/homelab-agent.nix, modules/roles/homelab-server.nix, modules/roles/runtime-host.nix | none expected (path imports are deduplicated); parity decides | D24, any other modules/roles PR |
| RH2-4 | done (PR 1054), as RH-6: deploy-target.nix to modules/core/ | modules/core/deploy-target.nix, modules/roles/base.nix | none | |
| RH2-5 | done (PR 1054): R12 check (5): the check refuses only an unbounded `MaxRetentionSec` (unset, zero, `infinity`), so a host may override the mkDefault; seed 1 breaks it with `infinity` | flake-modules/resource-hygiene-check.nix | none (checks only) | |
| FL-D1 | in flight (PR 1132): fleet.nix review (1), the coordinator's rewrite (the fleet stays a typed Nix declaration, never JSON): the text-parsing pair lint deleted; its scan of every tracked file for a listener's address:port runs in scripts/test-fleet-contract.py on the gate probe's evaluated pairs; the one pair rule Nix can hold, one endpoint per host, port and protocol, is an assertion in fleet.nix | modules/core/fleet.nix, scripts/test-fleet-contract.py, devenv.nix | none (identical values); parity decides | every other fleet.nix PR (A5, B20, W-D4, W-D9, FL-D3 to FL-D9), AS4 |
| FL-D3 | fleet.nix review (3): each store-cache listener admits its real callers (the other cache hosts for an awake cache, the store-upload receiver for a sleeping one), and the :137-138 comment fixed | modules/core/fleet.nix, scripts/seventh-host-check.py, possibly modules/core/store-upload.nix | lenovo, acer, msi, asus (their listener rules). CAREFUL firewall: `iptables-save` before and after on the four, one substitution on lenovo from acer and one store-upload pull on acer from msi | A5 (fold in), AS4, other movers of those hosts |
| FL-D4 | in flight (PR 1132): fleet.nix review (4): one Sunshine base port in fleet.nix, the public entries derived from it and one offsets list; gaming.nix sets `services.sunshine.settings.port` from it and drops its offsets and equality assertion | modules/core/fleet.nix, modules/specialisations/gaming.nix | none expected; the asus gaming entry if sunshine.conf changes | AS4, A15, other asus movers, FL-D1 |
| FL-D5 | done (PR 1088): fleet.nix review (5): the top-level `loki` and `edgeMetrics` options dropped, readers on `listeners.loki` and `listeners.edge-metrics`, edge.nix's tautological assertion gone | modules/core/fleet.nix and their readers (loki.nix, journal-collector.nix, alloy-otlp.nix, prometheus.nix, shipping-metrics.nix, edge.nix, hosts/black-pi/configuration.nix, flake-modules/loki-check.nix, the pair lint, scripts/test-fleet-contract.py) | none (identical values) | FL-D1, W-D9, B20, C11 (PR 1092). Parity on PR 1088: lenovo, acer, msi and asus move, only by the platform_record.py comment that names the listener |
| FL-D6 | done (PR 1088): fleet.nix review (6): `deployer` and `edge` typed as fleet host names, `lanCidr` a CIDR `strMatching`, the octet range tightened, and one assertion that host addresses lie inside `lanCidr` | modules/core/fleet.nix | none | FL-D1, FL-D9 |
| FL-D7 | fleet.nix review (7): the SSH port stated once, fleet.nix's public entry and modules/core/services.nix reading one value | modules/core/fleet.nix, modules/core/services.nix | none | AS4, FL-D1 |
| FL-D8 | fleet.nix review (8): the ticket, restating and status comments cut (:1, :63, :69-70, :137-138, :346-347, :357, :378, :402-403) | modules/core/fleet.nix | none | FL-D1 and every other fleet.nix PR |
| FL-D9 | fleet.nix review (9): `defaultText` on the derived options; the `public` shape and `quiet` invariants as assertions beside the schema | modules/core/fleet.nix, modules/core/network.nix, modules/core/power-schedule.nix | none | AS4, FL-D1, FL-D6 |
| A14 | in part: modules/roles (PR 1038) and modules/rf-lab (PR 1048); the lane's other folders are not swept: comment and dead-code sweep of the lane's folders: remove comments (CLAUDE.md, Comment Ban), fix the statix and deadnix findings of the lane's .nix files, and lower the comment-ban-baseline.json entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane B: modules/homelab (outside monitoring/), modules/workers

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| B1 | done (PR 1000): readers of `homelab.ntfy.port` take `sam.fleet.ntfy.port`; drop the redundant option | modules/homelab/ntfy.nix, modules/homelab/cluster-watchdog.nix, modules/homelab/journal-collector.nix, modules/homelab/tailscale.nix | none. CAREFUL firewall (ntfy.nix opens the port): parity same | B3, B11 |
| B2 | done (PR 1015: 8081, 3000, 9000, 9090 and 9093 read from their owners; PR 1067, the C7 PR superseding 1057: edge.nix reads `sam.fleet.otlpPort` for 4318, and 12345 is `homelab.alloy.port`, which journal-metrics reads through `homelab.alloy.url`) | modules/homelab/edge.nix, modules/homelab/open-webui.nix, modules/homelab/authentik.nix, modules/homelab/cluster-watchdog.nix | none | |
| B3 | done (PR 1040): one OnFailure pager (`homelab.failurePages`, modules/homelab/failure-pages.nix) for caddy, journal-collector and loki; tailscale pages `sam.fleet.pageUrl`; cluster-watchdog pages its `homelab.clusterWatchdog.topic` on `sam.fleet.ntfy.url` | modules/homelab/edge.nix, modules/homelab/journal-collector.nix, modules/homelab/loki.nix, modules/homelab/tailscale.nix, modules/homelab/cluster-watchdog.nix | none if unit text is kept; else acer, black-pi, lenovo. CAREFUL tailscale on lenovo: `just dry-activate lenovo` shows no tailscaled restart, then one test page. | B1, B2, C5, C11, B20 to B23 |
| B4 | one Postgres dump helper for authentik, exec-pool and the off-host pull | modules/homelab/authentik.nix, modules/homelab/exec-pool.nix, modules/homelab/authentik-offhost.nix | none if script text is kept; else acer, lenovo. CAREFUL state: authentik-backup-check, exec-pool-db-check, then `pg_restore --list` of the next dump | B7, C2b |
| B5 | done (PR 1069, superseding PR 1059: modules/homelab/sqlite-backup.nix and sqlite-backup.py, with W1 and LG-1): one SQLite backup script for open-webui and llm-gateway | modules/homelab/open-webui.nix, modules/homelab/llm-gateway.nix, modules/homelab/sqlite-backup.py | acer. CAREFUL state: run both backups once and restore-compare | B9, other acer movers |
| B6 | done (PR 1017): nav-metrics gets an enable like shunt-metrics, defaulting to true so no host file changes; nav-metrics and shunt-metrics each build their units from one local collector command and one sandboxed serviceConfig base | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix | none; nixos-textfile-check, grafana-dashboards-check | C2, S2 |
| B7 | exec-pool into modules/homelab/exec-pool/, one conninfo, one runner secret declaration | modules/homelab/exec-pool*.nix, modules/workers/execution-pool.nix, hosts/msi-ms7758/exec-pool.nix, hosts/acer-swift/configuration.nix | none. CAREFUL DB, secrets: exec-pool-db-check, the same `sops.secrets` set (parity same) | B4, B15, B16, any acer or msi host-file PR, W-D16, C2b |
| B8 | delete exec-pool-legacy-sessions once its counters read zero on acer and msi | modules/homelab/exec-pool/ | acer, msi. CAREFUL state: the counter at zero is the precondition | B7 |
| B9 | llm-gateway.toml rendered with `pkgs.formats.toml`; no regex secret extraction, no hand schema | modules/homelab/llm-gateway.nix, modules/homelab/llm-gateway.toml, modules/homelab/llm-gateway-asus.nix, modules/homelab/llm-gateway-asus.toml | acer. CAREFUL secrets: llm-gateway-asus-check, the same `sops.secrets` names, then a gateway request through the edge (verify-service) | B5, other acer movers, AS2 |
| B10 | adguardhome's sandbox test to a flake check | modules/homelab/adguardhome.nix, a new flake-modules check file | lenovo (system.checks leaves the toplevel). CAREFUL DNS: `just dry-activate lenovo` shows no adguardhome restart; `dig` through AdGuard after deploy | B14, other lenovo movers, C8b |
| B11 | in part (PR 1067, the C7 PR superseding 1057: the fragment and the listen port as `homelab.alloy.port`); left: journal-collector folded with journal-metrics, imported and enabled by the homelab-agent and homelab-server roles; node-exporter, nav and shunt imports likewise; the alloy listen port (12345, B2's remainder) a read-only option; under the alloy decision (C7) journal-collector's config becomes one fragment of the host's single alloy | modules/homelab/journal-collector.nix, modules/homelab/journal-metrics.nix, modules/roles/homelab-agent.nix, modules/roles/homelab-server.nix, the host files of every host but naked-pi | none expected; import depth can reorder, parity decides. Runs alone (those host files) | everything |
| B12 | native-otel-relay enable option (default from `sam.profile.nativeOtel`) | modules/homelab/native-otel-relay.nix | none. CAREFUL secrets | W-D7 |
| B13 | split into AS2 to AS6 (the asus review): asus host detail into modules | hosts/asus-b460m/configuration.nix, modules/homelab/ollama-host.nix, modules/hardware | see AS2 to AS6 | see AS2 to AS6 |
| B14 | lenovo DNS rewrites derived from `sam.fleet.edge` | modules/homelab/adguardhome.nix, hosts/lenovo-21CB001PMX/configuration.nix | none required. CAREFUL DNS: parity same, else stop | B10 |
| B15 | execution-pool lane wrappers to a pkgs/ package with tests | modules/workers/execution-pool.nix, pkgs | acer, msi (guests); execution-pool-vm owed to an admitted builder | B7, B16, W-D1 to W-D3, W-D13, W-D16 |
| B16 | split into W-D6 (adapter config behind a gate) and W-D4 (stop reading hosts/msi-ms7758/exec-pool.nix) | modules/workers/default.nix, hosts/msi-ms7758 | see W-D4, W-D6 | see W-D4, W-D6 |
| B17 | in progress: part 1 done (modules/workers/core/firewall.nix, modules/workers/core/jump-hosts.nix; parity same), the rest (lifecycle, guest, egress, records, options) owed. workers/core.nix split into five or six files by concern, no content change; after WC-D1 to WC-D3 | modules/workers | none expected; import depth can reorder, parity decides | B15, B16, B18, W-D3, W-D6, C2b, every WC row |
| B18 | codex-auth refresh program to its own Python file under ruff | modules/workers/codex-auth.nix | acer. CAREFUL secrets: one refresh run after deploy | B16, other acer movers, W-D1, W-D2, W-D8 |
| B20 | done (PR 1073; the remainder NT-1 to NT-5 in the ntfy closing PR): ntfy.nix review (PR 1000): the port as a `sam.fleet.listeners` entry (a scoped rule) instead of `allowedTCPPorts` on every interface, with `auth-default-access` stated or tightened; `baseUrl` defaulted from `sam.fleet.ntfy.url`; the header and log-override comment trimmed | modules/homelab/ntfy.nix, modules/core/fleet.nix | lenovo (firewall rule). CAREFUL firewall: `iptables-save` on lenovo before and after, then one page each from acer and black-pi | B3, A5, AS4, W-D9, other lenovo movers |
| B21 | done (#1115; lenovo dry-activate and deploy owed): tailscale.nix review (PR 1000): an enable option (import no longer turns it on); the bash autoconnect onto upstream `authKeyFile`/`extraUpFlags` where they serve; `restartIfChanged = false` stated or dropped; the essay comments cut | modules/homelab/tailscale.nix, modules/roles/homelab-server.nix | lenovo. CAREFUL secrets, firewall, tailscale on lenovo: `just dry-activate lenovo` shows what restarts, and the tailnet answers after deploy | B3, B11, B22, other lenovo movers |
| B22 | cluster-watchdog.nix and journal-collector reviews (PR 1000): cluster-watchdog gets an enable; its topic option `homelab.clusterWatchdog.topic` (B3) under that enable | modules/homelab/cluster-watchdog.nix, modules/homelab/journal-collector.nix, modules/roles/homelab-server.nix | lenovo (journal-collector config) | B2, B3 first; B11, B21, B23 |
| B23 | journal-collector review (PR 1000): the 24-line header cut to the allowed kinds; lenovo's alloy swap cap and its assertion (hosts/lenovo-21CB001PMX/configuration.nix:30, :162) into journal-collector.nix; journal-metrics imports node-exporter instead of only asserting it | modules/homelab/journal-collector.nix, modules/homelab/journal-metrics.nix, hosts/lenovo-21CB001PMX/configuration.nix | none expected, parity decides | B2, B3, B11, B22, any other lenovo host-file PR, C2b |
| B24 | nav-metrics review (PR 1017, finding 2): a gate-probe case with `homelab.navMetrics.enable = false` | scripts/gate-probe.nix and scripts/test-nav-metrics.py, as scripts/test-shunt-metrics.py reads `shuntMetrics.enable` (gate-probe.nix:723-733) | none (checks only) | any other gate-probe PR |
| B25 | nav-metrics and shunt-metrics review (PR 1017, findings 3, 4): nav-metrics' `collector` takes `out` like shunt-metrics'; `sandboxed` renamed for what it holds (for example `oneshotBase`) in both | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix | none | C2b |
| B-E1 | done (PR 1067: edge.nix reads `sam.fleet.otlpPort`): R1 edge (1): edge.nix reads alloy's read-only OTLP port (AO-1) instead of 4318 | modules/homelab/edge.nix, modules/homelab/monitoring/alloy-otlp.nix | none | AO-1 (with), B19, W-D7 |
| B-E2 | R1 edge (2) with K4: authentik.nix declares read-only metrics addresses; edge.nix reads them | modules/homelab/authentik.nix, modules/homelab/edge.nix | none | K3, B4, B-E1 |
| B-E4 | R1 edge (4): `homelab.edge.enable`, defaulting to the fleet's edge host | modules/homelab/edge.nix | none | B-E1, B-E2 |
| B-E5 | R1 edge (5): the OTLP allow-list from the fleet's address helper; after W-D9 | modules/homelab/edge.nix | acer | W-D9 first |
| W1 | done (PR 1069): R1 open-webui (1) with R3's LG-1: a backup of an empty or shrunk database does not rotate good archives away, with a fixture test; carried by B5 | the backup scripts, a scripts/ test | acer | B5 (fold in), B9 |
| W2 | R1 open-webui (2): tar the upload list that was counted; in B5 | modules/homelab/sqlite-backup.py | acer | B5 |
| W4 | R1 open-webui (4): one state-path binding | modules/homelab/open-webui.nix | none | B5 |
| W5 | R1 open-webui (5): `restartUnits` on the env template | modules/homelab/open-webui.nix | acer. CAREFUL secrets | B9 |
| W6 | R1 open-webui (6): an enable option, the domain from one place shared with edge.nix | modules/homelab/open-webui.nix, hosts/acer-swift/configuration.nix | none | B-E4 |
| W7 | R1 open-webui (7): the backup unit's sandbox | modules/homelab/open-webui.nix | acer | W1, B5 |
| B-C3 | R1 cluster-watchdog (4): a rule for the heartbeat's absence, or the heartbeat dropped | modules/homelab/cluster-watchdog.nix, modules/homelab/monitoring/loki-rules | black-pi or lenovo | B22 |
| B-C4 | R1 cluster-watchdog (5): `DynamicUser` and a sandbox instead of root | modules/homelab/cluster-watchdog.nix | lenovo | B22 |
| K1 | done (PR 1024): R1 authentik (1): the backup refuses to rotate the dumps of an empty or shrunk database | modules/homelab/authentik.nix | acer | |
| K3 | R1 authentik (3): the identity provider's unit hardening, the backup unit's too | modules/homelab/authentik.nix | acer. CAREFUL: sign in through the edge after deploy | B4, B-E2 |
| K5 | R1 authentik (5), R3's LG-5: one trusted-interfaces assertion in modules/core/network.nix instead of five copies | modules/core/network.nix and the five modules | none (assertions) | AS4, A5, W-D9, B20, B9 |
| K6 | R1 authentik (6): `pullKey` from `sam.fleet.deployer` | modules/homelab/authentik.nix | none | B4 |
| K7 | R1 authentik (7): Python from the package's passthru, not list position | modules/homelab/authentik.nix | none | |
| K8 | R1 authentik (8): `homelab.authentik.enable`, set in acer's host file | modules/homelab/authentik.nix, hosts/acer-swift/configuration.nix | none | W6, B-E4 |
| NS1 | R1 nav and shunt (1): a static user with `CAP_DAC_READ_SEARCH` and the exporter hardening set | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix, docs/shipping.md | lenovo, acer, msi, asus | B25, C2b, B11 |
| NS2 | R1: retired guest files aged out by tmpfiles in both; the activation script gone | both modules, modules/homelab/monitoring/rules/shunt.yaml, modules/homelab/monitoring/rules/tests/shunt.yaml | lenovo, acer, black-pi | NS1, C2b |
| NS3 | R1: one collector function for both modules' units and timers, extending C2b | both modules | none if byte-identical | C2b, B25 |
| N1 | R1 nav (2): nav-metrics reads the in-window trashed homes, as shunt-metrics does | scripts/nav-metrics.py, scripts/test-nav-metrics.py | lenovo, acer, msi, asus | NS1, B24 |
| N2 | R1 nav (3): `homelab.navMetrics.enable` defaults to `sam.profile.devTools`; B11's precursor | modules/homelab/nav-metrics.nix | none | B11, B24 |
| N3 | R1 nav (8): the docs name msi's slots too | docs/monitoring.md, docs/shipping.md | none (markdown) | N1 |
| B-S1 | R1 shunt (3, 8): the compaction-window info series apart from `shuntMetrics.enable`; the header trimmed | modules/homelab/shunt-metrics.nix, modules/homelab/monitoring/node-exporter.nix | msi, asus | C2, C2b, NS2 |
| LG-1 | done (PR 1069; scripts/test-sqlite-backup.py): R3 (1, 10): the llm-gateway backup refuses a dump below the newest kept one, with a fixture test; folded into W1, carried by B5 | modules/homelab/sqlite-backup.py, modules/homelab/llm-gateway.nix | acer | B5, B9 |
| LG-4 | R3 (9): hardening of the gateway and backup units | modules/homelab/llm-gateway.nix | acer | B9, B5 |
| WC-D1 | done (PR 1107; scripts/test-workers-eval.py check_blocked): workers/core.nix review (1): guest isolation in its own unit that swaps the jump with no gap and never opens on failure, matching the instances' own veths | modules/workers/core.nix, scripts/test-workers-eval.py | acer, msi. CAREFUL firewall | B17, every other WC row |
| WC-D2 | done (PR 1138; scripts/test-workers-eval.py check_activation): workers/core.nix review (2): `known_hosts` written to a temporary file and moved into place | modules/workers/core.nix | acer, msi, asus | B17 |
| WC-D3 | done (PR 1138; scripts/test-workers-eval.py check_busy_agents): workers/core.nix review (3): the busy-agent pattern from `cfg.agents.*.command` | modules/workers/core.nix, scripts/test-workers-eval.py | acer, msi | B17, WC-D1 |
| WC-D4 | done (PR 1147; parity same): comment half superseded by the comment ban (CB-2 part 2), which deletes these comments; description fixes remain. Was: workers/core.nix review (6, 7): comment and description fixes outside `''` bodies | modules/workers/core.nix | none | B17 |
| WC-D5 | done (PR 1156; parity same): workers/core.nix review (8, part of 9): dedupe with byte-identical output, `paths` typed | modules/workers/core.nix | none if byte-identical | B17, C2b |
| WC-D6 | done (PR 1158; scripts/test-workers-eval.py, the prepare unit): workers/core.nix review (5): retire, prepare and key generation in a oneshot before every `container@` | modules/workers/core.nix, scripts/test-workers-eval.py | acer, msi, asus. CAREFUL state | B17 |
| WC-D7 | done (PR 1167; scripts/test-workers-eval.py check_dock_options and the lock-lane fleet cases): `sharedLocks`, `records.program`, `records.recorder`, `dock`, `parkedSessions` set by the adapters; `parkedSessions` goes off when modules/homelab/exec-pool-legacy-sessions.nix is retired, and gcroots/dev-env-sessions/parked is then removed once. Was: workers/core.nix review (4, part of 9): the fleet coupling set by default.nix and execution-pool.nix as options | modules/workers/core.nix, modules/workers/default.nix, modules/workers/execution-pool.nix | none if identical | B17, B7, B15, every W-D row |
| W-D1 | done (PR 1032, superseding PR 1013): the two safety findings of the workers/default.nix review: (1) the SSH-key half: the host user's SSH key never bound into a guest (:686-689, :608-610), with an assertion refusing `~/.ssh` paths in `credentials`; (2) one path-only odd-path guard, monitoring's, in front of the anthropic, llm-gateway and openai routes (:792-803, :853-899) | modules/workers/default.nix, scripts/test-workers-eval.py, scripts/test-codex-egress.py | acer, msi (dev-env-egress.Caddyfile and its unit, from (2)); deployed to both after merge. CAREFUL tokens: workers-eval-test, codex-egress-test, then one Claude and one Codex call from a slot | B15, B16, B17, B18, every other W-D row |
| W-D2 | workers review (2), the remainder after W-D1: GitHub's whole-URI `@odd` (:109) onto W-D1's guard, or kept with the reason (a query may carry `//` or `%2f`) | modules/workers/default.nix, scripts/test-codex-egress.py, scripts/test-workers-eval.py | acer, msi (dev-env-egress.Caddyfile and its unit). CAREFUL tokens: rerun the egress tests, execution-pool-vm owed to an admitted builder, one Claude and one Codex call from a slot after deploy | W-D1, W-D3, B15, B16, B18, every other W-D row |
| W-D3 | workers review (3): GitHub egress (site, filter route, push site, push-filter unit, token prepare, gh path unit) to a new `github-egress` file in modules/workers with `signed` and `graphqlMatcher` helpers; fleet mode an explicit argument, not a pseudo-instance; `@adminRepo` dropped | modules/workers/default.nix, a new `github-egress` file in modules/workers | none if the Caddyfile stays byte-identical (hard); else acer, msi (Caddyfile, egress unit). CAREFUL tokens, firewall (port 4190): test-workers-eval.py, then a slot push and PR create on acer and on msi | W-D2, W-D4, B15, B16, B17, every other W-D row |
| W-D4 | workers review (4), B16 part 2: the remote slot count declared once in modules/core/fleet.nix (a per-host `poolSlots` or a field on the github-egress listener), read by msi's exec-pool.nix and by default.nix | modules/workers/default.nix, modules/core/fleet.nix, hosts/msi-ms7758/exec-pool.nix, scripts/test-workers-eval.py | none (the value stays 4) | B7, W-D3, any other modules/core/fleet.nix PR, every other W-D row |
| W-D5 | workers review (5): delete `shutdownNotice` with gaming.nix:83 and its test-workers-eval.py case (or derive the time from `sam.powerSchedule.poweroff`); the Herdr hook and restart notice to a new `herdr-surface` file in modules/workers | modules/workers/default.nix, modules/specialisations/gaming.nix, scripts/test-workers-eval.py, a new `herdr-surface` file in modules/workers | none | the AS rows (the review named B13, now split into them), W-D3, every other W-D row |
| W-D6 | workers review (6), B16 part 1: the adapter's `services.devEnvironments` values behind `mkIf (dev.instances != {} || dev.retired != [])`, `user` and `uid` kept unconditional for lenovo's jumpHosts; the herdr-machines and jumpHosts assertions (:1092-1104) to a flake-level check or flake-modules/hosts-option.nix; the :271 comment | modules/workers/default.nix, flake-modules/hosts-option.nix or a check file | none. CAREFUL lenovo's ssh_config: parity must say same | B17, W-D1, W-D5, every other W-D row |
| W-D7 | workers review (7): a read-only `port` on native-otel-relay read by default.nix:973-975, mcp.nix:43 and codex instead of the 4319 literal | modules/homelab/native-otel-relay.nix, modules/workers/default.nix, modules/programs/cli/claude-code/mcp.nix, modules/programs/cli/codex/default.nix | none | B2, B12, D4 (codex), D12 to D20 (mcp.nix), every other W-D row |
| W-D8 | workers review (8): the gh token from `gh auth token --hostname github.com` with GH_CONFIG_DIR at the credential, not awk over hosts.yml (:289-302) | modules/workers/default.nix | acer (prepare script). CAREFUL tokens: one signed REST call from a slot after deploy | W-D3, B18, every other W-D row |
| W-D9 | workers review (9): `refsHeld` and the `ghServes` assertion (:1136) count running instances only; drop the `sops.secrets ? claude_oauth_token` test (:806) for `hostSecrets.enable`; one address helper from fleet.nix for `fleetFrom` (:96-102) and network.nix:31 | modules/workers/default.nix, modules/core/network.nix or modules/core/fleet.nix | none | W-D3, B2, AS4, every other W-D row, B20 |
| W-D10 | superseded by the comment ban (PR 1077), which deletes these comments. Was: workers review (10): comment fixes outside `''` bodies at :271, :721-723, :110, :931-932, :665 and the host names at :83, :88, :92, :678, :827; the Caddy `#` lines (:40, :117, :119, :144, :150) stay, since they move the Caddyfile | modules/workers/default.nix | none | W-D3, W-D5 (same lines), every other W-D row |
| W-D11 | workers review (11), the remainder after PR 1032 (which removed the five aliases): the internal `sam.workers.guestModules` renamed (for example `sam.workers.fleetHome`), so one `guestModules` name is left | modules/workers/default.nix, flake-modules/nixos-configurations.nix, hosts/acer-swift/configuration.nix, scripts/seventh-host-probe.nix, docs | none. Runs alone: it touches nixos-configurations.nix | everything |
| W-D12 | workers review (12): `records.kinds` from `lib.importJSON` of metrics/records.json (the `guest` kinds); the source regex in scripts/test-guest-records.py dropped | modules/workers/default.nix, scripts/test-guest-records.py | none if the order is kept; else acer, msi (records unit argv) | W-D3, every other W-D row |
| W-D13 | workers review (13): `PATCH /repos/<held>/pulls/N` through the push filter so a slot edits only its own task's PR, or the gap stated in the `ownRefs` description; enforcing it is the coordinator's call | modules/workers/default.nix, pkgs/exec-pool-push-filter | acer, msi. CAREFUL tokens | W-D3, B15, every other W-D row |
| W-D14 | workers review (14): the no-verify guard (:366-382) described as advisory, the server-side filter and the scheduled gate named as the controls, or its pattern extended | modules/workers/default.nix | none for the comment; acer and msi guests if the script changes | W-D10, every other W-D row |
| W-D15 | workers review (15): the guest Claude pin (:477-500) to a pkgs/ package or the flake overlay, the selection kept here | modules/workers/default.nix, pkgs, the flake overlay | none if the derivation is identical | W-D3, W-D5, every other W-D row |
| W-D16 | workers review (1), the half PR 1013 left: the `gh-hosts.yml` login bound only into an instance that lists it, not every instance without `egress.github.repos`; with it PR 1013's owed follow-ups: the key text at docs/records/execution-pool-credentials.md:22, the now-redundant `id_ed25519` assertion at modules/workers/execution-pool.nix:364, and the guests' `ServerAliveInterval` at modules/workers/default.nix:545 with its comment (no guest holds an SSH key; removing it moves every guest) | modules/workers/default.nix, modules/workers/execution-pool.nix, scripts/test-workers-eval.py, docs/records/execution-pool-credentials.md | none expected (no instance without repos exists; parity decides). CAREFUL tokens | after W-D1; every other W-D row, B15, B7 |
| B19 | in part: codex-auth.nix and execution-pool.nix (PR 1036); in flight: modules/homelab (PR 1056) and modules/workers' comments under the comment ban (PR 1077); comment and dead-code sweep of the lane's folders: remove comments (CLAUDE.md, Comment Ban), fix the statix and deadnix findings of the lane's .nix files, and lower the comment-ban-baseline.json entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab (outside monitoring/), modules/workers | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane C: modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| C1 | done (PR 1002): prometheus.nix: ports from listeners, one static_configs builder for node and GPU jobs, shared readDir helper | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/dashboards.nix | none | A5, AS4 |
| C2 | node-exporter: gpu-exporter imported explicitly; textfile writer as a oneshot unit | modules/homelab/monitoring/node-exporter.nix, modules/homelab/monitoring/gpu-exporter.nix | lenovo, acer, msi, asus, black-pi; nixos-textfile-check | B6, every other mover, C2b |
| C3 | done (PR 1001): shipping-check cases from Nix data to rules/tests YAML; its remainder is S4 | flake-modules/shipping-check.nix, modules/homelab/monitoring/rules/tests | none (checks only) | C4, C8 |
| C4 | homelab.nix placeholder rendering replaced by generated rules as in shipping.nix | modules/homelab/monitoring/rules | black-pi; promtool tests in monitoring-check | C3, S1 to S4 |
| C5 | loki-rules beside modules/homelab/loki.nix | modules/homelab/monitoring/loki-rules, modules/homelab/loki.nix | none if the store directory name is kept | B3, C11 |
| C6 | done (PR 1043, PR 1092): one `homelab.monitoring.server.enable`, declared in modules/homelab/monitoring/server.nix, over prometheus, alertmanager, grafana | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/alertmanager.nix, modules/homelab/monitoring/grafana.nix, hosts/black-pi/configuration.nix | none. CAREFUL state (TSDB, Grafana): parity same is required | C1, C11, C13, C14 |
| C7 | done (PR 1067, superseding PR 1057: modules/homelab/alloy.nix): the alloy decision (coordinator, 30 Nov): one upstream `services.alloy` instance per host, each module adding a config fragment (journal-collector's journal shipping, alloy-otlp's OTLP intake on acer), instead of alloy-otlp's hand-written second unit; the AO rows close the alloy-otlp review on the way | modules/homelab/monitoring/alloy-otlp.nix, modules/homelab/monitoring/alloy-otlp.alloy, modules/homelab/journal-collector.nix | acer (one alloy unit instead of two); the other journal hosts if journal-collector's unit text changes. CAREFUL secrets, firewall: one OTLP span accepted end to end, rejected without the token | AO-1 to AO-4, B11, other acer movers |
| AO-1 | done (PR 1067): alloy-otlp review (2 to 5): the Prometheus URL from its listener, a read-only OTLP port edge.nix reads (B-E1), `after` the real unit, a restart on a rotated token | modules/homelab/monitoring/alloy-otlp.nix, modules/homelab/monitoring/alloy-otlp.alloy, modules/homelab/edge.nix | acer | C7, B-E1, W-D7 |
| AO-2 | done (PR 1067): alloy-otlp review (6, 7): options and an enable; gate-probe and the dashboards check read Nix values, not the unit's text | modules/homelab/monitoring/alloy-otlp.nix, scripts/gate-probe.nix, scripts/alloy_otlp_argv.py, scripts/monitoring-exposition.sh, scripts/check-grafana-dashboards.py | acer if the config text moves | AO-1, C7 |
| AO-3 | alloy-otlp review (1): alerts for the silent drops, each with a promtool case | modules/homelab/monitoring/rules, docs/alert-runbooks.md | black-pi | C13, other black-pi movers |
| AO-4 | alloy-otlp review (8 to 12, 14): comments to the allowed kinds, PROPOSED labels and the no-op block gone | modules/homelab/monitoring/alloy-otlp.nix, modules/homelab/monitoring/alloy-otlp.alloy | acer | AO-1, AO-2, C7 |
| C-R2 | done (PR 1134, MS-2): `reaches`, `publicOn` and `opens` in lib/firewall.nix; network.nix reads `publicOn` and `opens`, modules/homelab/monitoring/blackbox.nix `reaches`; scripts/test-fleet-contract.py holds the inside-names job to the rendered rules | modules/core/network.nix, lib/firewall.nix, modules/homelab/monitoring/blackbox.nix | none (parity same). CAREFUL firewall | C13, C6 |
| C-R2b | open (PR 1134 review): `reaches`'s listener half (`e.host == caller \|\| elem caller e.from`) is a second statement of what network.nix renders from `from`; one function both read, or network.nix's `served` built from it, without moving a host's rules | lib/firewall.nix, modules/core/network.nix | none expected (parity same). CAREFUL firewall | C-R2, AS4, W-D9 |
| C-R3 | done (PR 1134, MS-1, MS-3): the comment half by the comment ban (CB-2 part 4, PR 1108), grafana.nix's history comment here; the blackbox exporter and probe policy in modules/homelab/monitoring/blackbox.nix | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/blackbox.nix | none (parity same) | C6, C13, C-R2 |
| R-D1 | done (PR 1047): R9 (1): the dashboards check asserts each rendered `node` variable against the fleet | flake-modules/grafana-dashboards-check.nix | none (checks only) | C15, R-D2 |
| R-D2 | done (PR 1047, with R-D3): R9 (2, 3): `multi` and `includeAll` required, the single-select branch and the header wording fixed | modules/homelab/monitoring/dashboards.nix, flake-modules/grafana-dashboards-check.nix, docs/monitoring.md | none on the hosts, parity decides for black-pi | R-D1, C15, C6 |
| R-D4 | optional (R9, R11): a direct test that a non-file `*.json` entry fails `jsonFiles`, on a fixture directory outside modules/homelab/monitoring/dashboards; or closed as not worth its cost | flake-modules/grafana-dashboards-check.nix or flake-modules/monitoring-check.nix | none (checks only) | RD-T, C15, S2, C17, C8b |
| RD-T | R11 dashboards.nix (2): fixtures for the guard's `type != "custom"` and hand-set `options`/`current` branches; optionally the D1 assertion compares `options[].text` too | flake-modules/grafana-dashboards-check.nix | none (checks only) | R-D4, C15, S2, C17, C8b |
| C8 | done (PR 1016), narrowed to what landed: one `x86Checks` option and one `pythonCheck` helper (flake-modules/x86-check.nix): `x86Checks` used by 20 of the 21 `*-check.nix` files (not role-adapters-check.nix), `pythonCheck` by three; 13 lines fewer (+1061/-1074), against the about 150 planned | flake-modules/*-check.nix, flake-modules/x86-check.nix | none (checks only); asus-trial-preflight's drvPath moved by design (script order) | C3, B10, S1 to S4, C14 |
| C8b | `x86Checks` and `pythonCheck` must show their benefit or be inlined again: either the remaining check files adopt them (flake-modules/runtime-host-vm-test.nix, flake-modules/rf-beacons-rs.nix, flake-modules/llm-bench.nix and any other with its own x86 guard or Python scaffold), with the line and duplication counts stated before and after (C8 planned about 150 fewer lines and saved 13), or the two helpers are inlined again. The next whole-unit review of flake-modules decides which, on those numbers | flake-modules/x86-check.nix, flake-modules/runtime-host-vm-test.nix, flake-modules/rf-beacons-rs.nix, flake-modules/llm-bench.nix, flake-modules/*-check.nix | none (checks only); parity decides | A13, C15, S1 to S4, B10, C11, C17, D12, D13 |
| C9 | done (PR 1041): lib/firewall.nix: delete the uncalled `admitsPort` | lib/firewall.nix | none. CAREFUL firewall: parity same | |
| C10 | stylix follows root nur and flake-parts | flake.nix, flake.lock | runs alone; any host may move with the lock | everything |
| C11 | done (PR 1043: prometheus.nix's and grafana.nix's readers take `sam.fleet.loki`; PR 1092, restarting PR 1052: `homelab.loki.port` dropped with its gate-probe and test-fleet-contract cases) | modules/homelab/loki.nix, modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/grafana.nix, flake-modules/monitoring-check.nix | none | B3, C1, C5, C6, S1 to S4, C13, C8b, C17 |
| S1 | shipping-check review (1, 9): read the rule file black-pi loads, picked from `rule_files` by base name with its context restored as monitoring-check.nix:58-62 does, instead of importing modules/homelab/monitoring/rules/shipping.nix again; drop the assert (:85-86) and the comment (:10); wrap the header | flake-modules/shipping-check.nix | none (check only) | S2, S3, S4, C4, C8, C11, C1 if reopened, C13, C8b |
| S2 | shipping-check review (2, 3), owner's choice: delete scripts/shipping-names.py and shipping-check.nix:100-110 and rely on grafana-dashboards-check (preferred); or keep the collector-only vocabulary, grep each seed's expected message, add a `tunedBy` seed, pick the seeded panel by datasource type, and say in the header why it stays | flake-modules/shipping-check.nix, scripts/shipping-names.py, docs/records/shipping-risk-tiers.md (:106-107), scripts/pool_merge_check.py if its check map changes | none | S1, S3, S4, C4, C8, C11, B6, any grafana-dashboards-check PR, C15, C8b |
| S3 | shipping-check review (4, 5, 7, 8): promtool cases for PrLeadTimeHigh, ReviewFirstPassLow, ShippingCollectorStale's age path and one `shipping.policy` record, their keys pinned in `sizedFor`; the build fails on an alert with no case or a policy key neither pinned nor listed as annotation-only; annotations.yaml:38 renamed; YAML anchors for alerts.yaml:356-451 optional | flake-modules/shipping-check.nix, modules/homelab/monitoring/rules/tests/shipping | none | S1, S2, S4, C4, C8, C11, C8b |
| S4 | shipping-check review, the C3 remainder: tests/shipping run by monitoring-check's `monitoring-rules-tests` loop (shipping.yaml and its unannotated copy rendered beside homelab.yaml), shipping-check.nix:111-118 dropped; after S1 and S3 | flake-modules/monitoring-check.nix, flake-modules/shipping-check.nix | none | S1, S2, S3, C4, C8, C11, C8b, C17 |
| C2b | textfile collector helper (B6's first half, drafted in PR 1017): one function beside node-exporter.nix that returns a collector's `--collector.textfile.directory` flag and its `d <dir> 0755 <owner> - -` tmpfiles rule from the caller's own module, so list order and drvPaths stay put; every textfile writer calls it; the test VMs that set the flag themselves (flake-modules/grafana-dashboards-check.nix, flake-modules/alert-fire-resolve-vm-check.nix, flake-modules/backup-metrics-vm-check.nix) keep their literal flag | modules/homelab/monitoring/node-exporter.nix (or a new file beside it), modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix, modules/homelab/shipping-metrics.nix, modules/homelab/scheduled-gate.nix, modules/homelab/alert-investigations.nix, modules/homelab/exec-pool.nix, modules/homelab/exec-pool-legacy-sessions.nix, modules/homelab/journal-metrics.nix, modules/workers/core.nix, modules/workers/default.nix | none expected for most callers; lenovo moves if shipping-metrics gains the tmpfiles rule it lacks today (name it, or keep it rule-less); nixos-textfile-check, grafana-dashboards-check | C2, B25, every W-D row, every other PR on those files |
| C13 | done (PR 1043: the rule list from the directory, the probed sites checked equal to the edge's; PR 1092, restarting PR 1052: the sites from `sam.fleet.sites` under `sam.fleet.domain`, edge.nix asserting its sites are those, the auth regexp from the same, rules/upstream/ read by directory) | modules/homelab/monitoring/prometheus.nix | none expected (same list and names); black-pi if the order changes | C6, C11, C14, S1 |
| C14 | done (a7d3769c, PR 1028): `jsonFiles` in the `{ lib }`-only modules/homelab/monitoring/lib.nix, read by prometheus.nix and dashboards.nix; prometheus.nix imports lib.nix, not dashboards.nix, and passes no `hosts`; dashboards.nix fills `node` directly, with no lookup map | modules/homelab/monitoring/dashboards.nix, modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/lib.nix | none | C6, C13 |
| C15 | grafana-dashboards-check.nix (659 lines; readability and simplicity 7 in PR 1016's review keep it from counting) split into files by concern | flake-modules/grafana-dashboards-check.nix, new files in flake-modules | none (checks only) | C8b, S2, C17 |
| C16 | read-only, no diff: the next whole-unit review of flake-modules, every file read, stating each unit's overall grade (PR 1016's review stated none) and C8b's numbers | none | none | none |
| C17 | the inventory deficiencies the PR 1016 check files still carry (section 1, "Left (inventory)"), one PR per file: exec-pool-push-filter `-I`, authentik-backup `hasInfix`, backup-metrics unit list, backup-metrics-vm inline test, authentik-task-history `builtins.head` and ExecStart split, journal-collector writeText, asus-capacity literals, loki and llm-gateway-asus message matching, exec-pool-db assert chain and "Mon-Fri 21:00", alert-fire-resolve-vm wait; monitoring-check's `substring 33` and rule file names are done (PR 1092) | the named flake-modules/*-check.nix file of each PR | none (checks only) | C8b, C11, C15, S4, the other PRs on the same file |
| C12 | in part: lib/ (PRs 1041 and 1044) and four modules/homelab/monitoring files (PR 1050); in flight: flake-modules (PR 1058); comment and dead-code sweep of the lane's folders: remove comments (CLAUDE.md, Comment Ban), fix the statix and deadnix findings of the lane's .nix files, and lower the comment-ban-baseline.json entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane D: modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| D1 | done (PR 995): one PATH-prefixed hook helper inside modules/programs/cli/claude-code (no rename) | modules/programs/cli/claude-code | none | D3, D10 |
| D2 | small duplicates: pi-coding-agent, `programs.fish.enable`, statix, sddm dependencies, blueman; herdr `$DRY_RUN_CMD` to `run` | modules/programs/cli/pi, modules/home/pi-harness, modules/programs/cli/claude-code/default.nix, modules/programs/cli/dev-tools, modules/programs/cli/herdr, modules/desktop/sddm, modules/desktop/common/programs/waybar | lenovo, acer, msi, asus (home-manager-path) | D1 (done), A8, A9, every other mover |
| D3 | one HM wiring point: the sharedModules selection moves into modules/home/default.nix; factum, nix-audit and cli-tools fold into one module | flake-modules/nixos-configurations.nix, modules/home/default.nix, modules/programs/cli/factum.nix, modules/programs/cli/nix-audit.nix, modules/programs/cli/cli-tools | lenovo, acer, msi, asus likely (merge order, docs/flake-wiring.md); `just diff` must show order only. Runs alone | everything |
| D4 | codex, widened by R4 as CX-C1: delete the `openai_api_key` and `~/.env` code; native-otel.nix into codex/; one gate condition | modules/programs/cli/codex, modules/programs/cli/native-otel.nix, flake-modules/nixos-configurations.nix | lenovo, acer, msi, asus | D3, D22, W-D7, every other mover |
| D5 | pi-harness into modules/programs/cli/pi, gated on `sam.profile.pi` | modules/home/pi-harness, modules/programs/cli/pi, modules/home/default.nix | msi, asus (lose pi; confirm unused there) | D2, D3, D25, A17 |
| D6 | flake-update and repo-sweep only on the coordinator host | modules/programs/cli/flake-update, modules/programs/cli/repo-sweep | acer, msi, asus. CAREFUL state: repo-sweep deletes checkouts | other acer, msi, asus movers |
| D7 | hyprlock target off instead of three mkForce; gtk blocks deduplicated; waybar and niri colours from Stylix | modules/desktop | lenovo, acer; owner looks at the desktop | A8, A9, D2, D8, D8a to D8e |
| D8 | replace each script with a typed Python or Nix-built tool (writers or writeShellApplication only where the script is under about ten lines), one script per PR, starting with the three that have real defects: screen-record, wallpaper-select, ClipManager's shared /tmp to a per-user runtime dir (D8a to D8c, then D8d, D8e). Owner rule: no new .sh; shell on touched paths is ported. Each PR names msi, is deployed, says that what a human exercised by hand cannot be exercised in a slot (no display), and ships with a unit test of its logic. Review (6) (errexit traps) and (9) (restating comments) go into each script's PR | modules/desktop/common/scripts, modules/desktop/niri/home.nix, modules/core/packages.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8a | desktop scripts review (1, 2): screen-record keeps its output path in `$XDG_RUNTIME_DIR` from start to stop, stops only this user's recorder and waits for the file, and aborts with a message on an empty slurp region | modules/desktop/common/scripts, modules/desktop/niri/home.nix (its binds) | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8b | desktop scripts review (3, 4): wallpaper-select reads a store path of assets/wallpapers instead of four runtime probes, maps the selection to its path with no fd regex, drops `awww init` (awww.service owns the daemon), and notifies only after `awww img` succeeds | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8c | desktop scripts review (5): ClipManager's previews in a fresh per-user directory under `$XDG_RUNTIME_DIR` instead of the shared /tmp/cliphist_rofi_previews; rofi's cancel, delete and wipe exits handled explicitly; gawk a declared input or its `match` gone | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8d | desktop scripts review (7): screenshot without the `m` mode (hyprctl, absent under niri) and the unbound `p`; the swappy config declared through Home Manager with a strftime `save_filename_format` instead of rewritten each run | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8e | desktop scripts review (8): default.nix's `hypr/scripts/` xdg.configFile entries gone, niri's binds on the packaged tools, and the scripts' tools out of modules/core/packages.nix where no other caller needs them (cliphist, wl-clipboard and hyprpicker stay for niri's own callers); after A9 | modules/desktop/common/scripts/default.nix, modules/desktop/niri/home.nix, modules/core/packages.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring, system-path too | A9 first; A7, A9, D2, D7, D16, every other D8 row |
| D9 | done (PR 999): agent-options.nix options into the modules that implement them | agent-options.nix (deleted by PR 1032), modules/core/agent-assertions.nix, modules/programs/cli/coordinator-wakeup.nix, modules/programs/cli/claude-code, modules/programs/cli/herdr | none | D1 (done), D3, D4, any lane A PR on modules/core/agent-*.nix |
| D10 | rename modules/programs/cli/claude-code/mcp.nix to `settings.nix` | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, modules/core/packages.nix, CLAUDE.md, docs/herdr.md, docs/modernization.md (its own mcp.nix pointers) | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D11 | read-only, no diff: confirm `programs.claude-code.context`, `skills`, `agents`, `plugins` and `marketplaces` in the home-manager revision pinned in flake.lock (read that locked source, not a store copy) and post the answer on #295 | none (reads flake.lock and the pinned home-manager source) | none | none |
| D12 | claude-code review (1): a `pathExists` assertion for each unconditional base hook (check-git-state.sh, validate-bash.sh, check-loop.sh, validate-manifest.sh, validate-nix.sh at mcp.nix:194, 209, 214, 256, 261) beside check-heavy-build.py's (:66-71), with an evaluation test that a skills pin lacking one fails; a PATH prefix only for a hook shown to need its tools | modules/programs/cli/claude-code/mcp.nix, the evaluation test in flake-modules | none for the assertions; lenovo, acer, msi, asus if a PATH prefix is added | D10, D14, D15, D16, D17, D18, D19, D20, C8b |
| D13 | claude-code review (2): skills.nix:27-43 onto upstream `programs.claude-code.context`, `skills` and `agents` (`pinAdapter` to `agents.<name>`); starts only after D11 confirms those options in the pinned revision | modules/programs/cli/claude-code/skills.nix, flake-modules/role-adapters-check.nix | lenovo, acer, msi, asus (home files; `just diff` must show the same link targets) | D11 first; D3, D10, D18, C8b |
| D14 | claude-code review (6): prunePluginState (mcp.nix:285-337): anchor the data-dir match (:304), compute the `@` split once (:288, :325), quote the declared names in regex and shell, and keep `rm -rf` to exact matches; weigh upstream `plugins`/`marketplaces` from D11's answer | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus. CAREFUL state: activation deletes plugin data; one host first, `~/.claude/plugins` listed before and after | D11 first; D10, D12, D15 to D20, every other mover |
| D15 | claude-code review (7): settings as `lib.mkMerge` with `mkIf` instead of the `//` chain (mcp.nix:106-276); `permissions` set once instead of default.nix:26 and mcp.nix:119 (no `{}` when hostOtel is off) | modules/programs/cli/claude-code/default.nix, modules/programs/cli/claude-code/mcp.nix | none expected when settings.json is unchanged; parity decides | D2, D10, D12, D14, D16 to D20 |
| D16 | claude-code review (9): one install: drop `package = pkgs.claude-code` (mcp.nix:75, upstream's default) and the second claude-code in modules/core/packages.nix:41 | modules/programs/cli/claude-code/mcp.nix, modules/core/packages.nix | lenovo, acer, msi, asus (system-path) | A7, A9, D8, D8a to D8e, D10, D12, D14, D15, D17 to D20, every other mover |
| D17 | claude-code review (10): the `2.1.300` onboarding version (mcp.nix:415) and the comments at :118, :123, :140 checked against the packaged claude-code version by an evaluation assertion or derived from it | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus if derived from the package; none for an assertion | D10, D12, D14, D15, D16, D18, D19, D20 |
| D18 | claude-code review (3, 8): curried `skillsSrc` (mcp.nix:5, skills.nix:3) to an option read through `osConfig` (for example `sam.claude.skillsSrc`) or `_module.args`; the resource-attribute join (mcp.nix:44-46, native-otel.nix:20) to one derived value | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, flake-modules/role-adapters-check.nix, agent-options.nix (deleted by PR 1032), modules/programs/cli/native-otel.nix | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D19 | claude-code review (11): one plain `hook name timeout` helper for the six raw hook records (mcp.nix:192-196, 207-216, 229-233, 254-263); not `pathHook name t [ ]`, which puts the current directory on PATH | modules/programs/cli/claude-code/mcp.nix | none expected (settings.json unchanged) | D10, D12, D14 to D18, D20 |
| D20 | claude-code review (4, 5, 12, 13): wrong comments (mcp.nix:359 four repos for three; :380-382 `osConfig.sops.secrets` is in scope and ~/.env is a fallback), the banner and restatement at :427-429, the em dash printed at :330, `find`/`head`/`grep` from the activation PATH at :436, the unretried ping noted at :342-357; the githooks loop (:359-370) to modules/programs/cli/git or repo-sweep | modules/programs/cli/claude-code/mcp.nix, modules/programs/cli/git or modules/programs/cli/repo-sweep | lenovo, acer, msi, asus (the :330 and :436 script bodies); none for comments alone | D6, D10, D12, D14 to D19 |
| D22 | claude-code review on PR 999 (14): the telemetry assertion (options.nix:88-123) checks a declared value instead of probing Home Manager config and `pname == "codex"`, or moves to the codex module; `sam.herdr.trustedDirs` (options.nix:9) to modules/programs/cli/herdr/options.nix | modules/programs/cli/claude-code/options.nix, modules/programs/cli/herdr/options.nix, modules/programs/cli/codex | none expected, parity decides | D4, D10, D18, D24, D25 |
| D23 | done (PR 1032): agent-options.nix review (PR 999): the import shim deleted; modules/roles/base.nix:12 and modules/workers/default.nix:463 import the three options files directly, and cliTools moves with D3 | agent-options.nix (deleted by PR 1032), modules/roles/base.nix, modules/workers/default.nix | none expected; import order can reorder, parity decides | D3 first; D24, every W-D row, C2b |
| D24 | agent-assertions.nix (PR 999 and R8: R8-U4 to R8-U6): drop the hand-copied pin, or replace it by a probe test listing the declared leaves, submodule leaves included; whatever stays is named for what it holds | modules/core/agent-assertions.nix, modules/roles/base.nix, modules/workers/default.nix | none | D22, R8-U7 |
| D25 | herdr review (PR 999): the fish `pi` wrapper gated on `profile.pi` like the .ts beside it (default.nix:71 vs :92); `coordinatorWakeup.interval` and `maxBudgetUsd` typed (options.nix:58-67) | modules/programs/cli/herdr | the devTools hosts where `profile.pi` is false (home files); none for the types | D2, D5, D22, D26 |
| D26 | coordinator-wakeup review (PR 999): the daily report once, not in both platform-delivery-record and coordinator-report-daily (:34, :388, :404); the 2000-character prompt (:256) from a file; one PATH/XDG_STATE_HOME Environment value for :300, :354, :369; the platform-delivery-record timer from `reportTimer` (:384-391) | modules/programs/cli/coordinator-wakeup.nix, modules/programs/cli/coordinator-report.sh | lenovo (user units); the next daily report lands once | D3, D25 |
| CX-C2 | R4 (4, 10, 12, 16): codex onto the pinned home-manager's `programs.codex`, herdr declaring its own hook, an enable gate | modules/programs/cli/codex, modules/programs/cli/herdr/default.nix, scripts/gate-probe.nix | lenovo, acer, msi, asus | after D4; D3, D22, W-D7 |
| CX-C3 | R4 (5): Codex runs the skills input's validate-bash hook, with block and allow cases | modules/programs/cli/codex, a scripts/ test | lenovo, acer, msi, asus | D12, CX-C2 |
| CX-C4 | R4 (3, 12): one writer for `~/.codex/skills`, no `rm -rf` outside the manifest | modules/programs/cli/codex | lenovo, acer, msi, asus | CX-C2 |
| CX-C5 | R4 (8, 11, 13): routing by cwd or runtime workflow names; one owner for the routing text | modules/programs/cli/codex | lenovo, acer, msi, asus | CX-C2 |
| CX-C6 | R4 (9): the home directory and 4319 from their owners; with W-D7 | modules/programs/cli/codex/default.nix | none expected | W-D7 (with) |
| CX-C7 | R4 (14): fixture tests for the sync script and the context hook | a scripts/ test | none (checks only) | CX-C4, CX-C5 |
| D21 | in part: modules/desktop (PR 1037); modules/programs, modules/home and nixos-configurations.nix are not swept: comment and dead-code sweep of the lane's folders: remove comments (CLAUDE.md, Comment Ban), fix the statix and deadnix findings of the lane's .nix files, and lower the comment-ban-baseline.json entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### No lane: hosts/asus-b460m

From the asus review (#295 comment 7276227389, provisional: power-schedule.nix unread). One host file, so one row at a
time; every row that moves asus is deployed only while the paddock agent is not measuring. Review (12)
(hardware-configuration.nix) needs nothing.

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| AS1 | asus review (2), live defect: with Paddock on, Ollama's `MemoryMax = "6G"` (:254-258) is below the 6.1G gemma4:e4b-it-qat needs, so a client asking for it gets the runner OOM-killed: drop the gemma4 tags from the loaded models while Paddock is on; the review's alternative, an ollama-host.nix assertion that every pinned model fits MemoryMax on a CUDA-hidden host, only after AS2 pins qwen3.5:4b | hosts/asus-b460m/configuration.nix, modules/homelab/ollama-host.nix | asus (loaded models or MemoryMax); the other five none. Deploy only when the paddock agent is not measuring | every other AS row, any other ollama-host.nix PR |
| AS2 | asus review (1, 11), live defect: the gateway routes asus's Ollama traffic to qwen3.5:4b (modules/homelab/llm-gateway-asus.toml:57), which nothing pulls, because `homelab.ollama.toolModel.enable`, an inline host option (:120-123, :246-249), is never set: delete the option and pin qwen3.5:4b in `modelDigests`; the needle at scripts/lane-checks/nixos-config-bench-qwen.py:15 and its docstring move from the option name to `modelDigests`, and docs/local-inference-bench.md:173 stops listing qwen3.5:4b as rejected and names where it is pinned and routed, so the lane check exits 0 (it exits 1 at main); fix the stale comments at :232-234, :246, :259, the `/home/lukas/` literal and the repeat of paddock.nix's `model` file name at :253, and the name `acers` (:11), which assumes the listener's callers | hosts/asus-b460m/configuration.nix, modules/homelab/llm-gateway-asus.toml (its comment at :36-41 names the option), scripts/lane-checks/nixos-config-bench-qwen.py, docs/local-inference-bench.md | asus (the loader gains the pin) and acer (llm-gateway.nix:19 reads the toml); llm-gateway-asus-check. Deploy asus only when the paddock agent is not measuring, acer after it | every other AS row, B9 |
| AS3 | asus review (3, 4, 5 CUDA half): the Paddock RAM assertion (:261-273) to paddock.nix with a typed pinned-memory option and host reserve compared in bytes; the driver-vs-CUDA table and `cuda` throw (:87-95, :281-288), the MAX_LOADED_MODELS, NUM_PARALLEL and context-length invariants (:289-303), the power range as a typed card fact (:274-280) and the CUDA half of `asus-ollama-gpu-check` (:318-324) into ollama-host.nix under `cudaRuntime != null` (flake-modules/asus-capacity-check.nix:19 relies on the MAX_LOADED_MODELS assertion, so that check is the narrow check), with `driversEnv` (:97-99), which reads nixpkgs' internal tmpfiles key `graphics-driver`, keeping its fallback and stating why | hosts/asus-b460m/configuration.nix, modules/homelab/ollama-host.nix, modules/homelab/paddock.nix | none if the check keeps its name and script; else asus. Deploy only when the paddock agent is not measuring | every other AS row, any other ollama-host.nix PR |
| AS4 | asus review (5, firewall half): one check in modules/core/network.nix that every served listener's rule is in the rendered firewall (its `firewallScripts`), replacing asus's copy that splits `ExecStart` (:105-108, :305-317) | modules/core/network.nix, hosts/asus-b460m/configuration.nix | as a flake check: asus only (its half leaves `system.checks`); in `system.checks`: lenovo, acer, msi, asus, black-pi. CAREFUL firewall. Deploy asus only when the paddock agent is not measuring | every other AS row, A5, C1, W-D9, any other network.nix PR, B20 |
| AS5 | asus review (6): the NVIDIA block (:162-178) with its PIDFile mkForce to a new NVIDIA file in modules/hardware/video keyed on `sam.fleet.hosts.<h>.gpu == "nvidia"`; `package` dropped (upstream's default); optionally `sm_86` (:230, paddock.nix) as a fleet GPU-arch fact | hosts/asus-b460m/configuration.nix, modules/hardware/video | none expected, parity decides; if asus moves, deploy only when the paddock agent is not measuring | every other AS row, A11, C2 |
| AS6 | asus review (7): the xhci-unbind and rgb-off quirks (:14-86, :180-224) to a new asus quirks file in modules/hardware, or a pkgs/ rgb-off with a test; the device list rendered as data, not argv re-sliced in shell; the ExecStop description covers reboot and restart | hosts/asus-b460m/configuration.nix, modules/hardware | none if moved verbatim; asus if the script is simplified (deploy only when the paddock agent is not measuring) | every other AS row, A11 |
| AS7 | asus review (8, 9): `pkgs.grub2_efi` (:135-136) to modules/hardware/windows-dual-boot.nix for every dual-boot host with a gaming entry; the unused shunt-metrics import dropped on asus (msi keeps its import: PR 1072 restored it as the probe's imported-but-off host) | modules/hardware/windows-dual-boot.nix, hosts/asus-b460m/configuration.nix, hosts/msi-ms7758/configuration.nix | msi (gains grub2_efi); asus none | every other AS row, B6, any other msi host-file PR, A15, A19 |
| AS8 | asus review (10): `retired = [ a624 s138 s130 ]` (:145-149) dropped once a runtime check on asus shows the trash empty | hosts/asus-b460m/configuration.nix | asus (trash units and timer go). Deploy only when the paddock agent is not measuring | every other AS row |

### Cross-lane: CLAUDE.md

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| E1 | the comment blocks of 300 characters or more in CLAUDE.md's own command list (the `bash` block under Build & Deploy Commands): each shortened, or moved to the doc it describes with one pointer line left | CLAUDE.md, the docs/ files a moved block lands in | none (markdown only) | D10 and any other PR on CLAUDE.md; see Start order |

### Start order

First PR 1, the parity command (brief 275). Then most duplication removed for least risk, one PR per lane at a time, all
expected drvPath none; of its CAREFUL rows B1 (firewall, PR 1000) and C9 (firewall, PR 1041) are done and B12
(secrets) is left. Merged: A1, B6, C1, D1, A3, B1, C3, D9, C8 (PRs 1014, 1017, 1002, 995, 1003, 1000, 1001, 999,
1016); then A2 (PR 1029), A4 with U2 (PR 1042), B3 (PR 1040), C14 (PRs 1020, 1028), D23 and W-D1 (PR 1032), K1 (PR
1024), R7's A-R1, the resource-hygiene check and kernel-hardening.nix (PR 1030), C9 (PR 1041); since the last read C6
with parts of C11 and C13 (PR 1043), R-D1 to R-D3 (PR 1047), RH-1, RH-3, RH-4 and RH-5 (PR 1049), the hang watchdog
(PR 1045), RH2-1, RH2-4 and RH2-5 (PR 1054), R8-U10, R8-U13, R8-U17, R8-U20 and R8-U23 with A15, A18 and A21 (PR
1053; R8-U15 answered), C7, AO-1, AO-2 and B-E1 (PR 1067, superseding PR 1057), W1, B5 and LG-1 (PR 1069,
superseding PR 1059), U1, U3, U5 and U6 with WD-1 and WD-2 (PR 1065, superseding PR 1046), and PR 1072 (msi's
shunt-metrics import back, for #825); in part B2 (PR 1015); the sweeps in part: A14 (PRs 1038, 1048), D21 (PR 1037),
C12 (PRs 1041, 1044, 1050) and B19 (PR 1036). Deglue (#1061) PRs 1064, 1068 and 1071 changed rows without closing
any (acme.nix, native-otel-relay.nix, the app-manifest rows gone, asus-capacity-check.nix); PR 1070 changed none. In flight at the read time: C11's and C13's
rest (PR 1092, restarting PR 1052), B19 (PR 1056 for modules/homelab, PR 1077 for modules/workers' comments), C12 (PR 1058 for
flake-modules) and B20 (PR 1073). Not started: RH2-3, AO-3, AO-4, the FL rows, RD-T. Next B12; then A5; then A13; then C8b. The
claude-code rows: D11 first (read-only, any slot), then D12, D19, D15, D20, D17, D13 (after D11), D14 (after D11,
CAREFUL), D16, D18 (alone), one at a time since all but D11 touch the same files; the unit's last of them, with D21
after it, triggers its whole-unit re-review. The movers (A7, B3, B4, C2, D2, D4) run one at a time across all lanes,
since each moves most hosts. The PRs that can reorder merges or touch many host files (A4, B11, B17, D3, D10) and the
lock change (C10) each run alone. Each lane's sweep (A14, B19, C12, D21) runs after the enforcement PR (PR 1008) has
merged and after the lane's other rows on its files have merged, so it is the lane's last PR: each sweep lowers the
ratchet baseline entries of the files it cleans, so the baselines must exist first. E1 runs any time after the
enforcement PR, not beside D10. hosts/, scripts/, pkgs/, devenv.nix, tests/, templates/ and the like belong to no lane
and get no sweep row: there the per-PR comment rule alone lowers the counts, and the two deadnix findings (in the
hardware-configuration.nix of a pair of hosts) go with the next PR on those files.

The review rows of 30 Nov. modules/workers/default.nix takes one PR at a time: W-D1 (PR 1013) first, then the rest in
row order; W-D11 runs alone; B19 after the last. The asus rows one at a time, AS1 and AS2 first; the unit's next
review, after its first PR, reads every file, power-schedule.nix included. The desktop scripts: D8a, D8b, D8c, then
D8d, then D8e after A9; D21 after the last. shipping-check: S1, S2 and S3 one at a time, S4 after S1 and S3, none
beside C4, C8 or C11.

The rows from the merged PRs' reviews (A15 to A22, B20 to B25, C2b, C8b, C13 to C17, D22 to D26) follow the other rows
on their files, and their lane's sweep follows them. C16 is read-only and runs in any slot after C8b, whose numbers it
judges.

The rows from the independent reviews (R1: U1 to U6, B-E1 to B-E5, W1 to W7, B-C3, B-C4, K1 to K8, N1 to N3, NS1 to
NS3, B-S1; R7: C-R2, C-R3 and C6, C11, C13, C14; R3: LG-1 to LG-5; R4: CX-C2 to CX-C7 and D4; R7's R1 is A-R1, done (PR 1030); R8: R8-U1 to R8-U23;
R9: R-D1 to R-D4; R10: RH-1 to RH-6; R11: RD-T and RD-DOC (R-D4 again as RD-D4); R12: RH2-1 to RH2-5; the
workers/core.nix review: WC-D1 to WC-D7 and B17; the alloy-otlp review: AO-1 to AO-5; the fleet.nix review: FL-D1 to
FL-D10; PR 1045's review: WD-1 and WD-2) follow the same rules. A reviewer's row equal to an existing one is not repeated: U4 is A4, B-E3 and B-C1 are B3,
B-C2 is B22, K2 is B4, K4 is B-E2, W3 and LG-2 are B5, LG-3 is B9, LG-5 is K5, CX-C1 is D4 widened, R8-U1 to R8-U3 are
D23, R8-U4 to R8-U6 are D24, R8-U8 and R8-U9 are in R8-U7, R8-U11, R8-U12 and R8-U14 are in R8-U10, R8-U16 is A15,
R8-U18 and R8-U19 are in R8-U17, R8-U21 is AS7, R-D3 is in R-D2, RD-D4 is R-D4, RH2-4 is RH-6, FL-D2 is A5; RH-2,
AO-5, LG-6 and CX-C8 were the last tracker update, and RH2-2, RD-DOC and FL-D10 are this one. R-D4 is optional. Safety first: WC-D1 to WC-D3 before B17, D4 before CX-C2, AO-1 to AO-4 with or after C7.

## Coverage: read, and only inferred

Every tracked path under modules/, hosts/, flake-modules/, lib/ and flake.nix is covered by a row above; what was not
opened, or only in part, is listed below.

- Read in full by a reviewer: every .nix file under modules/core, modules/roles, modules/specialisations,
  modules/themes, modules/hardware, modules/embedded, modules/workers, modules/rf-lab (except craft-fixtures.py),
  every modules/homelab service module with its .py and blueprint companions, the monitoring .nix modules except
  modules/homelab/monitoring/rules/shipping.nix, every modules/programs and modules/desktop .nix file except the three below, all six host
  directories, flake.nix, 33 of the 35 flake-modules files, and lib/ (app-manifest's .nix files).
- Read in part or by grep only: modules/homelab/monitoring/rules/shipping.nix (first 60 lines),
  modules/homelab/monitoring/alloy-otlp.alloy (first 40), the rule YAML, the promtool tests and the 14 dashboards
  (line counts and greps; graded as data folders), modules/homelab/llm-gateway.toml (section headers),
  modules/programs/cli/coordinator-wakeup.nix (lines 1 to 200, the rest by grep), modules/desktop/common/programs/waybar
  (lines 1 to 120), modules/desktop/common/programs/swaync, modules/home/pi-harness's generated bundle (header only),
  flake-modules/grafana-dashboards-check.nix and flake-modules/shipping-check.nix (beginning and end), lib/app-manifest
  fixtures (not opened), scripts/ that modules call (not read, not counted).
- Inferred, not evaluated: which hosts a module is active on where that depends on option values (marked "inferred"),
  black-pi's effective Stylix state, whether upstream `wakeOnLan` makes the `wol-<nic>` unit redundant under
  NetworkManager, overlap of probe-rs-tools' udev rules with the ESP32 rules, and every "drvPath none" in section 6,
  which is an expectation that the parity command (brief 275) on each PR's head confirms or refutes.
- Evaluated by this session: the six toplevel drvPaths at `411f422c`, one at a time (section 5). Nothing was built.
- Read by the tracker update at `61348304` (nothing evaluated or built): the #295 comments R11, R12 and the fleet.nix
  review; the bodies and file lists of the PRs merged since `3c9d0220`; `wc -l` of every changed row's files and of every single-path row; the host
  measure, counted by a parser over the six host files that follows the definition in "Host measures".
