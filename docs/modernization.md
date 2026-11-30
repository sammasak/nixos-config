# Modernization: inventory, grades and the PR plan

Tracker for #295 (charter: the owner's comment of 30 Nov 2026 on that issue). The same text is the issue body and
`docs/modernization.md`; each merged PR updates its rows in both.

Read at main `411f422c` (30 Nov 2026). Method: six reviewer subagents, none of which wrote anything in this repo or in
this document, read one folder group each (core, roles and hardware; homelab services; monitoring; programs, home and
desktop; workers and rf-lab; hosts, flake-modules and lib) and graded each unit against five criteria: correctness,
readability, simplicity, reusability, maintainability. The grades and deficiencies below are theirs, condensed; the
counts, the host evaluation times and the plan are this session's. What each reviewer read in full and what it only
inferred is listed under "Coverage" at the end. No toplevel was built; the six toplevel drvPaths were evaluated one at a
time (section 5).

Grade scale: 9 or more means "approve unchanged"; one unit reaches it under the count rule below
(modules/core/resource-hygiene.nix), and five more carry inventory 9s that do not count (see Summary). Host names are
short: lenovo, acer, msi, asus, black-pi, naked-pi. "all" means imported through `modules/roles/base.nix` or
`flake-modules/nixos-configurations.nix`. CAREFUL marks DNS/AdGuard on lenovo, secrets, firewall rules or stateful data.

Summary: 176 units, 175 graded (flake-modules/x86-check.nix, added by PR 1016, has per-criterion grades only); mean 6.7.
Grades: 4 (2 units), 5 (18), 6 (50), 7 (64), 8 (35), 9 (6: flake-modules/systems.nix, flake-modules/templates.nix,
flake-modules/flake-parts-modules.nix, modules/programs/cli/tui, modules/programs/gui/viewers from the inventory;
modules/core/resource-hygiene.nix from a PR review). Lowest: hosts/asus-b460m/ and modules/desktop/common/scripts/ (4
each). Done when every row reads 9 or more on an independent review of its current head.

Running count, 30 Nov 2026: rows at 9 or more: 1 of 176 (modules/core/resource-hygiene.nix, PR 1014's review: overall 9,
no criterion under 8). A row counts only when a whole-unit review states an overall grade of 9 or more and no criterion
is under 8; per-criterion grades with no stated overall count nothing until a review states one (pending:
modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix and the PR 1016 check files). A row's grade comes
only from an independent whole-unit review of the merged head, taken from the table that a #295 PR review ends with; the
inventory grades above do not count.

Whole-unit reviews of the four grade-4 units (#295 comments 7276135394, 7276227389, 7276248950, 7276426767) set
modules/workers/default.nix to 5 and flake-modules/shipping-check.nix to 7, and kept modules/desktop/common/scripts/ at
4; hosts/asus-b460m/ keeps 4, its 5/10 being provisional. Nine #295 PRs merged (995, 999, 1000, 1001, 1002, 1003, 1014,
1016, 1017). The reviews of #999, #1000 and #1014 graded the units they touched with a stated overall, section 1 carries
those grades, and every unit under 9 names the plan row that takes it there; #1017's table states no overall, so
nav-metrics.nix and shunt-metrics.nix are pending. #995, #1001, #1002 and #1003 carried no whole-unit table:
claude-code/ takes its grade from #999's review, shipping-check from #295 comment 7276426767, prometheus.nix and
dashboards.nix from the coordinator's figures, and the two units of #1003 (with modules/roles/laptop.nix, A4's other
half) keep theirs until row A22. PR 1016's review (comment 7278224879, head 4f7f5a76) grades the flake-modules check
files per criterion with no overall: their rows keep the inventory grade, marked "overall not stated", until the next
whole-unit review of flake-modules states one.

Comment lines (tracked .nix and .py files), 30 Nov 2026 at main `9e422031`: 3094 (2353 in .nix, 741 in .py), from
brief 292's "Enforcement baseline totals" comment on #295. "The enforcement PR" below is PR 1008, brief 292's PR (not
GitHub #292).

statix and deadnix findings, 30 Nov 2026 at main `9e422031`: statix 112 in 65 files, deadnix 2 in 2 files, from the
same comment.

## 1. Inventory

Columns: lines (`wc -l`, whole unit with its data files), responsibility, hosts, custom options declared (option
leaves), grade /10, top deficiencies (at most three; a row with a whole-unit review lists that review's items, numbered,
and names its plan rows).

### modules/core

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/core/agent-assertions.nix | 123 | surface pin of the sam.herdr, sam.claude and sam.cliTools options | all, guests | 0 | 7 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 9/8/7/7/7. Gone: reads of `sam.herdr.*` and the Home Manager herdr unit, the `pname == "codex"` probe (moved into herdr/ and claude-code/). Left: a surface pin restating 20 types and defaults by hand (:11-94) that fails every host on a nixpkgs rewording; the name no longer fits what it holds (D24) |
| modules/core/agent-options.nix | 25 | cliTools options; imports the herdr and claude-code options files | all, guests | 2 | 8 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 9/9/8/8/8. Gone: the herdr and claude options apart from their implementations (now in modules/programs/cli/herdr/options.nix and modules/programs/cli/claude-code/options.nix). Left: cliTools apart from the Home Manager modules it gates (D3); the file is an import shim kept by modules/roles/base.nix:12 and modules/workers/default.nix:463 (D23) |
| modules/core/automation.nix | 85 | nix gc/optimise, HM backup cleanup, autoUpgrade ban | all | 0 | 7 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/7/6/6/7. Gone: the `nix.gc` values others forced. Left: scheduled `nix.optimise` (:31-34) and the copied nice/IO block (:63-73) (A7); three concerns with no enable, and `home-manager.users.${username}` read unconditionally (:12) (A17, after which its two remaining concerns need no enable to reach 9: the review gave resource-hygiene.nix 9 with the same gap); msi's now-redundant `nix.gc.dates` mkForce (A21) |
| modules/core/boot.nix | 40 | bootloader, kernel, binfmt | all | 0 | 7 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/8/7/7/7. Gone: `systemd-boot.enable` is now mkDefault. Left: hand-written appimage binfmt (:31-38, A7); long `efi.*` comments (:16-21, A14); kernel, filesystems, binfmt and loader in one file (A16); `configurationLimit` 4 against GRUB's 5 (A15) |
| modules/core/fleet.nix | 527 | read-only fleet LAN facts and schema | all, lib/app-manifest | 40 | 7 | Schema and data in one file; `lanCidr`, `deployer`, `edge` plain str; port 5000 and storeCaches duplicate store-cache.nix, Sunshine ports duplicate gaming.nix |
| modules/core/fonts.nix | 42 | desktop fonts and fontconfig | desktop boots (lenovo, acer spec, msi/asus gaming spec, inferred) | 0 | 6 | Duplicates Stylix fonts in themes/Catppuccin, with a different monospace; desktop-only config in core |
| modules/core/memory-budget.nix | 148 | memory caps and summed-budget assertion | all; active on lenovo only | 6 | 7 | Only lenovo sets `sam.memory.ram`, while runtime-host.nix sets nix-daemon MemoryMax directly; hand-rolled size parser cannot read `infinity` or `%` |
| modules/core/network.nix | 171 | hostname, NM, firewall rendering and audit | all | 0 | 6 | CAREFUL firewall. Audit regex-parses rendered extraCommands (:42-57); comment at :104 will go stale; SSH port written in services.nix, fleet.nix and here |
| modules/core/no-suspend.nix | 62 | `sam.noSuspend`: sleep.conf refuses every sleep; asserts no own unit hangs off a sleep target | lenovo, acer, msi, asus, black-pi (enabled by homelab-server, homelab-agent, runtime-host) | 0 | 7 | Renamed from always-on.nix (U2). U6 (this closing, second PR): an enable option imported from base, `systemd.sleep.settings.Sleep.Allow*` instead of masked targets, the restated logind defaults and the lid lines gone, an assertion and scripts/test-no-suspend.py. Awaiting the whole-unit regrade |
| modules/core/packages.nix | 83 | system package set | all | 0 | 6 | Lists split around `just` only to keep drvPaths (:49-51); `git` duplicates `programs.git.enable`; about 15 desktop tools gated here, not in modules/desktop |
| modules/core/power-schedule.nix | 190 | Wake-on-LAN waker, poweroff, night throttle | all; active lenovo, msi, asus, acer | 3 | 7 | Custom `wol-<nic>` unit beside upstream `networking.interfaces.<if>.wakeOnLan` it also sets; unit prefix re-derived in gaming.nix:80; three behaviours in one file |
| modules/core/resource-hygiene.nix | 36 | zram, journald, oomd, sysctl | all | 0 | 9 | DONE, counts. Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 9/9/9/8/9. Gone: the plain `SystemMaxUse` rf-lab had to force, the restating comment. Left, not blocking: several concerns with no enable option; black-pi's now-redundant `mkForce "200M"` (A21) |
| modules/core/services.nix | 61 | sshd hardening plus desktop services | all | 0 | 6 | Desktop services (pipewire, blueman, gvfs) in core behind `sam.desktop.enable`; `ports = [ 22 ]` and `PubkeyAuthentication` restate defaults |
| modules/core/sops.nix | 80 | per-machine operator secrets | all; enabled lenovo, black-pi, acer, msi, asus | 1 | 8 | CAREFUL secrets. Reads `services.devEnvironments` without importing modules/workers; long comments that belong in secrets/.sops.yaml |
| modules/core/ssh-known-hosts.nix | 86 | pinned host keys, StrictHostKeyChecking | all, guests | 0 | 7 | A NixOS module imports flake-modules/hosts.nix (:23), a layering inversion; regex parsing of known_hosts; fragile mkOrder/mkAfter on `extraConfig` |
| modules/core/store-cache.nix | 110 | harmonia cache and LAN substituters | all; enabled lenovo, acer, msi, asus | 2 | 8 | Keys and port 5000 duplicate fleet.nix (:139, :437), kept in step by an assertion |
| modules/core/store-upload.nix | 277 | post-build-hook upload queue to acer | all; active msi, asus, acer | 0 | 5 | No enable, `receiver = "acer-swift"` hard-coded; about 200 lines of inline bash; writes /run/node-exporter-textfile and reads knownHosts without importing either |
| modules/core/system.nix | 228 | profile/desktop schema, locale, nix, unfree | all | 12 | 6 | Core schema options share a file with locale and nix settings; nix-ld X/GTK libs and gnupg agent on headless Pis; 10-line history comment (:185-194) |
| modules/core/systemd-verify.nix | 165 | build-time systemd-analyze verify | all | 0 | 7 | About 130 lines of shell in two heredocs belong in scripts/ with a test; fixture setup repeated (:58-97) |
| modules/core/users.nix | 108 | primary user, HM base, shadowed-unit activation | all | 0 | 8 | Whole-unit review on PR 1029's head 201cbf6c (comment 7281533847): overall 8. Gone (A2): the role mkForce on `trusted-users`, now `sam.trustedNixUser.enable` with an assertion. Left: dconf, BROWSER, TERMINAL, video/audio groups on headless hosts |
| modules/core/wifi.nix | 41 | home Wi-Fi profile from sops | lenovo, acer, black-pi, naked-pi | 0 | 8 | CAREFUL secrets. Active on import while homelab-agent.nix probes `profiles ? home-wifi`; runbook text in the header |
| modules/core/work-locks.nix | 24 | /run/work-locks shared with guests | all (via modules/workers/core.nix:778) | 0 | 8 | A core module imported from modules/workers, not base; path repeated in workers/core.nix and pkgs/heavy-lock |

### modules/roles, specialisations, themes, hardware, embedded

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/roles/base.nix | 44 | common role: core plus two homelab modules | all | 0 | 7 | Imports homelab modules (native-otel-relay, deploy-target) into base; rf-lab guard probes `options.sam ? rfLab` and unit-name regex |
| modules/roles/embedded.nix | 8 | ESP32 dev role | naked-pi | 0 | 8 | Header describes modules/embedded, not the role; re-imports base.nix |
| modules/roles/homelab-agent.nix | 18 | worker hardening | acer, msi, asus, black-pi | 0 | 9 | Whole-unit review on PR 1029's head 201cbf6c (comment 7281533847): overall 9. Gone (A2): the ModemManager and `trusted-users` mkForce. Left: `autoconnect-retries` depends on wifi.nix without importing it |
| modules/roles/homelab-server.nix | 35 | lenovo control-plane services, watchdog | lenovo | 0 | 7 | Statix clean and its watchdog comment three lines, without the stale "acer-swift is the sole worker" or the alias history (A14 sweep, A4 closing). Left: no test covers the watchdog values |
| modules/roles/laptop.nix | 14 | laptop power and tray; imports wifi.nix and thermal.nix | lenovo, acer | 0 | 7 | A4 folded the laptop core module into it. U1 and U5 (second PR): the dead touchpad block and `hardware.acpilight` gone. Awaiting the whole-unit regrade |
| modules/roles/rf-lab.nix | 83 | 1 GiB Pi appliance constraints | naked-pi | 0 | 8 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/8/7/6/7. Gone: the journald mkForce, and (A2; PR 1029's review at head 201cbf6c, comment 7281533847: overall 8) the ModemManager and `trusted-users` mkForce. Left: mkForce over stylix and fontconfig (A8); the "SE" regdom inside the modprobe text (:27-29) and the heavy-tool assertion matching names by regex (:54-56) (A20) |
| modules/roles/runtime-host.nix | 90 | headless nspawn worker host | acer, msi, asus | 0 | 7 | `stylix.enable = mkForce` fights Catppuccin's unconditional enable; nix-daemon caps bypass sam.memory; RFC1918 list not from sam.fleet |
| modules/specialisations/desktop.nix | 14 | desktop session plus imports | lenovo (default), acer (spec), msi/asus via gaming | 0 | 7 | `services.xserver.enable` for "some GUI apps" is the wrong tool on niri (Xwayland suffices) |
| modules/specialisations/gaming.nix | 140 | gaming boot entry, Sunshine | msi, asus | 1 | 7 | Reads `homelab.ollama.gpuPowerLimit` and `sam.powerSchedule` without importing them; duplicated timer-name logic; Sunshine ports listed again in fleet.nix |
| modules/themes/Catppuccin | 74 | Stylix theme, fonts, cursor | all import; effective on desktop boots and black-pi | 0 | 6 | `stylix.enable = true` unconditional, so runtime-host and rf-lab mkForce it off and headless black-pi keeps it; fonts duplicate core/fonts.nix; capitalised folder name |
| modules/hardware/disko-single-ext4.nix | 37 | dormant disko layout | lenovo, acer | 0 | 7 | A function of a device path, not a module with an option; `enableConfig = false`, nothing checks it against the hardware scan |
| modules/hardware/pi-sd-image.nix | 55 | Pi SD boot, filesystems, root lock | black-pi, naked-pi | 0 | 8 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 8/8/8/7/7. Gone: the mkForce fights with core. Left: the GC policy (:38-42) in a hardware module, black-pi's journald, `min-free` and jobs as candidate Pi defaults, and `cut` from PATH in the activation script (:50) (A18); turned on by import, the repo convention for hardware modules, which the review does not expect to change |
| modules/hardware/thermal.nix | 142 | thermald/thinkfan, EPP | lenovo, acer | 2 | 6 | U3 (A4 closing, second PR): its sleep-target hooks gone, no-suspend.nix asserts none comes back. Left: restating comments; lenovo-only thinkfan table in a shared module |
| modules/hardware/video/intel.nix | 14 | Intel VA-API | lenovo, acer, msi | 0 | 8 | Ships both media drivers regardless of generation; comment names the wrong gaming host |
| modules/hardware/windows-dual-boot.nix | 42 | GRUB on the Windows ESP | msi, asus | 0 | 8 | Whole-unit review on PR 1014's head a1a62273 (comment 7277375104): 9/8/8/7/8. Gone: the systemd-boot mkForce. Left: `efiSysMountPoint = "/boot"` hard-coded (:28, A19); `configurationLimit` 5 against core's 4 (A15); the `mirroredBoots` mkForce stays, justified upstream; turned on by import, the repo convention for hardware modules |
| modules/embedded/default.nix | 54 | ESP32 USB-serial and probe udev | naked-pi | 0 | 8 | Active on import, no enable; hand-built udev strings may overlap probe-rs-tools' rules (unverified) |

### modules/homelab (services)

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/acme.nix | 53 | Cloudflare DNS-01 defaults | lenovo, acer | 1 | 7 | CAREFUL secrets. 6-line resolver essay (:27-32); enable set in the role and in edge.nix:117; resolvers set two ways |
| modules/homelab/sops.nix | 24 | homelab sops age identity | lenovo, acer | 1 | 7 | CAREFUL secrets. Internal toggle no host sets; `sops.age` owned by this file and modules/core/sops.nix through a mkDefault truce |
| modules/homelab/deploy-target.nix | 40 | deploy-rs user, NOPASSWD sudo | all | 0 | 7 | CAREFUL privilege. Active on import; key found by string suffix `lukas@${deployer}` with the user name hard-coded |
| modules/homelab/ntfy.nix | 75 | ntfy-sh server | lenovo | 2 | 8 | CAREFUL firewall. Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/8/9/7/8. Gone: the redundant `port` option. Left: port open on every interface (`allowedTCPPorts`) with `read-write` default access; `baseUrl` has no default and only lenovo sets it; a 3-line header and a near-essay log-override comment (B20) |
| modules/homelab/authentik-offhost.nix | 45 | lenovo pulls acer's Authentik dump | lenovo | 0 | 7 | CAREFUL backups. Active on import; verify/rotate script repeats authentik.nix:258-266 and exec-pool.nix:225-233; separate postgresql_16 pin |
| modules/homelab/backup-metrics.nix | 81 | backup timestamps to the textfile | lenovo, acer (inferred) | 1 | 8 | A job-name typo silently creates a stub service (:34); asserts node-exporter without importing it |
| modules/homelab/adguardhome.nix | 326 | AdGuard DNS/DoT, rewrites, textfile, sandbox test | lenovo | 5 | 6 | CAREFUL DNS, firewall. 70-line runtime sandbox test (:150-203) inside the service module; file name vs `homelab.dns`; `tls.domain` only ever its default |
| modules/homelab/tailscale.nix | 183 | subnet router, autoconnect | lenovo | 0 | 6 | CAREFUL secrets, firewall. Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/6/6/5/7. Gone: the ntfy.nix import. Left: no enable; a 70-line bash autoconnect beside upstream `authKeyFile`/`extraUpFlags`; essay comments (:46-51, :72-76, :99-103, :158-160); `restartIfChanged = false` (B21); pages a hard-coded `localhost` topic with no ntfy-host assertion (B3) |
| modules/homelab/cluster-watchdog.nix | 118 | off-host Prometheus/Alertmanager check | lenovo | 0 | 6 | Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/6/7/5/6. Gone: the `homelab.ntfy.port` read. Left: no enable, essay comments (:47-51, :93-98), its topic regex-scraped by journal-collector (B22); :9090/:9093 literals (B2); a hard-coded `localhost` ntfy URL with no host assertion (B3) |
| modules/homelab/nixos-rebuild-trigger/ | 349 | path-triggered pinned rebuild, rollback | lenovo | 1 | 7 | `hostAttr = "lenovo"` and flakeRef hard-coded behind a generic enable; script env contract kept by convention only (:98-100); 25% comment density |
| modules/homelab/edge.nix | 232 | Caddy edge, forward auth, metrics site | acer | 0 | 6 | CAREFUL firewall. Active on import; parses Authentik's config text for a port (:17-22); hard-codes 9000, 8081, 4318; third copy of the OnFailure pager |
| modules/homelab/open-webui.nix (+ open-webui-backup.py) | 301 | open-webui on a socket, backup | acer | 0 | 6 | CAREFUL secrets, state. Three mkForce over upstream (:79, :82, :87); hard-coded /var/lib/private path; backup .py near-duplicates llm-gateway-backup.py |
| modules/homelab/authentik.nix (+ authentik/) | 526 | native Authentik units, blueprints, backup | acer | 0 | 7 | CAREFUL secrets, backups. Home-made units justified (no nixpkgs module); pg_dump/rotate script duplicated twice elsewhere; lo-only assertion repeated in 4 modules |
| modules/homelab/llm-gateway.nix (+ .toml, backup .py) | 606 | llm-gateway service, config validation, backup | acer | 1 | 6 | CAREFUL secrets: sops keys regex-pulled from the TOML (:34-40); `@msi@` templated TOML re-checked by about 50 schema lines where `pkgs.formats.toml` fits; option declared inline in `imports` |
| modules/homelab/llm-gateway-asus.nix (+ .toml) | 159 | assertion function over asus provider facts | acer | 0 | 6 | A bare function of 7 fact arguments; asserts a default; substring scan of serialised JSON for "asus" (:42) |
| modules/homelab/exec-pool-options.nix | 215 | execution pool option set | all declare; acer, msi enable | 24 | 6 | `light.*` set only by acer; five options never leave defaults; `queueModule` probe encodes the role twice; homelab file imported by workers on every host |
| modules/homelab/exec-pool.nix | 251 | pool queue: DB, migrate, metrics, backup | acer | 0 | 6 | CAREFUL DB, secrets: runner password secret declared here and in exec-pool-runner.nix:274; `users = [ "lukas" ]`; own textfile dir; duplicated pg_dump |
| modules/homelab/exec-pool-runner.nix | 308 | per-slot runner units, drain CLI | acer, msi | 0 | 6 | Conninfo block duplicated in legacy-sessions; shutdown timer name from splitting hostName (:94, also paddock.nix:16); `containers.pool1` as the model for every slot |
| modules/homelab/exec-pool-legacy-sessions.nix | 182 | one-off old-layout cleanup | acer, msi | 0 | 5 | Migration with no removal trigger; duplicated conninfo; 60-line bash remover writing its own textfile dir |
| modules/homelab/journal-collector.nix + journal-metrics.nix | 373 | Alloy journal to Loki, delivery counters | lenovo, acer, msi, asus, black-pi | 4 | 6 | Whole-unit review on PR 1000's head 896f71ee (comment 7275259867): 8/5/6/6/6. Gone: the `homelab.ntfy.port` read. Left: 24-line header essay, journal-metrics' node-exporter dependency only asserted, lenovo's alloy swap cap in its host file (B23); regex-scrapes cluster-watchdog's script (journal-collector.nix:57-66, B22); 12345 twice (B2); imported and enabled by hand on each of them (B11) |
| modules/homelab/loki.nix | 262 | Loki via upstream services.loki | black-pi | 6 | 7 | CAREFUL state (schema periods). `port` redundant with sam.fleet.loki.port (asserted equal) yet read by prometheus.nix and grafana.nix; `ntfyUrl` never set; repeated OnFailure pager; hand-rolled retention parser |
| modules/homelab/native-otel-relay.nix | 157 | credential-isolated OTLP nginx relay | all import; active lenovo, acer, msi, asus | 0 | 6 | CAREFUL secrets: `LoadCredential` hard-codes /run/secrets path instead of `sops.secrets.*.path`; gated on `sam.profile.nativeOtel`; heredoc nginx config |
| modules/homelab/nav-metrics.nix | 129 | transcript nav counts to textfile | lenovo, acer, msi, asus | 1 | 6 | Pending: PR 1017's review (comment 7278056332, head dec51f7c) gives 10/9/9/8/9 per criterion and states no overall, so the row keeps its inventory grade and does not count until a whole-unit review states one; comment 7277932264's per-file 9/10 grades the change, not the unit. Gone: active on import (now `homelab.navMetrics.enable`, default true), the unit layout copied per unit. Follow-ups: no check sets the option false (B24); its `collector` shape differs from shunt-metrics' (B25); the textfile helper (C2b) |
| modules/homelab/shunt-metrics.nix | 173 | shunt hook decisions to textfile | imported lenovo, acer, msi, asus; on lenovo, acer | 1 | 6 | Pending: PR 1017's review (comment 7278056332, head dec51f7c) gives 10/9/9/8/9 per criterion and states no overall, so the row keeps its inventory grade and does not count until a whole-unit review states one; comment 7277932264's per-file 9/10 grades the change, not the unit. Gone: the ticket narrative, the per-unit serviceConfig copies. Follow-ups: `sandboxed` holds more than sandbox keys (B25); the textfile helper (C2b) |
| modules/homelab/shipping-metrics.nix | 76 | GitHub/Loki shipping metrics | lenovo | 0 | 7 | Active on import, pinned by assertion; `--deploy-repo nixos-config` hard-coded; another hand-rolled textfile collector |
| modules/homelab/ollama-host.nix (+ .sh) | 185 | Ollama tuning, power cap, pinned pulls | acer, msi, asus | 5 | 6 | Single-host options (`gpuPowerLimit`, `modelDigests` asus only, `promptCacheMiB` never set); mkForce over upstream model loader (:131) |
| modules/homelab/paddock.nix | 186 | Paddock GPU MoE server | asus | 4 | 6 | asus facts in a reusable-looking module; shutdown unit name by splitting hostName; ad-hoc migration in pre-start |
| modules/homelab/postgresql.nix | 159 | one PostgreSQL, peer/scram roles | acer | 5 | 7 | CAREFUL DB, firewall. Active on import; three justified mkForce over upstream auth; global `ip_nonlocal_bind`; PG 16 pin repeated |
| modules/homelab/scheduled-gate.nix | 71 | timed full nixos:qa on main | acer | 1 | 8 | Hard-coded repo URL (:47); hand-built login-shell PATH; textfile boilerplate |
| modules/homelab/alert-investigations.nix (+ .json) | 128 | investigator sessions per alert | lenovo | 3 | 7 | Data file under modules/ loaded by the host with `importJSON ../../modules/...`; `repo`, `maxPerDay` never set; reads sam.herdr.coordinatorWakeup |

### modules/homelab/monitoring

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/monitoring/prometheus.nix | 361 | Prometheus, blackbox, scrape jobs, rule list | black-pi | 0 | 8 | CAREFUL state. The coordinator's whole-unit grades for PR 1002 (its review, comment 7275003880, has no whole-unit table): 9/8/8/7/8. Gone: hard-coded ports, the duplicated node and GPU static_configs. Left: no enable (C6); `homelab.loki.port` (C11); hard-coded public probe names and the auth regexp, a hand-kept rule-file list (C13); `jsonFiles` reached through dashboards.nix (C14) |
| modules/homelab/monitoring/alertmanager.nix | 215 | routes, inhibitions, ntfy webhook | black-pi | 0 | 7 | Reads modules/homelab/alert-investigations.json from outside its folder; dense Go-template strings; no enable |
| modules/homelab/monitoring/grafana.nix | 181 | Grafana, OIDC, provisioning | black-pi | 1 | 7 | CAREFUL secrets, state. readOnly option used as a constant for one check; datasource validator belongs in dashboards.nix; auth URL hard-coded |
| modules/homelab/monitoring/dashboards.nix | 44 | parse dashboards, fill the `node` variable from the fleet | black-pi, checks | 0 | 8 | Independent regrade on main ffd26bdd (#295 comment 7280320742): 10/8/8/9/8. C14 done: `jsonFiles` in lib.nix, the one-key `derived` map and the unreachable empty-hosts branch gone; regrade owed |
| modules/homelab/monitoring/lib.nix | 12 | `jsonFiles`: parse every `*.json` entry of a directory; one that is not a JSON file fails evaluation | black-pi, checks | 0 | 8 | Independent regrade on main ffd26bdd (#295 comment 7280320742): 9/9/9/9/8, held at 8 by its missing row (added) and the silent symlink skip (a non-file `*.json` now fails evaluation); regrade owed |
| modules/homelab/monitoring/node-exporter.nix | 59 | node exporter, textfile dir and writer | lenovo, acer, msi, asus, black-pi | 0 | 7 | Hidden import of gpu-exporter.nix on every host; textfile writer is an activation script with `\|\| true`, invisible to alerts; no enable |
| modules/homelab/monitoring/gpu-exporter.nix | 70 | nvidia-gpu exporter | via node-exporter; active asus (inferred) | 2 | 8 | `fields` readOnly constant for one consumer; enable default from fleet data and test seed; port fallback only for a check |
| modules/homelab/monitoring/alloy-otlp.nix (+ .alloy) | 486 | OTLP intake on acer | acer | 0 | 6 | CAREFUL secrets, firewall. Hand-written unit where upstream `services.alloy` exists; :9090 hard-coded; 4318 duplicated in the .alloy file |
| modules/homelab/monitoring/rules/homelab.nix | 87 | planned-off PromQL from power windows | black-pi, checks | 0 | 6 | Text substitution depending on a 10-space indented placeholder; three call sites with the same args |
| modules/homelab/monitoring/rules/shipping.nix (+ shipping-policy.json) | 381 | shipping alerts from policy JSON | black-pi, checks | 0 | 7 | Nix-generated rules compete with static YAML; policy JSON read in three places, quiet hours split across alertmanager and here |
| modules/homelab/monitoring/rules/ (9 yaml) | 1581 | static alert and recording rules | black-pi | n/a | 7 | Hand-kept list in prometheus.nix:208-220 (C13), partly again in monitoring-check.nix; homelab.yaml a 531-line catch-all; `query:` annotations hand copies of `expr` |
| modules/homelab/monitoring/rules/tests/ (16 yaml) | 2102 | promtool rule unit tests | checks | n/a | 8 | Found by directory copy, so a rule file without a test is not noticed |
| modules/homelab/monitoring/dashboards/ (14 json) | 9496 | Grafana dashboards | black-pi, checks | n/a | 6 | Very large hand-edited JSON (llm-gateway.json 1723 lines); panels repeat across files; single wiring point is good |
| modules/homelab/monitoring/loki-rules/ | 94 | LogQL rules for Loki's ruler | black-pi | n/a | 7 | Owned by loki.nix but lives under monitoring/; `fake` tenant name baked into the path |

### modules/workers, modules/rf-lab

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/workers/core.nix | 1840 | nspawn dev environments: homes, reset, egress proxy, records, gcroots, firewall | all import; active acer, msi; asus retired only; lenovo jump client (inferred) | 54 | 5 | CAREFUL firewall: `blockedNetworks` is raw iptables (1694-1733) and an assertion pins the iptables backend; claims fleet-agnostic but hard-codes work-locks.nix, platform-record, scripts/guest-records.py; 1840 lines in one file |
| modules/workers/default.nix | 1159 | fleet adapter: aliases, GitHub/monitoring/codex egress, Herdr hook | all import; effective on lenovo (`services.devEnvironments.user` for its jumpHosts, two topology assertions), acer, msi; asus holds retired names only | 17 | 5 | CAREFUL tokens. Whole-unit review at main fb40fbbc (#295 comment 7276135394): correctness 7, readability 4, simplicity 4, reusability 4, maintainability 4; not done. (1) :686-689 with :608-610: the host user's private SSH key and gh login bound into every instance without `egress.github.repos` (null `credentials` means all, core.nix:737); (2) :792-803, :853-899: the anthropic, openai and llm-gateway routes, which hold the owner's tokens, have no odd-path guard, and the two `@odd` regexes (:109, :235) differ; (3) GitHub egress hand-built: `@graphql` four times (:65, :176, :738, :828), the forward-or-sign choice three times (:746-758), Caddy joined from `"\n"` strings (:825, :828), a fleet pseudo-instance read through `or` (:18, :134), dead `@adminRepo` (:121-133); (4) :88-91: `fleetSlots` imports hosts/msi-ms7758/exec-pool.nix; (5) dormant on every host: `shutdownNotice` (:639-644, :994-1012), the Herdr hook and restart notice (:384-453); (6) :669-987 with no gate, and the herdr-machines and jumpHosts assertions (:1092-1104) import flake-modules/hosts.nix, their comment (:271) saying hostName for hostDir; (7) :973-975: relay port 4319 and guest ports 4100-4107 as literals; (8) :289-302: the gh token taken from hosts.yml with awk, which can pick another account on gh's multi-account layout; (9) :806 `? claude_oauth_token` always true, `refsHeld` and the `ghServes` assertion (:1136) count paused instances, `fleetFrom` (:96-102) repeats network.nix:31; (10) comments: :271 wrong, :721-723 stacked, :110 misplaced, :931-932 incident narrative, host names at :83, :88, :92, :678, :827, :665 wrong scope; (11) two `guestModules` options and five aliases split across `sam.workers.*` and `services.devEnvironments.*`; (12) :705-717: `records.kinds` a hand copy of metrics/records.json held by a source regex (scripts/test-guest-records.py:33); (13) :146-149: `@write` lets a slot PATCH another task's PR or issue; (14) :366-382: the no-verify guard is advisory but reads as a control; (15) :477-500: the guest Claude pin inside the module. Plan rows W-D1 to W-D16 |
| modules/workers/execution-pool.nix | 381 | pool slots as instances, light-lock wrappers | acer, msi | 0 | 5 | About 230 lines of inline bash argv parsing belong in pkgs/ with tests; filters definitions by path suffix (:22); `slotNames` duplicated in exec-pool-runner.nix |
| modules/workers/codex-auth.nix | 328 | Codex egress tokens, refresh timer | acer | 2 | 6 | CAREFUL secrets. 165-line inline Python not linted by ruff; writes another module's textfile dir; sets `homelab.execPool.*` from `sam.workers` |
| modules/workers/nested-sandbox.nix | 94 | guest procfs workarounds for bwrap, podman | guests on acer, msi (inferred) | 0 | 7 | Every guest gets podman with vfs storage; bwrap argv rewrite depends on Claude's layout, no test named; managed-settings.json written whole |
| modules/rf-lab/default.nix | 339 | capture, sweep, scan, sim wrappers behind NOPASSWD sudo | naked-pi | 1 | 5 | CAREFUL privilege: `$filter` unquoted in rf-capture (:105) run as root, so any tcpdump option (`-w`, `-z`) passes; 130-line inline rfSim; sudo rule block four times |
| modules/rf-lab/ap.nix | 224 | owned WPA2 test AP, DHCP | none (`sam.rfLab.ap.enable` unset) | 8 | 5 | CAREFUL secrets, firewall. Hand-rolled hostapd and dnsmasq where `services.hostapd`, `services.dnsmasq` exist; untyped str options; unescaped ssid |
| modules/rf-lab/bluetooth.nix | 108 | BlueZ disconnect experiments | naked-pi | 2 | 7 | Controller probe repeated three times and in default.nix; `pairedDevices` unvalidated; ticket narrative |
| modules/rf-lab/hil.nix | 186 | two-radio kick test | naked-pi | 0 | 6 | Hard-codes wlan0, 10.77.0.1/24, channel 6 instead of reading `sam.rfLab.ap.*`; repeats rf-sim's conf and poll loops |
| modules/rf-lab/net-watchdog.nix | 179 | NetworkManager management-path self-heal | naked-pi | 2 | 6 | `managementInterfaces = [ ]` constant leaves dead branches; generic watchdog under sam.rfLab; no unit hardening |
| modules/rf-lab/radio.nix | 7 | shared adapter lock, USB finder | naked-pi | 0 | 8 | `findUsb` is a spliced shell fragment, not a tested program |
| modules/rf-lab/fixtures/ (+ its README.md), modules/rf-lab/README.md | 182 text, 5 pcaps; 115 | crafted 802.11 test captures | none (checks, devenv) | 0 | 7 | Test data inside modules/; README repeats modules/rf-lab/README.md; issue narrative |

### modules/programs, modules/home, modules/desktop

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/home/default.nix | 35 | HM entry point, imports by osConfig flags | all | 0 | 6 | Gates imports on osConfig while nixos-configurations.nix:18-38 gates more HM modules on the same flags: two wiring points |
| modules/home/pi-harness/ | 480 | pi binary and vendored extension bundle | lenovo, acer, msi, asus | 0 | 5 | Gated on devTools, not `profile.pi`; pi-coding-agent also in programs/cli/pi:135; 468-line generated bundle vendored |
| modules/programs/cli/fish.nix | 36 | fish, starship, fzf | all | 0 | 6 | fastfetch in every interactive shell, binary from cli-tools; fzf needs fd from core/packages.nix |
| modules/programs/cli/cli-tools/ | 7 | fastfetch, tree | all | 0 | 6 | Exists mainly to feed fish.nix:15; merge it |
| modules/programs/cli/git/ | 28 | git identity, difftastic | all | 0 | 8 | Reads `osConfig.sam.userConfig`; long comment for one setting |
| modules/programs/cli/direnv/ | 15 | direnv whitelist | all | 0 | 7 | Hard-codes /home/lukas; whitelists checkouts absent on most hosts |
| modules/programs/cli/comma/ | 8 | comma via nix-index-database | lenovo, acer | 0 | 8 | Desktop-gated though a CLI tool |
| modules/programs/cli/dev-tools/ | 33 | dev tooling packages | lenovo, acer | 0 | 8 | statix also in nvim; desktop-gated |
| modules/programs/cli/tui/ | 10 | yazi, lazygit, zoxide | lenovo, acer | 0 | 9 | None material |
| modules/programs/cli/dev-init/ | 55 | stamp a devShell template | lenovo, acer, msi, asus | 0 | 8 | Hard-codes $HOME/nixos-config as template flake |
| modules/programs/cli/flake-update/ | 76 | weekly flake.lock commit timer | lenovo, acer, msi, asus | 0 | 5 | Runs on all four devTools hosts, making divergent local commits on workers; inline script unlike siblings |
| modules/programs/cli/repo-sweep/ | 125 | weekly idle-checkout deletion | lenovo, acer, msi, asus | 0 | 7 | Protected list differs from modules/programs/cli/claude-code/mcp.nix:367; destructive `--apply` unattended on every devTools host |
| modules/programs/cli/herdr/ | 472 | herdr server, launcher | lenovo, acer, msi, asus | 12 | 8 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 9/8/8/8/8. Left: deprecated `$DRY_RUN_CMD` (default.nix:137-140, D2); the fish `pi` wrapper unconditional while the .ts beside it is gated on `profile.pi` (default.nix:71 vs :92); untyped `interval` and a regex-string `maxBudgetUsd` (options.nix:58-67) (D25) |
| modules/programs/cli/claude-code/ | 694 | Claude Code settings, hooks, skills links | lenovo, acer, msi, asus, guests | 8 | 7 | Re-graded by PR 999's review (comment 7275271165, head f39cf4ee): 9/7/7/7/7; it adds (14) the telemetry assertion probing Home Manager config and `pname == "codex"` (options.nix:88-123) and `sam.herdr.trustedDirs` under the herdr namespace (options.nix:9) (D22), and (15) mcp.nix misnamed: settings, hooks and five activations in 443 lines (D10). Gone: the repeated PATH-prefixed hook block (D1, PR 995). Earlier: Whole-unit review at main 226f4a93 (#295 comment 7273679238): correctness 7, readability 5, simplicity 6, reusability 5, maintainability 6; not done. (1) mcp.nix:194, 209, 214, 256, 261: five base hooks registered with no pathExists assertion or PATH prefix, though a missing one blocks every Bash call (:64-71 asserts only check-heavy-build.py); (2) skills.nix:27-43: hand-built `home.file` for CLAUDE.md, skills and agents where upstream `programs.claude-code.context/skills/agents` exist; (3) mcp.nix:5, skills.nix:3: curried `skillsSrc` instead of an option read through `osConfig` or `_module.args`; (4) mcp.nix:359 vs :367: comment says four .githooks repos, the loop names three, and the block belongs with git or repo-sweep; (5) mcp.nix:380-382: literal `/run/secrets/claude_oauth_token` where `osConfig.sops.secrets` is in scope, and ~/.env is a fallback, not the override the comment says; (6) mcp.nix:285-337: prunePluginState data-dir match unanchored (:304), `@` split twice (:288, :325), names unquoted in regex and shell, `rm -rf` in activation, upstream `plugins`/`marketplaces` unweighed; (7) mcp.nix:106-276: settings a long `//` chain instead of `mkMerge`/`mkIf`; `permissions` set in default.nix:26 and again in mcp.nix:119 (`{}` when hostOtel is off); (8) mcp.nix:44-46: resource-attribute join copied from native-otel.nix:20; (9) mcp.nix:75 restates upstream's default package and modules/core/packages.nix:41 installs claude-code again; (10) mcp.nix:415 (`2.1.300`) and comments at :118, :123, :140 pinned to a version with no check against the package; (11) mcp.nix:192-196, 207-216, 229-233, 254-263: raw hook records six times, no plain `hook name timeout` helper (`pathHook name t [ ]` would put the current directory on PATH); (12) mcp.nix:427-429 banner and restatement, :330 em dash in output, :436 bare `find`, `head`, `grep` from the activation PATH; (13) mcp.nix:342-357: notifyHookGeneration writes its state before the curl, so a failed ping is never retried, and the comment does not say so. Plan rows D10 to D20, D22 |
| modules/programs/cli/codex/ | 522 | Codex config, hooks, skill sync | lenovo, acer, msi, asus | 0 | 5 | Hand-written `config.toml` and `AGENTS.md` where HM `programs.codex` exists; dead `openai_api_key` code no module declares; validate-bash.sh comment wrong |
| modules/programs/cli/coordinator-wakeup.nix (+ .sh) | 455 | coordinator timer, report units | imported 4 devTools hosts; active lenovo | 0 | 6 | Whole-unit review on PR 999's head f39cf4ee (comment 7275271165): 8/6/6/7/6. None of its deficiencies is gone: the daily report runs twice (:34, :388, :404); a 2000-character prompt on one `printf` line (:256); the Environment block three times (:300, :354, :369) and the platform-delivery-record timer repeating `reportTimer` (:384-391) (D26) |
| modules/programs/cli/native-otel.nix | 29 | codex wrapper with OTEL attributes | lenovo, acer, msi, asus (inferred) | 0 | 5 | hiPrio wrapper competes with codex's package; attribute join duplicated in mcp.nix; gate condition kept "in step" by hand |
| modules/programs/cli/pi/ | 236 | pi provider, pi-offload, pi-view | lenovo, acer | 0 | 7 | msi Ollama URL built by hand beside sam.fleet.listeners; duplicates pi-harness:9; curried input |
| modules/programs/cli/factum.nix | 4 | factum package | lenovo | 0 | 7 | Own sharedModules entry for one package |
| modules/programs/cli/nix-audit.nix | 8 | nix-audit, grype, vulnix | lenovo | 0 | 7 | Same pattern as factum |
| modules/programs/editor/nvim/ | 89 | neovim, LSP, LazyVim links | lenovo, acer, msi, asus | 0 | 7 | Out-of-store links to ~/nixos-config dangle where absent; init.lua shadowed by `initLua` |
| modules/programs/browser/firefox/ | 56 | Firefox profile, Tridactyl | lenovo, acer | 0 | 7 | Legacy configPath unexplained; dark prefs overlap Stylix's target |
| modules/programs/terminal/ghostty/ | 33 | ghostty settings | lenovo, acer | 0 | 8 | Binds restate ghostty defaults |
| modules/programs/gui/viewers/ | 6 | zathura, imv | lenovo, acer | 0 | 9 | None material |
| modules/desktop/common/default.nix | 13 | portal, thunar, gvfs | lenovo, acer | 0 | 8 | Blunt portal `default = "*"` |
| modules/desktop/common/home.nix | 21 | desktop HM aggregate | lenovo, acer | 0 | 7 | Imported from modules/home/default.nix, not the specialisation: two wiring points for one desktop |
| modules/desktop/common/programs/gtk/ | 36 | gtk/qt dark theme | lenovo, acer | 0 | 5 | `GTK_THEME` overrides Stylix; mkForce fights; identical gtk3/gtk4 blocks |
| modules/desktop/common/programs/hypridle/ | 50 | idle, lock, DPMS | lenovo, acer | 0 | 7 | ThinkPad-only kbd backlight on acer; two listeners share one timeout |
| modules/desktop/common/programs/hyprlock/ | 65 | lock screen | lenovo, acer | 0 | 6 | Three mkForce over Stylix target instead of disabling it; hard-coded font |
| modules/desktop/common/programs/rofi/ | 42 | launcher | lenovo, acer | 0 | 7 | `package` restates default; terminal and icon theme duplicated |
| modules/desktop/common/programs/swaync/ | 237 | notification center | lenovo, acer | 0 | 7 | Stylix colours here, hard-coded Catppuccin in waybar; long hand CSS |
| modules/desktop/common/programs/waybar/ | 476 | status bar | lenovo, acer | 0 | 5 | Hard-coded palette with mkBefore competing with Stylix; blueman duplicates core/services.nix; "minimal" at 476 lines |
| modules/desktop/common/scripts/ | 198 | screenshot, record, clipboard, wallpaper | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation: modules/specialisations/gaming.nix imports the desktop; the review's "msi, asus none" missed it, inferred by grep) | 0 | 4 | Whole-unit review at main 566801a5 (#295 comment 7276248950): correctness 4, readability 6, simplicity 5, reusability 3, maintainability 3; not done. (1) screen-record.sh:20-27: the stop run names its own timestamp, not the recorded file, and `pkill wf-recorder` kills every user's recorder without waiting for the mp4; (2) :30-37: Esc in slurp still reports "Recording Started"; (3) wallpaper-select.sh:5-6, :51-52: `awww init` does not exist in awww 0.12.1, and success is notified unchecked; (4) :10-15, :48: four runtime directory probes, one a mutable checkout path, and the basename fed unescaped into an fd regex; (5) ClipManager.sh:4-8: a fixed shared /tmp/cliphist_rofi_previews: a second instance deletes the first's icons, another local user can pre-create it and read clipboard images; (6) `set -euo pipefail` breaks ClipManager.sh:10 and :21-29 and `$1` in screen-record.sh:29 and screenshot.sh:24, and four SC2086 findings fail shellcheck, so a writeShellApplication wrap is not mechanical; (7) screenshot.sh: the `m` mode needs hyprctl, broken on niri, and :9-10 rewrite swappy's config every run; (8) default.nix:4-21: raw `xdg.configFile` under a stale `hypr/scripts/`, tools implicit in modules/core/packages.nix (ClipManager's `match` is gawk-only); (9) restating comments. Plan rows D8, D8a to D8e |
| modules/desktop/niri/ | 182 | niri, xwayland-satellite, config.kdl | lenovo, acer | 0 | 6 | Duplicate binds; hard-coded colours ignore Stylix; polkit agent started twice |
| modules/desktop/sddm/ | 31 | SDDM theme | lenovo, acer | 0 | 7 | Dependencies installed twice; cursor hard-coded beside Stylix |

### hosts/

| path | lines | responsibility | opts | grade | top deficiencies |
|---|---|---|---|---|---|
| hosts/lenovo-21CB001PMX/ | 260 | control plane: desktop, deployer, DNS, ntfy, coordinator | 0 | 5 | Comment "Wake msi" above the authentik-offhost import (:17); herdr.machines and jumpHosts restate the runtime-host table (:61-80); alloy swap cap and its assertion belong in journal-collector.nix |
| hosts/acer-swift/ | 214 | edge, queue, runner, CPU Ollama, Authentik, gateway, gate | 0 | 5 | wifi-selfheal unit hard-codes `wlp0s20f3` (:116-141); `lib.optional (codexAuthFile != null)` always true (:80); RAM assertion with magic numbers instead of sam.memory (:156-161) |
| hosts/msi-ms7758/ | 140 | work-hours runner, Ollama tier, gaming | 0 | 7 | Inline factum Modelfile via `ollama-model-loader` mkAfter (:74-79); gc/optimise mkForce re-encodes the fleet power window; imports shunt-metrics, never enables it |
| hosts/asus-b460m/ | 376 | NVIDIA inference, Paddock, gaming, power quirks | 1 | 4 | Provisional 5/10, power-schedule.nix unread; the next review after its first PR reads every file (#295 comment 7276227389, main 01d2b5bd: correctness 6, readability 5, simplicity 4, reusability 3, maintainability 5). Live: (1) with Paddock on, Ollama runs under `MemoryMax = "6G"` (:254-258), below the 6.1G gemma4:e4b-it-qat needs; (2) modules/homelab/llm-gateway-asus.toml:57 routes asus's Ollama traffic to qwen3.5:4b, which nothing pulls: the inline option `homelab.ollama.toolModel.enable` (:120-123, :246-249) is never set. Also: the Paddock RAM assertion parses MemoryMax with `removeSuffix "G"` and hard-codes 19 and 3 (:261-273); five assertions and the GPU check are module material (:87-108, :274-327); the NVIDIA block (:162-178) belongs in a hardware module; 120 lines of board quirks re-slice Nix-made argv in shell (:14-86, :180-224); grub2_efi belongs in windows-dual-boot.nix; an unused shunt-metrics import; the `retired` list (:145-149). Plan rows AS1 to AS8 |
| hosts/black-pi/ | 59 | monitoring stack, journal shipping | 0 | 8 | Imports and enables journal-collector; `nix.settings` split in two |
| hosts/naked-pi/ | 51 | Pi 3 rf-lab node | 0 | 8 | Hand-rolled `sops.age` block core/sops.nix already has; mkForce SSID literal in the host |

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
| flake-modules/journal-metrics-check.nix | 39 | journal-metrics units, script | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: its shellcheck, ruff and test steps stay hand-written (it tests a .sh). Left (inventory): none. Row C16 states its overall |
| flake-modules/backup-metrics-check.nix | 35 | backup-metrics units, script | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: inline shell quoting; relies on the test script creating `$out`. Left (inventory): unit list hand-kept against the modules (C17). Row C16 states its overall |
| flake-modules/backup-metrics-vm-check.nix | 74 | backup-metrics VM | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): a 37-line Python test in Nix (C17). Row C16 states its overall |
| flake-modules/runtime-host-vm-test.nix | 44 | six VM tests | checks | 0 | 6 | Same roleModules block three times; takes msi's roles but imports only two |
| flake-modules/authentik-task-history-check.nix | 46 | Authentik broker regression | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: its ruff step stays hand-written (justified). Left (inventory): `builtins.head ...buildInputs` assumes order (:25); python found by splitting ExecStart (C17). Row C16 states its overall |
| flake-modules/journal-collector-check.nix | 65 | Alloy validate, ntfy receipts | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): the same writeText built three times; two owners in one file (C17). Row C16 states its overall |
| flake-modules/role-adapters-check.nix | 78 | adapters reference only their closure | checks | 0 | 6 | Re-calls skills.nix outside HM, "keep in step"; grep over markdown |
| flake-modules/asus-capacity-check.nix | 68 | slot trial policy and preflight | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: three `extendModules` evaluations make it costly to evaluate. Left (inventory): hard-codes 130 and 32768 against host values (:50-51); two unrelated checks (C17). Row C16 states its overall |
| flake-modules/app-manifest-check.nix | 78 | manifest admission and render | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): regex scrape of Caddy extraConfig (:28, :65); tests an empty registry (C17). Row C16 states its overall |
| flake-modules/loki-check.nix | 83 | loki module seeded on msi, ruler | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/9/9/8/9. Gone: its own x86 guard and scaffold (C8). Left: none. Left (inventory): assertions matched by message prefix (:37) (C17). Row C16 states its overall |
| flake-modules/llm-gateway-asus-check.nix | 129 | gateway asus fragment seeds | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: uses the host's `pkgs` (`inherit (host) pkgs`), not the entry's. Left (inventory): expectations are message substrings; 11 seeds on one assert chain (C17). Row C16 states its overall |
| flake-modules/exec-pool-db-check.nix | 151 | queue Postgres remote access | checks | 0 | 5 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: a 151-line inline test body. Left (inventory): one 100-line assert chain hides later failures; hard-coded "Mon-Fri 21:00" (:134) (C17). Row C16 states its overall |
| flake-modules/alert-fire-resolve-vm-check.nix | 207 | Prometheus to ntfy VM | checks | 0 | 7 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: a long (207-line) VM test body. Left (inventory): waits up to 420 s (:155) (C17). Row C16 states its overall |
| flake-modules/monitoring-check.nix | 392 | five monitoring checks | checks | 0 | 6 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/8/8/9. Gone: its own x86 guard and scaffold (C8). Left: 392 lines, large but cohesive. Left (inventory): magic `substring 33` (:66); hard-coded upstream rule file names (C17). Row C16 states its overall |
| flake-modules/grafana-dashboards-check.nix | 659 | dashboard and rule metrics traced to sources | checks | 0 | 5 | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/7/7/8/8. Gone: its own x86 guard and scaffold (C8). Left: 659 lines in one file; readability and simplicity 7 keep it from counting even once an overall is stated (C15). Left (inventory): about 15 regex extractors over module sources: touching nearly any module can break it (C17). Row C16 states its overall |
| flake-modules/shipping-check.nix | 730 | shipping rules, promtool cases | checks | 0 | 7 | Whole-unit review at main 566801a5 (#295 comment 7276426767), up from 4 after C3 (PR 1001): correctness 8, readability 7, simplicity 6, reusability 6, maintainability 7; not done. (1) :10-22, :85-86: rebuilds the rule file black-pi loads and asserts the two equal, where monitoring-check.nix:58-62 restores the loaded file's context; (2) :100-110 and scripts/shipping-names.py largely repeat grafana-dashboards-check's name check; (3) :107-110: the seeded negatives check only the exit status, the panel seed is positional, `tunedBy` has no seed; (4) PrLeadTimeHigh, ReviewFirstPassLow, ShippingCollectorStale's age path and the `shipping.policy` records have no case; (5) `sizedFor` has no completeness check; (6) the `rule_files` parse repeats monitoring-check.nix's (its x86 wrapper went with C8); (7) to (9) repeated YAML series, a case name hiding half its coverage, a 145-character header line; and the cases keep their own promtool runner (:111-118) over their 610 lines under modules/homelab/monitoring/rules/tests/shipping instead of monitoring-check's `rules/tests` loop. Unread: 17 of the 19 sibling flake-modules/*-check.nix files (monitoring-check.nix read in full, grafana-dashboards-check.nix in part), so C8's duplication claim rests on their line counts. Plan rows S1 to S4; PR 1016's review (comment 7278224879) gives 9/9/9/8/9 per criterion with no overall and no deficiency; the whole-unit review above stays the row's grade |
| flake-modules/x86-check.nix | 80 | `x86Checks` option and `pythonCheck` helper for the check files | checks | 1 | n/s | PR 1016 review (comment 7278224879, head 4f7f5a76), overall not stated: 9/8/9/8/9. New in PR 1016. Left: a missing `scripts` gives a bare error; arguments are unquoted shell words and a custom `after` must create `$out`; entries get a fixed argument set; the self-test covers the system guard only. Whether it stays is C8b's call |
| lib/exec-pool-ssh.nix | 38 | ssh wrapper to the remote pool | lenovo | 0 | 7 | A package builder in lib/, not pkgs/; refuses `'` and `\` instead of quoting |
| lib/firewall.nix | 132 | dual-backend rules, admitting-line parser | all | 0 | 6 | CAREFUL firewall. `admitsPort` (:24-56) has no caller; regex iptables parser; bare-set form kept only for byte parity |
| lib/users.nix | 14 | user identity | all | 0 | 8 | Header lists importers, which rots |
| lib/app-manifest/ (41 files) | 838 | app manifest schema, admission, render, pins | checks | about 43 | 7 | Header claims hosts read pins.nix through the overlay, none does; pins.nix duplicates admission.nix refusals; registry empty, so the subsystem is speculative |

Check boilerplate across flake-modules (reviewer's count): 23 of 35 files repeat the
`lib.optionalAttrs (system == "x86_64-linux")` perSystem wrapper (about 90 lines a shared option would save); the
ruff, mypy and `python3 -I` scaffold appears 6 times in 5 files (about 45 lines); the `extendModules` expect-failure
helper 4 times (about 15 lines). Total about 150 to 170 of 3,900 check lines, 4%: the size is test data, not scaffold.

## 2. Hosts

Counted by the hosts reviewer over `configuration.nix` (plus msi's `exec-pool.nix`), hardware scans and key files
excluded. A switch is an `imports` entry, a `*.enable` line, a `sam.profile` line, a specialisation import or a
capability selection (an execPool role, `thermal.platform`); every other non-comment line is detail (units, sizes,
data lists, assertions, inline options, braces).

| host | switches | detail | comment or blank | what must move for the file to read as an overview |
|---|---|---|---|---|
| lenovo | 31 | 120 | 61 | `nix_signing_key` and `secret-key-files` to modules/homelab/deploy-target.nix (or a deploy-signer module the homelab-server role imports); `ollama-portforward` to a modules/programs/cli module; DNS rewrites derived from `sam.fleet.edge` inside modules/homelab/adguardhome.nix (CAREFUL DNS); `ntfy.baseUrl` as a default in modules/homelab/ntfy.nix; the alloy swap cap and its assertion to modules/homelab/journal-collector.nix; `herdr.machines` and `jumpHosts` derived from the hosts table |
| acer | 58 | 77 | 32 | wifi-selfheal unit and the two powersave settings to a core Wi-Fi self-heal module with an interface option, imported by the laptop role; Ollama MemoryMax/CPUQuota and the RAM assertion to `sam.memory` (modules/core/memory-budget.nix); slot data and `light` stay |
| msi | 34 | 44 | 20 | factum Modelfile to a `homelab.ollama.extraModels`-style option in modules/homelab/ollama-host.nix; gc/optimise window derived in modules/core/power-schedule.nix from the fleet power window; drop the unused shunt-metrics import |
| asus | 27 | 158 | 56 | NVIDIA block, persistenced fix and the driver-vs-CUDA assertion to a new hardware/video NVIDIA module; the four Ollama assertions and `asus-ollama-gpu-check` into modules/homelab/ollama-host.nix; xhci-unbind and rgb-off to an asus hardware quirks module; Paddock RAM assertion to modules/homelab/paddock.nix; delete or move the inline `toolModel` option |
| black-pi | 22 | 11 | 16 | `min-free`, `max-free`, jobs and journald to modules/hardware/pi-sd-image.nix defaults (naked-pi shares them) |
| naked-pi | 11 | 12 | 14 | the `sops.age` block to an age-only mode of modules/core/sops.nix (CAREFUL secrets) |

All hosts: modules/homelab/monitoring/node-exporter.nix and modules/homelab/journal-collector.nix (every host but naked-pi),
modules/homelab/nav-metrics.nix and modules/homelab/shunt-metrics.nix (four each) are imported host by host; moving
them into the homelab-agent and homelab-server roles drops about 18 import lines and 5 enable lines.

## 3. Structure

### As it is (tracked files)

```
flake.nix                 inputs, mkFlake over import-tree ./flake-modules
flake-modules/ (35)       hosts table, nixosConfigurations, deploy, overlays, 22 check or test files
hosts/<dir>/ (6)          configuration.nix, hardware-configuration.nix, ssh_known_hosts (msi: exec-pool.nix)
lib/                      users.nix, firewall.nix, exec-pool-ssh.nix, app-manifest/ (41 files)
modules/
  core/ (23)              every host: schema, nix, users, network, fleet facts, caches, power
  roles/ (7)              base, laptop, homelab-agent, homelab-server, runtime-host, rf-lab, embedded
  hardware/ (5)           disko layout, Pi SD image, thermal, video/intel, Windows dual boot
  embedded/ (1)           ESP32 udev rules
  specialisations/ (2)    desktop, gaming
  themes/Catppuccin/ (1)  Stylix
  desktop/ (16)           common/ (NixOS and HM halves), niri/, sddm/
  home/ (3)               default.nix (the HM entry), pi-harness/
  programs/ (33)          HM programs: cli/ (29), browser/, editor/, gui/, terminal/
  homelab/ (96)           services; authentik/, nixos-rebuild-trigger/, monitoring/ (51, incl. 14 dashboards)
  rf-lab/ (14)            RF kit modules, fixtures/ (test data)
  workers/ (5)            nspawn environments (core.nix 1840 lines, default.nix 1159)
pkgs/ (17 dirs), scripts/, tests/ (7 VM tests), docs/, apps/, templates/, dotfiles/
```

### Competing patterns

- How a module turns on, three ways: an enable option (modules/core/store-cache.nix, modules/homelab/ntfy.nix,
  modules/homelab/loki.nix, modules/homelab/nav-metrics.nix since B6), active on import (modules/homelab/edge.nix,
  modules/homelab/postgresql.nix, modules/core/wifi.nix), or derived from other config (modules/core/store-upload.nix,
  modules/homelab/native-otel-relay.nix on `sam.profile.nativeOtel`, modules/homelab/ollama-host.nix on
  `services.ollama.enable`). journal-collector is imported and enabled.
- Options apart from their implementation: modules/core/agent-options.nix for modules/programs/cli/*;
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
- Two option namespaces for one thing: `sam.workers.*` aliases of `services.devEnvironments.*`, mixed in host files.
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
9. Options in modules/core/agent-options.nix and modules/homelab/exec-pool-options.nix into the files that implement them.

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
  reviewed. The four at grade 4 are done (section 1); hosts/asus-b460m/ is re-reviewed whole after its first PR.
- Every PR leaves each touched file with fewer or equal comment lines, adds only comments of the five allowed kinds
  (CLAUDE.md, Comment Policy), and leaves zero statix and deadnix findings in the .nix files it touches. Its reviewer
  lists every added comment line with its kind. In detail: an existing file gains no comment line, a new file holds at
  most the new-file cap the enforcement PR sets (3 comment lines and zero rule, statix or deadnix findings at its
  current head; more only for comment lines moved in from a touched file, while the PR total holds), the total over
  all touched files does not go up (moved content counts), every comment added or kept in a changed hunk is one of the
  five kinds, and the body reports each touched file's comment lines before and after. The count covers .nix, .py and
  YAML/TOML data files that carry comments; statix and deadnix are checked by hand until the enforcement PR's hooks
  land.

A PR that misses its stated purpose by as much as C8 did (about 150 lines planned, 13 saved) is held, not merged on its
grade.

CAREFUL PRs name their extra check; that check runs on the deployed host, not only in evaluation.

### Lane A: modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| A1 | done (PR 1014): mkDefault the defaults others force (systemd-boot, journald `SystemMaxUse`, `nix.gc`), drop the matching mkForce | modules/core/boot.nix, modules/core/resource-hygiene.nix, modules/core/automation.nix, modules/hardware/pi-sd-image.nix, modules/hardware/windows-dual-boot.nix, modules/roles/rf-lab.nix | none | |
| A2 | `trusted-users` and ModemManager: one mkDefault in modules/core/users.nix, roles set plain values; drop the duplicated pair | modules/core/users.nix, modules/roles/homelab-agent.nix, modules/roles/rf-lab.nix | none | A1, B11, A20 |
| A3 | done (PR 1003): delete the lid settings always-on overrides; drop always-on's mkForce | the laptop core module (now in modules/roles/laptop.nix), modules/core/no-suspend.nix (then always-on.nix) | none | |
| A4 | done (PR 1042): fold the laptop core module into modules/roles/laptop.nix; with U2, always-on.nix renamed modules/core/no-suspend.nix | modules/roles/laptop.nix, modules/core/no-suspend.nix, the three roles importing it | none expected; import depth can reorder, parity decides | A3, A10, any lenovo or acer mover |
| A5 | store-cache keys and port from modules/core/fleet.nix only | modules/core/store-cache.nix, modules/core/fleet.nix | none | B2, C1, AS4, B20 |
| A6 | store-upload: enable option, receiver from sam.fleet | modules/core/store-upload.nix | none | |
| A7 | real duplicates: drop scheduled `nix.optimise` (auto-optimise-store stays), appimage via `programs.appimage`, drop `pkgs.git` beside `programs.git` | modules/core/automation.nix, modules/core/boot.nix, modules/core/packages.nix | all six move (one timer and binfmt fewer) | A1, A9, D8, every other mover, A16, A17 |
| A8 | Stylix gated on `sam.desktop.enable` (moved to a `stylix` file in modules/desktop), one font set; drop the mkForce in runtime-host and rf-lab | modules/themes/Catppuccin, modules/desktop, modules/core/fonts.nix, modules/roles/runtime-host.nix, modules/roles/rf-lab.nix | black-pi (headless Stylix off), lenovo and acer if fonts merge | D2, D7, D8, A20 |
| A9 | desktop halves of core services and packages into modules/desktop/common | modules/core/services.nix, modules/core/packages.nix, modules/desktop/common | lenovo, acer, msi, asus (list order) | A7, D2, D7, D8, D8a to D8e |
| A10 | Wi-Fi self-heal module from acer's host file | a new `wifi-selfheal` file in modules/core, modules/roles/laptop.nix, hosts/acer-swift/configuration.nix | none expected (lenovo gains nothing while the interface option is unset) | A4, any other acer host-file PR |
| A11 | esp32 udev to an `esp32-probes` file in modules/hardware, delete modules/embedded | modules/embedded, modules/roles/embedded.nix, modules/hardware | none | AS5, AS6 (B13 is split into the AS rows) |
| A12 | rf-capture filter passed as one quoted argument; one sudo-wrapper helper for the four rule blocks | modules/rf-lab | naked-pi. CAREFUL privilege: a filter starting with `-` or holding `-w` is refused on the board | other naked-pi movers |
| A13 | rf-lab fixtures to tests/fixtures/rf-lab | modules/rf-lab/fixtures, devenv.nix, flake-modules/rf-beacons-rs.nix | none (checks only); rf-beacons-parity | A12, C8b |
| A15 | boot.nix and windows-dual-boot.nix reviews (PR 1014): one `configurationLimit`, not boot.nix's 4 against windows-dual-boot.nix's 5 | modules/core/boot.nix, modules/hardware/windows-dual-boot.nix | msi and asus (to 4) or the systemd-boot hosts (to 5); asus deploys only while the paddock agent is not measuring | A7, A16, A19, AS7, every other mover of those hosts |
| A16 | boot.nix review (PR 1014): kernel and filesystem settings apart from the loader, one file per concern | modules/core/boot.nix, a new file in modules/core | none expected; import order can reorder, parity decides | A7, A15 |
| A17 | automation.nix review (PR 1014): the Home Manager backup cleanup, which reads `home-manager.users.${username}` (:12), moves into modules/home, leaving gc and the autoUpgrade ban | modules/core/automation.nix, modules/home | none expected, parity decides | A7, D3, D5 |
| A18 | pi-sd-image.nix review (PR 1014): the GC policy (:38-42) and black-pi's journald, `min-free` and jobs settings as one set of Pi defaults; the activation script's `cut` (:50) by store path | modules/hardware/pi-sd-image.nix, hosts/black-pi/configuration.nix | black-pi, naked-pi (activation script) | A21, A12, other Pi movers |
| A19 | windows-dual-boot.nix review (PR 1014): `efiSysMountPoint` (:28) read from `boot.loader.efi`, not a literal | modules/hardware/windows-dual-boot.nix | none expected, parity decides | A15, AS7 |
| A20 | rf-lab role review (PR 1014): the "SE" regdom (:27-29) a value the modprobe text is rendered from; the heavy-tool assertion (:54-56) by package, not a name regex | modules/roles/rf-lab.nix | naked-pi (modprobe text) | A2, A8, A12, A18 |
| A21 | PR 1014's review (finding 1): the host mkForce A1 made redundant, black-pi's journald `SystemMaxUse` (hosts/black-pi/configuration.nix:42) and msi's `nix.gc.dates` (hosts/msi-ms7758/configuration.nix:54), as plain values | hosts/black-pi/configuration.nix, hosts/msi-ms7758/configuration.nix | none | A18, AS7, any other black-pi or msi host-file PR |
| A22 | read-only, no diff: whole-unit review of the always-on module (now modules/core/no-suspend.nix), the laptop core module and modules/roles/laptop.nix at current main, posted on #295 (A3, PR 1003, merged without a whole-unit table) | none | none | none |
| U1 | A4 closing, second PR: delete the touchpad block of modules/roles/laptop.nix (an X11 InputClass nothing reads: niri sets its own, SDDM runs on Wayland) | modules/roles/laptop.nix | lenovo, acer-swift (its X config in /etc) | any other lenovo or acer mover |
| U2 | done (PR 1042): always-on.nix renamed modules/core/no-suspend.nix, since fleet.nix uses "always-on" for a host with no power window | modules/core/no-suspend.nix and its importers | none | |
| U3 | A4 closing, second PR: drop the sleep-target wantedBy/after of thermal.nix's cpu-power-tuning and the resume comments; every host importing it never sleeps | modules/hardware/thermal.nix | acer-swift (the unit's wants links); lenovo has no such unit | any other acer mover |
| U5 | A4 closing, second PR: drop `hardware.acpilight`; every brightness caller is brightnessctl | modules/roles/laptop.nix | lenovo, acer-swift | any other lenovo or acer mover |
| U6 | A4 closing, second PR: `sam.noSuspend.enable` (imported from base, set by the three never-sleeping roles); `systemd.sleep.settings.Sleep.Allow*` false instead of masked sleep targets; the logind lines (three restated defaults, lid lines logind no longer needs once sleep is refused) gone; an assertion that no unit of this repo hangs off a sleep target; scripts/test-no-suspend.py | modules/core/no-suspend.nix, modules/roles/base.nix, the three roles, scripts/gate-probe.nix, scripts/test-no-suspend.py, devenv.nix | lenovo, acer-swift, msi-ms7758, asus-b460m, black-pi (logind.conf, sleep.conf, the four sleep targets) | every other mover of those five hosts |
| A14 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane B: modules/homelab (outside monitoring/), modules/workers

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| B1 | done (PR 1000): readers of `homelab.ntfy.port` take `sam.fleet.ntfy.port`; drop the redundant option | modules/homelab/ntfy.nix, modules/homelab/cluster-watchdog.nix, modules/homelab/journal-collector.nix, modules/homelab/tailscale.nix | none. CAREFUL firewall (ntfy.nix opens the port): parity same | B3, B11 |
| B2 | ports from their owner, not literals. 8081 is the `gateway-api` listener already: edge.nix and open-webui.nix read `sam.fleet.listeners.gateway-api.port`, and cluster-watchdog reads 9090 and 9093 from the Prometheus and Alertmanager listeners. The loopback-only ports (9000, 4318, 12345) become read-only port options of their serving module, not `sam.fleet.listeners` entries, since every listener renders a firewall rule (modules/core/network.nix). The 9090 literal in alloy-otlp.nix stays for C7 | modules/homelab/edge.nix, modules/homelab/open-webui.nix, modules/homelab/authentik.nix, modules/homelab/journal-metrics.nix, modules/homelab/cluster-watchdog.nix | none. CAREFUL firewall: parity same; if anything moves, stop, or compare `iptables-save` on acer and lenovo before and after deploy | B1, B3, W-D7, W-D9, B22, B23, C2b |
| B3 | one OnFailure pager for caddy, journal-collector and loki; tailscale and cluster-watchdog page via `sam.fleet.pageUrl` | modules/homelab/edge.nix, modules/homelab/journal-collector.nix, modules/homelab/loki.nix, modules/homelab/tailscale.nix, modules/homelab/cluster-watchdog.nix | none if unit text is kept; else acer, black-pi, lenovo. CAREFUL tailscale on lenovo: `just dry-activate lenovo` shows no tailscaled restart, then one test page. journal-collector's watchdog-topic regex (modules/homelab/journal-collector.nix:57-66) reads `localhost:<port>/` in cluster-watchdog's script: update it in the same PR and expect lenovo to move | B1, B2, C5, C11, B20 to B23 |
| B4 | one Postgres dump helper for authentik, exec-pool and the off-host pull | modules/homelab/authentik.nix, modules/homelab/exec-pool.nix, modules/homelab/authentik-offhost.nix | none if script text is kept; else acer, lenovo. CAREFUL state: authentik-backup-check, exec-pool-db-check, then `pg_restore --list` of the next dump | B7, C2b |
| B5 | one SQLite backup script for open-webui and llm-gateway | modules/homelab/open-webui.nix, modules/homelab/open-webui-backup.py, modules/homelab/llm-gateway.nix, modules/homelab/llm-gateway-backup.py | acer. CAREFUL state: run both backups once and restore-compare | B9, other acer movers |
| B6 | done (PR 1017): nav-metrics gets an enable like shunt-metrics, defaulting to true so no host file changes; nav-metrics and shunt-metrics each build their units from one local collector command and one sandboxed serviceConfig base | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix | none; nixos-textfile-check, grafana-dashboards-check | C2, S2 |
| B7 | exec-pool into modules/homelab/exec-pool/, one conninfo, one runner secret declaration | modules/homelab/exec-pool*.nix, modules/workers/execution-pool.nix, hosts/msi-ms7758/exec-pool.nix, hosts/acer-swift/configuration.nix | none. CAREFUL DB, secrets: exec-pool-db-check, the same `sops.secrets` set (parity same) | B4, B15, B16, any acer or msi host-file PR, W-D16, C2b |
| B8 | delete exec-pool-legacy-sessions once its counters read zero on acer and msi | modules/homelab/exec-pool/ | acer, msi. CAREFUL state: the counter at zero is the precondition | B7 |
| B9 | llm-gateway.toml rendered with `pkgs.formats.toml`; no regex secret extraction, no hand schema | modules/homelab/llm-gateway.nix, modules/homelab/llm-gateway.toml, modules/homelab/llm-gateway-asus.nix, modules/homelab/llm-gateway-asus.toml | acer. CAREFUL secrets: llm-gateway-asus-check, the same `sops.secrets` names, then a gateway request through the edge (verify-service) | B5, other acer movers, AS2 |
| B10 | adguardhome's sandbox test to a flake check | modules/homelab/adguardhome.nix, a new flake-modules check file | lenovo (system.checks leaves the toplevel). CAREFUL DNS: `just dry-activate lenovo` shows no adguardhome restart; `dig` through AdGuard after deploy | B14, other lenovo movers, C8b |
| B11 | journal-collector folded with journal-metrics, imported and enabled by the homelab-agent and homelab-server roles; node-exporter, nav and shunt imports likewise | modules/homelab/journal-collector.nix, modules/homelab/journal-metrics.nix, modules/roles/homelab-agent.nix, modules/roles/homelab-server.nix, the host files of every host but naked-pi | none expected; import depth can reorder, parity decides. Runs alone (those host files) | everything |
| B12 | native-otel-relay enable option (default from `sam.profile.nativeOtel`), credential path from `sops.secrets` | modules/homelab/native-otel-relay.nix | none. CAREFUL secrets | W-D7 |
| B13 | split into AS2 to AS6 (the asus review): asus host detail into modules | hosts/asus-b460m/configuration.nix, modules/homelab/ollama-host.nix, modules/hardware | see AS2 to AS6 | see AS2 to AS6 |
| B14 | lenovo DNS rewrites derived from `sam.fleet.edge` | modules/homelab/adguardhome.nix, hosts/lenovo-21CB001PMX/configuration.nix | none required. CAREFUL DNS: parity same, else stop | B10 |
| B15 | execution-pool lane wrappers to a pkgs/ package with tests | modules/workers/execution-pool.nix, pkgs | acer, msi (guests); execution-pool-vm owed to an admitted builder | B7, B16, W-D1 to W-D3, W-D13, W-D16 |
| B16 | split into W-D6 (adapter config behind a gate) and W-D4 (stop reading hosts/msi-ms7758/exec-pool.nix) | modules/workers/default.nix, hosts/msi-ms7758 | see W-D4, W-D6 | see W-D4, W-D6 |
| B17 | workers/core.nix split into five or six files by concern, no content change | modules/workers | none expected; import depth can reorder, parity decides | B15, B16, B18, W-D1, W-D3, W-D6, C2b |
| B18 | codex-auth refresh program to its own Python file under ruff | modules/workers/codex-auth.nix | acer. CAREFUL secrets: one refresh run after deploy | B16, other acer movers, W-D1, W-D2, W-D8 |
| B20 | ntfy.nix review (PR 1000): the port as a `sam.fleet.listeners` entry (a scoped rule) instead of `allowedTCPPorts` on every interface, with `auth-default-access` stated or tightened; `baseUrl` defaulted from `sam.fleet.ntfy.url`; the header and log-override comment trimmed | modules/homelab/ntfy.nix, modules/core/fleet.nix | lenovo (firewall rule). CAREFUL firewall: `iptables-save` on lenovo before and after, then one page each from acer and black-pi | B3, A5, AS4, W-D9, other lenovo movers |
| B21 | tailscale.nix review (PR 1000): an enable option (import no longer turns it on); the bash autoconnect onto upstream `authKeyFile`/`extraUpFlags` where they serve; `restartIfChanged = false` stated or dropped; the essay comments cut | modules/homelab/tailscale.nix, modules/roles/homelab-server.nix | lenovo. CAREFUL secrets, firewall, tailscale on lenovo: `just dry-activate lenovo` shows what restarts, and the tailnet answers after deploy | B3, B11, B22, other lenovo movers |
| B22 | cluster-watchdog.nix and journal-collector reviews (PR 1000): cluster-watchdog gets an enable; its ntfy topic becomes a value journal-collector reads instead of the regex over its script (journal-collector.nix:57-66); the essay comments (cluster-watchdog.nix:47-51, :93-98) cut | modules/homelab/cluster-watchdog.nix, modules/homelab/journal-collector.nix, modules/roles/homelab-server.nix | lenovo (journal-collector config) | B2, B3 first; B11, B21, B23 |
| B23 | journal-collector review (PR 1000): the 24-line header cut to the allowed kinds; lenovo's alloy swap cap and its assertion (hosts/lenovo-21CB001PMX/configuration.nix:30, :162) into journal-collector.nix; journal-metrics imports node-exporter instead of only asserting it | modules/homelab/journal-collector.nix, modules/homelab/journal-metrics.nix, hosts/lenovo-21CB001PMX/configuration.nix | none expected, parity decides | B2, B3, B11, B22, any other lenovo host-file PR, C2b |
| B24 | nav-metrics review (PR 1017, finding 2): a gate-probe case with `homelab.navMetrics.enable = false` | scripts/gate-probe.nix and scripts/test-nav-metrics.py, as scripts/test-shunt-metrics.py reads `shuntMetrics.enable` (gate-probe.nix:723-733) | none (checks only) | any other gate-probe PR |
| B25 | nav-metrics and shunt-metrics review (PR 1017, findings 3, 4): nav-metrics' `collector` takes `out` like shunt-metrics'; `sandboxed` renamed for what it holds (for example `oneshotBase`) in both | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix | none | C2b |
| W-D1 | in flight (PR 1013): the two safety findings of the workers/default.nix review: (1) the SSH-key half: the host user's SSH key never bound into a guest (:686-689, :608-610), with an assertion refusing `~/.ssh` paths in `credentials`; (2) one path-only odd-path guard, monitoring's, in front of the anthropic, llm-gateway and openai routes (:792-803, :853-899) | modules/workers/default.nix, scripts/test-workers-eval.py, scripts/test-codex-egress.py | acer, msi (dev-env-egress.Caddyfile and its unit, from (2)); deployed to both after merge. CAREFUL tokens: workers-eval-test, codex-egress-test, then one Claude and one Codex call from a slot | B15, B16, B17, B18, every other W-D row |
| W-D2 | workers review (2), the remainder after W-D1: GitHub's whole-URI `@odd` (:109) onto W-D1's guard, or kept with the reason (a query may carry `//` or `%2f`) | modules/workers/default.nix, scripts/test-codex-egress.py, scripts/test-workers-eval.py | acer, msi (dev-env-egress.Caddyfile and its unit). CAREFUL tokens: rerun the egress tests, execution-pool-vm owed to an admitted builder, one Claude and one Codex call from a slot after deploy | W-D1, W-D3, B15, B16, B18, every other W-D row |
| W-D3 | workers review (3): GitHub egress (site, filter route, push site, push-filter unit, token prepare, gh path unit) to a new `github-egress` file in modules/workers with `signed` and `graphqlMatcher` helpers; fleet mode an explicit argument, not a pseudo-instance; `@adminRepo` dropped | modules/workers/default.nix, a new `github-egress` file in modules/workers | none if the Caddyfile stays byte-identical (hard); else acer, msi (Caddyfile, egress unit). CAREFUL tokens, firewall (port 4190): test-workers-eval.py, then a slot push and PR create on acer and on msi | W-D2, W-D4, B15, B16, B17, every other W-D row |
| W-D4 | workers review (4), B16 part 2: the remote slot count declared once in modules/core/fleet.nix (a per-host `poolSlots` or a field on the github-egress listener), read by msi's exec-pool.nix and by default.nix | modules/workers/default.nix, modules/core/fleet.nix, hosts/msi-ms7758/exec-pool.nix, scripts/test-workers-eval.py | none (the value stays 4) | B7, W-D3, any other modules/core/fleet.nix PR, every other W-D row |
| W-D5 | workers review (5): delete `shutdownNotice` with gaming.nix:83 and its test-workers-eval.py case (or derive the time from `sam.powerSchedule.poweroff`); the Herdr hook and restart notice to a new `herdr-surface` file in modules/workers | modules/workers/default.nix, modules/specialisations/gaming.nix, scripts/test-workers-eval.py, a new `herdr-surface` file in modules/workers | none | the AS rows (the review named B13, now split into them), W-D3, every other W-D row |
| W-D6 | workers review (6), B16 part 1: the adapter's `services.devEnvironments` values behind `mkIf (dev.instances != {} || dev.retired != [])`, `user` and `uid` kept unconditional for lenovo's jumpHosts; the herdr-machines and jumpHosts assertions (:1092-1104) to a flake-level check or flake-modules/hosts-option.nix; the :271 comment | modules/workers/default.nix, flake-modules/hosts-option.nix or a check file | none. CAREFUL lenovo's ssh_config: parity must say same | B17, W-D1, W-D5, every other W-D row |
| W-D7 | workers review (7): a read-only `port` on native-otel-relay read by default.nix:973-975, mcp.nix:43 and codex instead of the 4319 literal | modules/homelab/native-otel-relay.nix, modules/workers/default.nix, modules/programs/cli/claude-code/mcp.nix, modules/programs/cli/codex/default.nix | none | B2, B12, D4 (codex), D12 to D20 (mcp.nix), every other W-D row |
| W-D8 | workers review (8): the gh token from `gh auth token --hostname github.com` with GH_CONFIG_DIR at the credential, not awk over hosts.yml (:289-302) | modules/workers/default.nix | acer (prepare script). CAREFUL tokens: one signed REST call from a slot after deploy | W-D3, B18, every other W-D row |
| W-D9 | workers review (9): `refsHeld` and the `ghServes` assertion (:1136) count running instances only; drop the `sops.secrets ? claude_oauth_token` test (:806) for `hostSecrets.enable`; one address helper from fleet.nix for `fleetFrom` (:96-102) and network.nix:31 | modules/workers/default.nix, modules/core/network.nix or modules/core/fleet.nix | none | W-D3, B2, AS4, every other W-D row, B20 |
| W-D10 | workers review (10): comment fixes outside `''` bodies at :271, :721-723, :110, :931-932, :665 and the host names at :83, :88, :92, :678, :827; the Caddy `#` lines (:40, :117, :119, :144, :150) stay, since they move the Caddyfile | modules/workers/default.nix | none | W-D3, W-D5 (same lines), every other W-D row |
| W-D11 | workers review (11): the internal `sam.workers.guestModules` renamed (for example `sam.workers.fleetHome`); host files settle on one namespace instead of mixing the five aliases | modules/workers/default.nix, flake-modules/nixos-configurations.nix, hosts/acer-swift/configuration.nix, scripts/seventh-host-probe.nix, docs | none. Runs alone: it touches nixos-configurations.nix | everything |
| W-D12 | workers review (12): `records.kinds` from `lib.importJSON` of metrics/records.json (the `guest` kinds); the source regex in scripts/test-guest-records.py dropped | modules/workers/default.nix, scripts/test-guest-records.py | none if the order is kept; else acer, msi (records unit argv) | W-D3, every other W-D row |
| W-D13 | workers review (13): `PATCH /repos/<held>/pulls/N` through the push filter so a slot edits only its own task's PR, or the gap stated in the `ownRefs` description; enforcing it is the coordinator's call | modules/workers/default.nix, pkgs/exec-pool-push-filter | acer, msi. CAREFUL tokens | W-D3, B15, every other W-D row |
| W-D14 | workers review (14): the no-verify guard (:366-382) described as advisory, the server-side filter and the scheduled gate named as the controls, or its pattern extended | modules/workers/default.nix | none for the comment; acer and msi guests if the script changes | W-D10, every other W-D row |
| W-D15 | workers review (15): the guest Claude pin (:477-500) to a pkgs/ package or the flake overlay, the selection kept here | modules/workers/default.nix, pkgs, the flake overlay | none if the derivation is identical | W-D3, W-D5, every other W-D row |
| W-D16 | workers review (1), the half PR 1013 left: the `gh-hosts.yml` login bound only into an instance that lists it, not every instance without `egress.github.repos`; with it PR 1013's owed follow-ups: the key text at docs/records/execution-pool-credentials.md:22 and docs/nspawn-workers.md:31, :414, and the now-redundant `id_ed25519` assertion at modules/workers/execution-pool.nix:364 | modules/workers/default.nix, modules/workers/execution-pool.nix, scripts/test-workers-eval.py, docs/records/execution-pool-credentials.md, docs/nspawn-workers.md | none expected (no instance without repos exists; parity decides). CAREFUL tokens | after W-D1; every other W-D row, B15, B7 |
| B19 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab (outside monitoring/), modules/workers | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane C: modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| C1 | done (PR 1002): prometheus.nix: ports from listeners, one static_configs builder for node and GPU jobs, shared readDir helper | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/dashboards.nix | none | A5, AS4 |
| C2 | node-exporter: gpu-exporter imported explicitly; textfile writer as a oneshot unit | modules/homelab/monitoring/node-exporter.nix, modules/homelab/monitoring/gpu-exporter.nix | lenovo, acer, msi, asus, black-pi; nixos-textfile-check | B6, every other mover, C2b |
| C3 | done (PR 1001): shipping-check cases from Nix data to rules/tests YAML; its remainder is S4 | flake-modules/shipping-check.nix, modules/homelab/monitoring/rules/tests | none (checks only) | C4, C8 |
| C4 | homelab.nix placeholder rendering replaced by generated rules as in shipping.nix | modules/homelab/monitoring/rules | black-pi; promtool tests in monitoring-check | C3, S1 to S4 |
| C5 | loki-rules beside modules/homelab/loki.nix | modules/homelab/monitoring/loki-rules, modules/homelab/loki.nix | none if the store directory name is kept | B3, C11 |
| C6 | one `homelab.monitoring.server.enable` over prometheus, alertmanager, grafana | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/alertmanager.nix, modules/homelab/monitoring/grafana.nix, hosts/black-pi/configuration.nix | none. CAREFUL state (TSDB, Grafana): parity same is required | C1, C11, C13, C14 |
| C7 | alloy-otlp on upstream `services.alloy` | modules/homelab/monitoring/alloy-otlp.nix | acer. CAREFUL secrets, firewall: one OTLP span accepted end to end, rejected without the token | other acer movers |
| C8 | done (PR 1016), narrowed to what landed: one `x86Checks` option and one `pythonCheck` helper (flake-modules/x86-check.nix): `x86Checks` used by 20 of the 21 `*-check.nix` files (not role-adapters-check.nix), `pythonCheck` by three; 13 lines fewer (+1061/-1074), against the about 150 planned | flake-modules/*-check.nix, flake-modules/x86-check.nix | none (checks only); asus-trial-preflight's drvPath moved by design (script order) | C3, B10, S1 to S4, C14 |
| C8b | `x86Checks` and `pythonCheck` must show their benefit or be inlined again: either the remaining check files adopt them (flake-modules/runtime-host-vm-test.nix, flake-modules/rf-beacons-rs.nix, flake-modules/llm-bench.nix and any other with its own x86 guard or Python scaffold), with the line and duplication counts stated before and after (C8 planned about 150 fewer lines and saved 13), or the two helpers are inlined again. The next whole-unit review of flake-modules decides which, on those numbers | flake-modules/x86-check.nix, flake-modules/runtime-host-vm-test.nix, flake-modules/rf-beacons-rs.nix, flake-modules/llm-bench.nix, flake-modules/*-check.nix | none (checks only); parity decides | A13, C15, S1 to S4, B10, C11, C17, D12, D13 |
| C9 | lib/firewall.nix: delete the uncalled `admitsPort` | lib/firewall.nix | none. CAREFUL firewall: parity same | |
| C10 | stylix follows root nur and flake-parts | flake.nix, flake.lock | runs alone; any host may move with the lock | everything |
| C11 | readers of `homelab.loki.port` take `sam.fleet.loki.port`; drop the redundant option | modules/homelab/loki.nix, modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/grafana.nix, flake-modules/monitoring-check.nix | none | B3, C1, C5, C6, S1 to S4, C13, C8b, C17 |
| S1 | shipping-check review (1, 9): read the rule file black-pi loads, picked from `rule_files` by base name with its context restored as monitoring-check.nix:58-62 does, instead of importing modules/homelab/monitoring/rules/shipping.nix again; drop the assert (:85-86) and the comment (:10); wrap the header | flake-modules/shipping-check.nix | none (check only) | S2, S3, S4, C4, C8, C11, C1 if reopened, C13, C8b |
| S2 | shipping-check review (2, 3), owner's choice: delete scripts/shipping-names.py and shipping-check.nix:100-110 and rely on grafana-dashboards-check (preferred); or keep the collector-only vocabulary, grep each seed's expected message, add a `tunedBy` seed, pick the seeded panel by datasource type, and say in the header why it stays | flake-modules/shipping-check.nix, scripts/shipping-names.py, docs/records/shipping-risk-tiers.md (:106-107), scripts/pool_merge_check.py if its check map changes | none | S1, S3, S4, C4, C8, C11, B6, any grafana-dashboards-check PR, C15, C8b |
| S3 | shipping-check review (4, 5, 7, 8): promtool cases for PrLeadTimeHigh, ReviewFirstPassLow, ShippingCollectorStale's age path and one `shipping.policy` record, their keys pinned in `sizedFor`; the build fails on an alert with no case or a policy key neither pinned nor listed as annotation-only; annotations.yaml:38 renamed; YAML anchors for alerts.yaml:356-451 optional | flake-modules/shipping-check.nix, modules/homelab/monitoring/rules/tests/shipping | none | S1, S2, S4, C4, C8, C11, C8b |
| S4 | shipping-check review, the C3 remainder: tests/shipping run by monitoring-check's `monitoring-rules-tests` loop (shipping.yaml and its unannotated copy rendered beside homelab.yaml), shipping-check.nix:111-118 dropped; after S1 and S3 | flake-modules/monitoring-check.nix, flake-modules/shipping-check.nix | none | S1, S2, S3, C4, C8, C11, C8b, C17 |
| C2b | textfile collector helper (B6's first half, drafted in PR 1017): one function beside node-exporter.nix that returns a collector's `--collector.textfile.directory` flag and its `d <dir> 0755 <owner> - -` tmpfiles rule from the caller's own module, so list order and drvPaths stay put; every textfile writer calls it; the test VMs that set the flag themselves (flake-modules/grafana-dashboards-check.nix, flake-modules/alert-fire-resolve-vm-check.nix, flake-modules/backup-metrics-vm-check.nix) keep their literal flag | modules/homelab/monitoring/node-exporter.nix (or a new file beside it), modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix, modules/homelab/shipping-metrics.nix, modules/homelab/scheduled-gate.nix, modules/homelab/alert-investigations.nix, modules/homelab/exec-pool.nix, modules/homelab/exec-pool-legacy-sessions.nix, modules/homelab/journal-metrics.nix, modules/workers/core.nix, modules/workers/default.nix | none expected for most callers; lenovo moves if shipping-metrics gains the tmpfiles rule it lacks today (name it, or keep it rule-less); nixos-textfile-check, grafana-dashboards-check | C2, B25, every W-D row, every other PR on those files |
| C13 | prometheus.nix review (PR 1002): the public probe names (`*.sammasak.dev`) and the auth regexp from `sam.fleet.edge`; the rule-file list from the rules directory instead of by hand | modules/homelab/monitoring/prometheus.nix | none expected (same list and names); black-pi if the order changes | C6, C11, C14, S1 |
| C14 | done (a7d3769c, PR 1028): `jsonFiles` in the `{ lib }`-only modules/homelab/monitoring/lib.nix, read by prometheus.nix and dashboards.nix; prometheus.nix imports lib.nix, not dashboards.nix, and passes no `hosts`; dashboards.nix fills `node` directly, with no lookup map | modules/homelab/monitoring/dashboards.nix, modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/lib.nix | none | C6, C13 |
| C15 | grafana-dashboards-check.nix (659 lines; readability and simplicity 7 in PR 1016's review keep it from counting) split into files by concern | flake-modules/grafana-dashboards-check.nix, new files in flake-modules | none (checks only) | C8b, S2, C17 |
| C16 | read-only, no diff: the next whole-unit review of flake-modules, every file read, stating each unit's overall grade (PR 1016's review stated none) and C8b's numbers | none | none | none |
| C17 | the inventory deficiencies the PR 1016 check files still carry (section 1, "Left (inventory)"), one PR per file: exec-pool-push-filter `-I`, authentik-backup `hasInfix`, backup-metrics unit list, backup-metrics-vm inline test, authentik-task-history `builtins.head` and ExecStart split, journal-collector writeText, asus-capacity literals, app-manifest Caddy scrape, loki and llm-gateway-asus message matching, exec-pool-db assert chain and "Mon-Fri 21:00", alert-fire-resolve-vm wait, monitoring-check `substring 33` and rule file names | the named flake-modules/*-check.nix file of each PR | none (checks only) | C8b, C11, C15, S4, the other PRs on the same file |
| C12 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane D: modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| D1 | done (PR 995): one PATH-prefixed hook helper inside modules/programs/cli/claude-code (no rename) | modules/programs/cli/claude-code | none | D3, D10 |
| D2 | small duplicates: pi-coding-agent, `programs.fish.enable`, statix, sddm dependencies, blueman; herdr `$DRY_RUN_CMD` to `run` | modules/programs/cli/pi, modules/home/pi-harness, modules/programs/cli/claude-code/default.nix, modules/programs/cli/dev-tools, modules/programs/cli/herdr, modules/desktop/sddm, modules/desktop/common/programs/waybar | lenovo, acer, msi, asus (home-manager-path) | D1 (done), A8, A9, every other mover |
| D3 | one HM wiring point: the sharedModules selection moves into modules/home/default.nix; factum, nix-audit and cli-tools fold into one module | flake-modules/nixos-configurations.nix, modules/home/default.nix, modules/programs/cli/factum.nix, modules/programs/cli/nix-audit.nix, modules/programs/cli/cli-tools | lenovo, acer, msi, asus likely (merge order, docs/flake-wiring.md); `just diff` must show order only. Runs alone | everything |
| D4 | codex: delete the undeclared `openai_api_key` code; native-otel.nix into codex/; one gate condition | modules/programs/cli/codex, modules/programs/cli/native-otel.nix | lenovo, acer, msi, asus | D3, every other mover, D22 |
| D5 | pi-harness into modules/programs/cli/pi, gated on `sam.profile.pi` | modules/home/pi-harness, modules/programs/cli/pi, modules/home/default.nix | msi, asus (lose pi; confirm unused there) | D2, D3, D25, A17 |
| D6 | flake-update and repo-sweep only on the coordinator host | modules/programs/cli/flake-update, modules/programs/cli/repo-sweep | acer, msi, asus. CAREFUL state: repo-sweep deletes checkouts | other acer, msi, asus movers |
| D7 | hyprlock target off instead of three mkForce; gtk blocks deduplicated; waybar and niri colours from Stylix | modules/desktop | lenovo, acer; owner looks at the desktop | A8, A9, D2, D8, D8a to D8e |
| D8 | replace each script with a typed Python or Nix-built tool (writers or writeShellApplication only where the script is under about ten lines), one script per PR, starting with the three that have real defects: screen-record, wallpaper-select, ClipManager's shared /tmp to a per-user runtime dir (D8a to D8c, then D8d, D8e). Owner rule: no new .sh; shell on touched paths is ported. Each PR names msi, is deployed, says that what a human exercised by hand cannot be exercised in a slot (no display), and ships with a unit test of its logic. Review (6) (errexit traps) and (9) (restating comments) go into each script's PR | modules/desktop/common/scripts, modules/desktop/niri/home.nix, modules/core/packages.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8a | desktop scripts review (1, 2): screen-record keeps its output path in `$XDG_RUNTIME_DIR` from start to stop, stops only this user's recorder and waits for the file, and aborts with a message on an empty slurp region | modules/desktop/common/scripts, modules/desktop/niri/home.nix (its binds) | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8b | desktop scripts review (3, 4): wallpaper-select reads a store path of assets/wallpapers instead of four runtime probes, maps the selection to its path with no fd regex, drops `awww init` (awww.service owns the daemon), and notifies only after `awww img` succeeds | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8c | desktop scripts review (5): ClipManager's previews in a fresh per-user directory under `$XDG_RUNTIME_DIR` instead of the shared /tmp/cliphist_rofi_previews; rofi's cancel, delete and wipe exits handled explicitly; gawk a declared input or its `match` gone | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8d | desktop scripts review (7): screenshot without the `m` mode (hyprctl, absent under niri) and the unbound `p`; the swappy config declared through Home Manager with a strftime `save_filename_format` instead of rewritten each run | modules/desktop/common/scripts, modules/desktop/niri/home.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring | A7, A9, D2, D7, D16, every other D8 row |
| D8e | desktop scripts review (8): default.nix's `hypr/scripts/` xdg.configFile entries gone, niri's binds on the packaged tools, and the scripts' tools out of modules/core/packages.nix where no other caller needs them (cliphist, wl-clipboard and hyprpicker stay for niri's own callers); after A9 | modules/desktop/common/scripts/default.nix, modules/desktop/niri/home.nix, modules/core/packages.nix | lenovo, acer (desktop specialisation), msi and asus (gaming specialisation): the PR names msi, whose desktop closure changes; asus deploys only while the paddock agent is not measuring, system-path too | A9 first; A7, A9, D2, D7, D16, every other D8 row |
| D9 | done (PR 999): agent-options.nix options into the modules that implement them | modules/core/agent-options.nix, modules/core/agent-assertions.nix, modules/programs/cli/coordinator-wakeup.nix, modules/programs/cli/claude-code, modules/programs/cli/herdr | none | D1 (done), D3, D4, any lane A PR on modules/core/agent-*.nix |
| D10 | rename modules/programs/cli/claude-code/mcp.nix to `settings.nix` | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, modules/core/packages.nix, CLAUDE.md, docs/herdr.md, docs/modernization.md (its own mcp.nix pointers) | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D11 | read-only, no diff: confirm `programs.claude-code.context`, `skills`, `agents`, `plugins` and `marketplaces` in the home-manager revision pinned in flake.lock (read that locked source, not a store copy) and post the answer on #295 | none (reads flake.lock and the pinned home-manager source) | none | none |
| D12 | claude-code review (1): a `pathExists` assertion for each unconditional base hook (check-git-state.sh, validate-bash.sh, check-loop.sh, validate-manifest.sh, validate-nix.sh at mcp.nix:194, 209, 214, 256, 261) beside check-heavy-build.py's (:66-71), with an evaluation test that a skills pin lacking one fails; a PATH prefix only for a hook shown to need its tools | modules/programs/cli/claude-code/mcp.nix, the evaluation test in flake-modules | none for the assertions; lenovo, acer, msi, asus if a PATH prefix is added | D10, D14, D15, D16, D17, D18, D19, D20, C8b |
| D13 | claude-code review (2): skills.nix:27-43 onto upstream `programs.claude-code.context`, `skills` and `agents` (`pinAdapter` to `agents.<name>`); starts only after D11 confirms those options in the pinned revision | modules/programs/cli/claude-code/skills.nix, flake-modules/role-adapters-check.nix | lenovo, acer, msi, asus (home files; `just diff` must show the same link targets) | D11 first; D3, D10, D18, C8b |
| D14 | claude-code review (6): prunePluginState (mcp.nix:285-337): anchor the data-dir match (:304), compute the `@` split once (:288, :325), quote the declared names in regex and shell, and keep `rm -rf` to exact matches; weigh upstream `plugins`/`marketplaces` from D11's answer | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus. CAREFUL state: activation deletes plugin data; one host first, `~/.claude/plugins` listed before and after | D11 first; D10, D12, D15 to D20, every other mover |
| D15 | claude-code review (7): settings as `lib.mkMerge` with `mkIf` instead of the `//` chain (mcp.nix:106-276); `permissions` set once instead of default.nix:26 and mcp.nix:119 (no `{}` when hostOtel is off) | modules/programs/cli/claude-code/default.nix, modules/programs/cli/claude-code/mcp.nix | none expected when settings.json is unchanged; parity decides | D2, D10, D12, D14, D16 to D20 |
| D16 | claude-code review (9): one install: drop `package = pkgs.claude-code` (mcp.nix:75, upstream's default) and the second claude-code in modules/core/packages.nix:41 | modules/programs/cli/claude-code/mcp.nix, modules/core/packages.nix | lenovo, acer, msi, asus (system-path) | A7, A9, D8, D8a to D8e, D10, D12, D14, D15, D17 to D20, every other mover |
| D17 | claude-code review (10): the `2.1.300` onboarding version (mcp.nix:415) and the comments at :118, :123, :140 checked against the packaged claude-code version by an evaluation assertion or derived from it | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus if derived from the package; none for an assertion | D10, D12, D14, D15, D16, D18, D19, D20 |
| D18 | claude-code review (3, 8): curried `skillsSrc` (mcp.nix:5, skills.nix:3) to an option read through `osConfig` (for example `sam.claude.skillsSrc`) or `_module.args`; the resource-attribute join (mcp.nix:44-46, native-otel.nix:20) to one derived value | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, flake-modules/role-adapters-check.nix, modules/core/agent-options.nix, modules/programs/cli/native-otel.nix | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D19 | claude-code review (11): one plain `hook name timeout` helper for the six raw hook records (mcp.nix:192-196, 207-216, 229-233, 254-263); not `pathHook name t [ ]`, which puts the current directory on PATH | modules/programs/cli/claude-code/mcp.nix | none expected (settings.json unchanged) | D10, D12, D14 to D18, D20 |
| D20 | claude-code review (4, 5, 12, 13): wrong comments (mcp.nix:359 four repos for three; :380-382 `osConfig.sops.secrets` is in scope and ~/.env is a fallback), the banner and restatement at :427-429, the em dash printed at :330, `find`/`head`/`grep` from the activation PATH at :436, the unretried ping noted at :342-357; the githooks loop (:359-370) to modules/programs/cli/git or repo-sweep | modules/programs/cli/claude-code/mcp.nix, modules/programs/cli/git or modules/programs/cli/repo-sweep | lenovo, acer, msi, asus (the :330 and :436 script bodies); none for comments alone | D6, D10, D12, D14 to D19 |
| D22 | claude-code review on PR 999 (14): the telemetry assertion (options.nix:88-123) checks a declared value instead of probing Home Manager config and `pname == "codex"`, or moves to the codex module; `sam.herdr.trustedDirs` (options.nix:9) to modules/programs/cli/herdr/options.nix | modules/programs/cli/claude-code/options.nix, modules/programs/cli/herdr/options.nix, modules/programs/cli/codex | none expected, parity decides | D4, D10, D18, D24, D25 |
| D23 | agent-options.nix review (PR 999): the import shim deleted; modules/roles/base.nix:12 and modules/workers/default.nix:463 import the two options files, and cliTools moves with D3 | modules/core/agent-options.nix, modules/roles/base.nix, modules/workers/default.nix | none expected; import order can reorder, parity decides | D3 first; D24, every W-D row, C2b |
| D24 | agent-assertions.nix review (PR 999): the surface pin (:11-94) checked against the option declarations instead of 20 hand-restated types and defaults, and the file named for what it holds | modules/core/agent-assertions.nix, modules/roles/base.nix if the name changes | none | D22, D23 |
| D25 | herdr review (PR 999): the fish `pi` wrapper gated on `profile.pi` like the .ts beside it (default.nix:71 vs :92); `coordinatorWakeup.interval` and `maxBudgetUsd` typed (options.nix:58-67) | modules/programs/cli/herdr | the devTools hosts where `profile.pi` is false (home files); none for the types | D2, D5, D22, D26 |
| D26 | coordinator-wakeup review (PR 999): the daily report once, not in both platform-delivery-record and coordinator-report-daily (:34, :388, :404); the 2000-character prompt (:256) from a file; one PATH/XDG_STATE_HOME Environment value for :300, :354, :369; the platform-delivery-record timer from `reportTimer` (:384-391) | modules/programs/cli/coordinator-wakeup.nix, modules/programs/cli/coordinator-report.sh | lenovo (user units); the next daily report lands once | D3, D25 |
| D21 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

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
| AS7 | asus review (8, 9): `pkgs.grub2_efi` (:135-136) to modules/hardware/windows-dual-boot.nix for every dual-boot host with a gaming entry; the unused shunt-metrics import dropped on asus and msi | modules/hardware/windows-dual-boot.nix, hosts/asus-b460m/configuration.nix, hosts/msi-ms7758/configuration.nix | msi (gains grub2_efi); asus none | every other AS row, B6, any other msi host-file PR, A15, A19 |
| AS8 | asus review (10): `retired = [ a624 s138 s130 ]` (:145-149) dropped once a runtime check on asus shows the trash empty | hosts/asus-b460m/configuration.nix | asus (trash units and timer go). Deploy only when the paddock agent is not measuring | every other AS row |

### Cross-lane: CLAUDE.md

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| E1 | the comment blocks of 300 characters or more in CLAUDE.md's own command list (the `bash` block under Build & Deploy Commands): each shortened, or moved to the doc it describes with one pointer line left | CLAUDE.md, the docs/ files a moved block lands in | none (markdown only) | D10 and any other PR on CLAUDE.md; see Start order |

### Start order

First PR 1, the parity command (brief 275). Then most duplication removed for least risk, one PR per lane at a time, all
expected drvPath none; CAREFUL only B1 (firewall), B12 (secrets) and C9 (firewall). Merged: A1, B6, C1, D1, A3, B1, C3,
D9, C8 (PRs 1014, 1017, 1002, 995, 1003, 1000, 1001, 999, 1016). Next A2, B12, C9; then A5; then A13; then C8b. The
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
on their files, and their lane's sweep follows them. A22 and C16 are read-only and run in any slot; C16 comes after C8b,
whose numbers it judges. D23 counts as a modules/workers/default.nix PR, one at a time with the W-D rows.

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
