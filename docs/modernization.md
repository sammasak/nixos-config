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

Grade scale: 9 or more means "approve unchanged"; five small units reach it today. Host names are short: lenovo, acer, msi,
asus, black-pi, naked-pi. "all" means imported through `modules/roles/base.nix` or `flake-modules/nixos-configurations.nix`.
CAREFUL marks DNS/AdGuard on lenovo, secrets, firewall rules or stateful data.

Summary: 175 units graded; mean 6.6. Grades: 4 (4 units), 5 (17), 6 (57), 7 (61), 8 (31), 9 (5: flake-modules/systems.nix,
flake-modules/templates.nix, flake-modules/flake-parts-modules.nix, modules/programs/cli/tui,
modules/programs/gui/viewers). Lowest: modules/workers/default.nix, hosts/asus-b460m/,
modules/desktop/common/scripts/, flake-modules/shipping-check.nix (4 each). Done when every row reads 9 or more on an
independent review of its current head.

Running count, 30 Nov 2026: rows at 9 or more: 0 of 175. A row's grade comes only from an independent whole-unit review
of the merged head, taken from the table that every #295 PR review ends with; the inventory grades above do not count.

Comment lines (tracked .nix and .py files), 30 Nov 2026 at main `9e422031`: 3094 (2353 in .nix, 741 in .py), from
brief 292's "Enforcement baseline totals" comment on #295. "The enforcement PR" below is PR 1008, brief 292's PR (not
GitHub #292).

statix and deadnix findings, 30 Nov 2026 at main `9e422031`: statix 112 in 65 files, deadnix 2 in 2 files, from the
same comment.

## 1. Inventory

Columns: lines (`wc -l`, whole unit with its data files), responsibility, hosts, custom options declared (option
leaves), grade /10, top deficiencies (at most three).

### modules/core

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/core/agent-assertions.nix | 97 | cross-module checks on the Herdr and telemetry stack | all, guests | 0 | 6 | Reads `sam.herdr.*` and the HM herdr unit without importing either; string probes (`pname == "codex"`, :80); unit checks belong beside the unit |
| modules/core/agent-options.nix | 186 | options only: herdr, claude, cliTools | all, guests | 22 | 6 | Options live apart from their implementations in modules/programs/cli; 8 `coordinatorWakeup.*` set only by lenovo, `autoCompactWindow` by none; `maxBudgetUsd` a regex string, `interval` untyped str |
| modules/core/always-on.nix | 21 | never sleep, ignore the lid | lenovo, acer, msi, asus, black-pi | 0 | 6 | 5 logind `mkForce` only to beat core/laptop.nix, making its lid settings dead; header describes no host; disables targets thermal.nix hooks |
| modules/core/automation.nix | 81 | nix gc/optimise, HM backup cleanup, autoUpgrade ban | all | 0 | 6 | Scheduled `nix.optimise` redundant with `auto-optimise-store` (system.nix:152); nice/IO block copied for gc and optimise (:70-80); three concerns, no enable |
| modules/core/boot.nix | 40 | bootloader, kernel, binfmt | all | 0 | 6 | `systemd-boot.enable` not mkDefault, so windows-dual-boot.nix and pi-sd-image.nix mkForce it; hand-written appimage binfmt duplicates `programs.appimage.binfmt` |
| modules/core/fleet.nix | 527 | read-only fleet LAN facts and schema | all, lib/app-manifest | 40 | 7 | Schema and data in one file; `lanCidr`, `deployer`, `edge` plain str; port 5000 and storeCaches duplicate store-cache.nix, Sunshine ports duplicate gaming.nix |
| modules/core/fonts.nix | 42 | desktop fonts and fontconfig | desktop boots (lenovo, acer spec, msi/asus gaming spec, inferred) | 0 | 6 | Duplicates Stylix fonts in themes/Catppuccin, with a different monospace; desktop-only config in core |
| modules/core/laptop.nix | 30 | laptop power, touchpad, tray | lenovo, acer | 0 | 5 | Lid "suspend" overridden by always-on.nix on both its hosts (dead); touchpad on headless acer; split from the 7-line roles/laptop.nix shim |
| modules/core/memory-budget.nix | 148 | memory caps and summed-budget assertion | all; active on lenovo only | 6 | 7 | Only lenovo sets `sam.memory.ram`, while runtime-host.nix sets nix-daemon MemoryMax directly; hand-rolled size parser cannot read `infinity` or `%` |
| modules/core/network.nix | 171 | hostname, NM, firewall rendering and audit | all | 0 | 6 | CAREFUL firewall. Audit regex-parses rendered extraCommands (:42-57); comment at :104 will go stale; SSH port written in services.nix, fleet.nix and here |
| modules/core/packages.nix | 83 | system package set | all | 0 | 6 | Lists split around `just` only to keep drvPaths (:49-51); `git` duplicates `programs.git.enable`; about 15 desktop tools gated here, not in modules/desktop |
| modules/core/power-schedule.nix | 190 | Wake-on-LAN waker, poweroff, night throttle | all; active lenovo, msi, asus, acer | 3 | 7 | Custom `wol-<nic>` unit beside upstream `networking.interfaces.<if>.wakeOnLan` it also sets; unit prefix re-derived in gaming.nix:80; three behaviours in one file |
| modules/core/resource-hygiene.nix | 35 | zram, journald, oomd, sysctl | all | 0 | 8 | `SystemMaxUse` plain value that rf-lab.nix must mkForce; one restating comment (:22) |
| modules/core/services.nix | 61 | sshd hardening plus desktop services | all | 0 | 6 | Desktop services (pipewire, blueman, gvfs) in core behind `sam.desktop.enable`; `ports = [ 22 ]` and `PubkeyAuthentication` restate defaults |
| modules/core/sops.nix | 80 | per-machine operator secrets | all; enabled lenovo, black-pi, acer, msi, asus | 1 | 8 | CAREFUL secrets. Reads `services.devEnvironments` without importing modules/workers; long comments that belong in secrets/.sops.yaml |
| modules/core/ssh-known-hosts.nix | 86 | pinned host keys, StrictHostKeyChecking | all, guests | 0 | 7 | A NixOS module imports flake-modules/hosts.nix (:23), a layering inversion; regex parsing of known_hosts; fragile mkOrder/mkAfter on `extraConfig` |
| modules/core/store-cache.nix | 110 | harmonia cache and LAN substituters | all; enabled lenovo, acer, msi, asus | 2 | 8 | Keys and port 5000 duplicate fleet.nix (:139, :437), kept in step by an assertion |
| modules/core/store-upload.nix | 277 | post-build-hook upload queue to acer | all; active msi, asus, acer | 0 | 5 | No enable, `receiver = "acer-swift"` hard-coded; about 200 lines of inline bash; writes /run/node-exporter-textfile and reads knownHosts without importing either |
| modules/core/system.nix | 228 | profile/desktop schema, locale, nix, unfree | all | 12 | 6 | Core schema options share a file with locale and nix settings; nix-ld X/GTK libs and gnupg agent on headless Pis; 10-line history comment (:185-194) |
| modules/core/systemd-verify.nix | 165 | build-time systemd-analyze verify | all | 0 | 7 | About 130 lines of shell in two heredocs belong in scripts/ with a test; fixture setup repeated (:58-97) |
| modules/core/users.nix | 84 | primary user, HM base, shadowed-unit activation | all | 0 | 6 | `trusted-users` includes the user, then homelab-agent.nix and rf-lab.nix mkForce it away; dconf, BROWSER, TERMINAL, video/audio groups on headless hosts |
| modules/core/wifi.nix | 41 | home Wi-Fi profile from sops | lenovo, acer, black-pi, naked-pi | 0 | 8 | CAREFUL secrets. Active on import while homelab-agent.nix probes `profiles ? home-wifi`; runbook text in the header |
| modules/core/work-locks.nix | 24 | /run/work-locks shared with guests | all (via modules/workers/core.nix:778) | 0 | 8 | A core module imported from modules/workers, not base; path repeated in workers/core.nix and pkgs/heavy-lock |

### modules/roles, specialisations, themes, hardware, embedded

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/roles/base.nix | 42 | common role: core plus two homelab modules | all | 0 | 7 | Imports homelab modules (native-otel-relay, deploy-target) into base; rf-lab guard probes `options.sam ? rfLab` and unit-name regex |
| modules/roles/embedded.nix | 8 | ESP32 dev role | naked-pi | 0 | 8 | Header describes modules/embedded, not the role; re-imports base.nix |
| modules/roles/homelab-agent.nix | 20 | worker hardening | acer, msi, asus, black-pi | 0 | 7 | ModemManager and trusted-users mkForce duplicated in rf-lab.nix; `autoconnect-retries` depends on wifi.nix without importing it |
| modules/roles/homelab-server.nix | 37 | lenovo control-plane services, watchdog | lenovo | 0 | 7 | Stale comment "acer-swift is the sole worker" (:29); alias history note (:31-32) |
| modules/roles/laptop.nix | 7 | laptop role shim | lenovo, acer | 0 | 7 | Pure two-import indirection over core/laptop.nix and core/wifi.nix, mostly overridden by always-on |
| modules/roles/rf-lab.nix | 84 | 1 GiB Pi appliance constraints | naked-pi | 0 | 7 | `nix.settings` in three statements; three mkForce fights (journald, stylix, fontconfig); regdom "SE" in modprobe text |
| modules/roles/runtime-host.nix | 82 | headless nspawn worker host | acer, msi, asus | 0 | 7 | `stylix.enable = mkForce` fights Catppuccin's unconditional enable; nix-daemon caps bypass sam.memory; RFC1918 list not from sam.fleet |
| modules/specialisations/desktop.nix | 14 | desktop session plus imports | lenovo (default), acer (spec), msi/asus via gaming | 0 | 7 | `services.xserver.enable` for "some GUI apps" is the wrong tool on niri (Xwayland suffices) |
| modules/specialisations/gaming.nix | 140 | gaming boot entry, Sunshine | msi, asus | 1 | 7 | Reads `homelab.ollama.gpuPowerLimit` and `sam.powerSchedule` without importing them; duplicated timer-name logic; Sunshine ports listed again in fleet.nix |
| modules/themes/Catppuccin | 74 | Stylix theme, fonts, cursor | all import; effective on desktop boots and black-pi | 0 | 6 | `stylix.enable = true` unconditional, so runtime-host and rf-lab mkForce it off and headless black-pi keeps it; fonts duplicate core/fonts.nix; capitalised folder name |
| modules/hardware/disko-single-ext4.nix | 37 | dormant disko layout | lenovo, acer | 0 | 7 | A function of a device path, not a module with an option; `enableConfig = false`, nothing checks it against the hardware scan |
| modules/hardware/pi-sd-image.nix | 51 | Pi SD boot, filesystems, root lock | black-pi, naked-pi | 0 | 7 | mkForce on `nix.gc.*` and systemd-boot fight core defaults; GC policy is not hardware |
| modules/hardware/thermal.nix | 164 | thermald/thinkfan, EPP | lenovo, acer | 2 | 6 | Hooks suspend targets that always-on.nix disables on both hosts; restating comments; lenovo-only thinkfan table in a shared module |
| modules/hardware/video/intel.nix | 14 | Intel VA-API | lenovo, acer, msi | 0 | 8 | Ships both media drivers regardless of generation; comment names the wrong gaming host |
| modules/hardware/windows-dual-boot.nix | 42 | GRUB on the Windows ESP | msi, asus | 0 | 8 | mkForce on systemd-boot and `mirroredBoots` only because boot.nix lacks mkDefault; "/boot" hard-coded |
| modules/embedded/default.nix | 54 | ESP32 USB-serial and probe udev | naked-pi | 0 | 8 | Active on import, no enable; hand-built udev strings may overlap probe-rs-tools' rules (unverified) |

### modules/homelab (services)

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/acme.nix | 53 | Cloudflare DNS-01 defaults | lenovo, acer | 1 | 7 | CAREFUL secrets. 6-line resolver essay (:27-32); enable set in the role and in edge.nix:117; resolvers set two ways |
| modules/homelab/sops.nix | 24 | homelab sops age identity | lenovo, acer | 1 | 7 | CAREFUL secrets. Internal toggle no host sets; `sops.age` owned by this file and modules/core/sops.nix through a mkDefault truce |
| modules/homelab/deploy-target.nix | 40 | deploy-rs user, NOPASSWD sudo | all | 0 | 7 | CAREFUL privilege. Active on import; key found by string suffix `lukas@${deployer}` with the user name hard-coded |
| modules/homelab/ntfy.nix | 76 | ntfy-sh server | lenovo | 3 | 6 | CAREFUL firewall: port open on every interface with `read-write` default access. `port` redundant with sam.fleet.ntfy.port (asserted equal, :71) yet read by cluster-watchdog, journal-collector and tailscale; `baseUrl` set only by lenovo |
| modules/homelab/authentik-offhost.nix | 45 | lenovo pulls acer's Authentik dump | lenovo | 0 | 7 | CAREFUL backups. Active on import; verify/rotate script repeats authentik.nix:258-266 and exec-pool.nix:225-233; separate postgresql_16 pin |
| modules/homelab/backup-metrics.nix | 81 | backup timestamps to the textfile | lenovo, acer (inferred) | 1 | 8 | A job-name typo silently creates a stub service (:34); asserts node-exporter without importing it |
| modules/homelab/adguardhome.nix | 326 | AdGuard DNS/DoT, rewrites, textfile, sandbox test | lenovo | 5 | 6 | CAREFUL DNS, firewall. 70-line runtime sandbox test (:150-203) inside the service module; file name vs `homelab.dns`; `tls.domain` only ever its default |
| modules/homelab/tailscale.nix | 188 | subnet router, autoconnect | lenovo | 0 | 6 | CAREFUL secrets, firewall. No enable; imports ntfy.nix only to read its port; 70-line bash autoconnect beside unused upstream `authKeyFile`/`extraUpFlags` |
| modules/homelab/cluster-watchdog.nix | 118 | off-host Prometheus/Alertmanager check | lenovo | 0 | 6 | No enable; reads `homelab.ntfy.port` without importing; hard-codes :9090/:9093 instead of sam.fleet.listeners; essay comments |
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
| modules/homelab/journal-collector.nix + journal-metrics.nix | 373 | Alloy journal to Loki, delivery counters | lenovo, acer, msi, asus, black-pi | 4 | 6 | 24-line header essay; regex-scrapes cluster-watchdog's script, reads `homelab.ntfy.port`; imported and enabled by hand on each of them; 12345 hard-coded twice |
| modules/homelab/loki.nix | 262 | Loki via upstream services.loki | black-pi | 6 | 7 | CAREFUL state (schema periods). `port` redundant with sam.fleet.loki.port (asserted equal) yet read by prometheus.nix and grafana.nix; `ntfyUrl` never set; repeated OnFailure pager; hand-rolled retention parser |
| modules/homelab/native-otel-relay.nix | 157 | credential-isolated OTLP nginx relay | all import; active lenovo, acer, msi, asus | 0 | 6 | CAREFUL secrets: `LoadCredential` hard-codes /run/secrets path instead of `sops.secrets.*.path`; gated on `sam.profile.nativeOtel`; heredoc nginx config |
| modules/homelab/nav-metrics.nix | 125 | transcript nav counts to textfile | lenovo, acer, msi, asus | 0 | 6 | Active on import while its twin shunt-metrics has an enable; host+guest unit layout copied in shunt-metrics |
| modules/homelab/shunt-metrics.nix | 168 | shunt hook decisions to textfile | imported lenovo, acer, msi, asus; on lenovo, acer | 1 | 6 | Duplicates nav-metrics' structure; imported where off; imperative activation cleanup (:70-76); ticket narrative |
| modules/homelab/shipping-metrics.nix | 76 | GitHub/Loki shipping metrics | lenovo | 0 | 7 | Active on import, pinned by assertion; `--deploy-repo nixos-config` hard-coded; another hand-rolled textfile collector |
| modules/homelab/ollama-host.nix (+ .sh) | 185 | Ollama tuning, power cap, pinned pulls | acer, msi, asus | 5 | 6 | Single-host options (`gpuPowerLimit`, `modelDigests` asus only, `promptCacheMiB` never set); mkForce over upstream model loader (:131) |
| modules/homelab/paddock.nix | 186 | Paddock GPU MoE server | asus | 4 | 6 | asus facts in a reusable-looking module; shutdown unit name by splitting hostName; ad-hoc migration in pre-start |
| modules/homelab/postgresql.nix | 159 | one PostgreSQL, peer/scram roles | acer | 5 | 7 | CAREFUL DB, firewall. Active on import; three justified mkForce over upstream auth; global `ip_nonlocal_bind`; PG 16 pin repeated |
| modules/homelab/scheduled-gate.nix | 71 | timed full nixos:qa on main | acer | 1 | 8 | Hard-coded repo URL (:47); hand-built login-shell PATH; textfile boilerplate |
| modules/homelab/alert-investigations.nix (+ .json) | 128 | investigator sessions per alert | lenovo | 3 | 7 | Data file under modules/ loaded by the host with `importJSON ../../modules/...`; `repo`, `maxPerDay` never set; reads sam.herdr.coordinatorWakeup |

### modules/homelab/monitoring

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/homelab/monitoring/prometheus.nix | 367 | Prometheus, blackbox, scrape jobs, rule list | black-pi | 0 | 6 | CAREFUL state. Ports hard-coded (:259-260) though fleet listeners exist; node and GPU static_configs duplicated (:231-252); no enable |
| modules/homelab/monitoring/alertmanager.nix | 215 | routes, inhibitions, ntfy webhook | black-pi | 0 | 7 | Reads modules/homelab/alert-investigations.json from outside its folder; dense Go-template strings; no enable |
| modules/homelab/monitoring/grafana.nix | 181 | Grafana, OIDC, provisioning | black-pi | 1 | 7 | CAREFUL secrets, state. readOnly option used as a constant for one check; datasource validator belongs in dashboards.nix; auth URL hard-coded |
| modules/homelab/monitoring/dashboards.nix | 59 | parse dashboards, fill host variables | black-pi, checks | 0 | 8 | Generalised for a single key; readDir/json idiom duplicated with prometheus.nix:31-33 |
| modules/homelab/monitoring/node-exporter.nix | 59 | node exporter, textfile dir and writer | lenovo, acer, msi, asus, black-pi | 0 | 7 | Hidden import of gpu-exporter.nix on every host; textfile writer is an activation script with `\|\| true`, invisible to alerts; no enable |
| modules/homelab/monitoring/gpu-exporter.nix | 70 | nvidia-gpu exporter | via node-exporter; active asus (inferred) | 2 | 8 | `fields` readOnly constant for one consumer; enable default from fleet data and test seed; port fallback only for a check |
| modules/homelab/monitoring/alloy-otlp.nix (+ .alloy) | 486 | OTLP intake on acer | acer | 0 | 6 | CAREFUL secrets, firewall. Hand-written unit where upstream `services.alloy` exists; :9090 hard-coded; 4318 duplicated in the .alloy file |
| modules/homelab/monitoring/rules/homelab.nix | 87 | planned-off PromQL from power windows | black-pi, checks | 0 | 6 | Text substitution depending on a 10-space indented placeholder; three call sites with the same args |
| modules/homelab/monitoring/rules/shipping.nix (+ shipping-policy.json) | 381 | shipping alerts from policy JSON | black-pi, checks | 0 | 7 | Nix-generated rules compete with static YAML; policy JSON read in three places, quiet hours split across alertmanager and here |
| modules/homelab/monitoring/rules/ (9 yaml) | 1581 | static alert and recording rules | black-pi | n/a | 7 | Hand-kept list in prometheus.nix:198-210, partly again in monitoring-check.nix; homelab.yaml a 531-line catch-all; `query:` annotations hand copies of `expr` |
| modules/homelab/monitoring/rules/tests/ (16 yaml) | 2102 | promtool rule unit tests | checks | n/a | 8 | Found by directory copy, so a rule file without a test is not noticed |
| modules/homelab/monitoring/dashboards/ (14 json) | 9496 | Grafana dashboards | black-pi, checks | n/a | 6 | Very large hand-edited JSON (llm-gateway.json 1723 lines); panels repeat across files; single wiring point is good |
| modules/homelab/monitoring/loki-rules/ | 94 | LogQL rules for Loki's ruler | black-pi | n/a | 7 | Owned by loki.nix but lives under monitoring/; `fake` tenant name baked into the path |

### modules/workers, modules/rf-lab

| path | lines | responsibility | hosts | opts | grade | top deficiencies |
|---|---|---|---|---|---|---|
| modules/workers/core.nix | 1840 | nspawn dev environments: homes, reset, egress proxy, records, gcroots, firewall | all import; active acer, msi; asus retired only; lenovo jump client (inferred) | 54 | 5 | CAREFUL firewall: `blockedNetworks` is raw iptables (1694-1733) and an assertion pins the iptables backend; claims fleet-agnostic but hard-codes work-locks.nix, platform-record, scripts/guest-records.py; 1840 lines in one file |
| modules/workers/default.nix | 1159 | fleet adapter: aliases, GitHub/monitoring/codex egress, Herdr hook | all (unconditional config); effective acer, msi | 17 | 4 | CAREFUL tokens. `config` at 669-987 applies on every host with no enable; reads `hosts/${h}/exec-pool.nix` and flake-modules/hosts.nix; GraphQL route block three times, two different `@odd` regexes |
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
| modules/programs/cli/herdr/ | 335 | herdr server, launcher | lenovo, acer, msi, asus | 0 | 7 | Deprecated `$DRY_RUN_CMD` (:137-140); fish `pi` wrapper where `profile.pi` is false |
| modules/programs/cli/claude-code/ | 554 | Claude Code settings, hooks, skills links | lenovo, acer, msi, asus, guests | 0 | 6 | Whole-unit review at main 226f4a93 (#295 comment 7273679238): correctness 7, readability 5, simplicity 6, reusability 5, maintainability 6; not done. (1) mcp.nix:194, 209, 214, 256, 261: five base hooks registered with no pathExists assertion or PATH prefix, though a missing one blocks every Bash call (:64-71 asserts only check-heavy-build.py); (2) skills.nix:27-43: hand-built `home.file` for CLAUDE.md, skills and agents where upstream `programs.claude-code.context/skills/agents` exist; (3) mcp.nix:5, skills.nix:3: curried `skillsSrc` instead of an option read through `osConfig` or `_module.args`; (4) mcp.nix:359 vs :367: comment says four .githooks repos, the loop names three, and the block belongs with git or repo-sweep; (5) mcp.nix:380-382: literal `/run/secrets/claude_oauth_token` where `osConfig.sops.secrets` is in scope, and ~/.env is a fallback, not the override the comment says; (6) mcp.nix:285-337: prunePluginState data-dir match unanchored (:304), `@` split twice (:288, :325), names unquoted in regex and shell, `rm -rf` in activation, upstream `plugins`/`marketplaces` unweighed; (7) mcp.nix:106-276: settings a long `//` chain instead of `mkMerge`/`mkIf`; `permissions` set in default.nix:26 and again in mcp.nix:119 (`{}` when hostOtel is off); (8) mcp.nix:44-46: resource-attribute join copied from native-otel.nix:20; (9) mcp.nix:75 restates upstream's default package and modules/core/packages.nix:41 installs claude-code again; (10) mcp.nix:415 (`2.1.300`) and comments at :118, :123, :140 pinned to a version with no check against the package; (11) mcp.nix:192-196, 207-216, 229-233, 254-263: raw hook records six times, no plain `hook name timeout` helper (`pathHook name t [ ]` would put the current directory on PATH); (12) mcp.nix:427-429 banner and restatement, :330 em dash in output, :436 bare `find`, `head`, `grep` from the activation PATH; (13) mcp.nix:342-357: notifyHookGeneration writes its state before the curl, so a failed ping is never retried, and the comment does not say so. Plan rows D11 to D20 |
| modules/programs/cli/codex/ | 522 | Codex config, hooks, skill sync | lenovo, acer, msi, asus | 0 | 5 | Hand-written `config.toml` and `AGENTS.md` where HM `programs.codex` exists; dead `openai_api_key` code no module declares; validate-bash.sh comment wrong |
| modules/programs/cli/coordinator-wakeup.nix (+ .sh) | 454 | coordinator timer, report units | imported 4 devTools hosts; active lenovo | 0 | 6 | Daily report runs twice (:36, :405); 2000-char prompt line; Environment block three times |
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
| modules/desktop/common/scripts/ | 198 | screenshot, record, clipboard, wallpaper | lenovo, acer | 0 | 4 | screen-record reports a stop-time name, not the file's; dependencies live in core/packages.nix; raw xdg.configFile, no writeShellApplication |
| modules/desktop/niri/ | 182 | niri, xwayland-satellite, config.kdl | lenovo, acer | 0 | 6 | Duplicate binds; hard-coded colours ignore Stylix; polkit agent started twice |
| modules/desktop/sddm/ | 31 | SDDM theme | lenovo, acer | 0 | 7 | Dependencies installed twice; cursor hard-coded beside Stylix |

### hosts/

| path | lines | responsibility | opts | grade | top deficiencies |
|---|---|---|---|---|---|
| hosts/lenovo-21CB001PMX/ | 260 | control plane: desktop, deployer, DNS, ntfy, coordinator | 0 | 5 | Comment "Wake msi" above the authentik-offhost import (:17); herdr.machines and jumpHosts restate the runtime-host table (:61-80); alloy swap cap and its assertion belong in journal-collector.nix |
| hosts/acer-swift/ | 214 | edge, queue, runner, CPU Ollama, Authentik, gateway, gate | 0 | 5 | wifi-selfheal unit hard-codes `wlp0s20f3` (:116-141); `lib.optional (codexAuthFile != null)` always true (:80); RAM assertion with magic numbers instead of sam.memory (:156-161) |
| hosts/msi-ms7758/ | 140 | work-hours runner, Ollama tier, gaming | 0 | 7 | Inline factum Modelfile via `ollama-model-loader` mkAfter (:74-79); gc/optimise mkForce re-encodes the fleet power window; imports shunt-metrics, never enables it |
| hosts/asus-b460m/ | 289 | NVIDIA inference, Paddock, gaming, power quirks | 1 | 4 | Five assertions and a `system.checks` derivation (:174-240) are module material; inline option `homelab.ollama.toolModel` set nowhere; MemoryMax parsed with `removeSuffix "G"` |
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
| flake-modules/nixos-textfile-check.nix | 17 | textfile writer parity | checks | 0 | 8 | Shared x86 scaffold |
| flake-modules/alert-investigations-check.nix | 18 | alert trigger test | checks | 0 | 8 | Shared x86 scaffold |
| flake-modules/monitoring-baseline-check.nix | 22 | baseline script lint and test | checks | 0 | 7 | Repeats the ruff/mypy/python scaffold |
| flake-modules/exec-pool-push-filter-check.nix | 28 | push filter through Caddy | checks | 0 | 7 | Runs Python without `-I` unlike siblings |
| flake-modules/authentik-backup-check.nix | 33 | cross-host backup wiring | checks | 0 | 7 | `hasInfix` on script text |
| flake-modules/journal-metrics-check.nix | 42 | journal-metrics units, script | checks | 0 | 7 | Python scaffold duplicated |
| flake-modules/backup-metrics-check.nix | 43 | backup-metrics units, script | checks | 0 | 7 | Unit list hand-kept against modules |
| flake-modules/backup-metrics-vm-check.nix | 77 | backup-metrics VM | checks | 0 | 7 | 37-line Python test in Nix |
| flake-modules/runtime-host-vm-test.nix | 44 | six VM tests | checks | 0 | 6 | Same roleModules block three times; takes msi's roles but imports only two |
| flake-modules/authentik-task-history-check.nix | 49 | Authentik broker regression | checks | 0 | 6 | `builtins.head ...buildInputs` assumes order; python found by splitting ExecStart |
| flake-modules/journal-collector-check.nix | 67 | Alloy validate, ntfy receipts | checks | 0 | 6 | Same writeText built three times; two owners in one file |
| flake-modules/role-adapters-check.nix | 78 | adapters reference only their closure | checks | 0 | 6 | Re-calls skills.nix outside HM, "keep in step"; grep over markdown |
| flake-modules/asus-capacity-check.nix | 81 | slot trial policy and preflight | checks | 0 | 6 | Hard-codes 130 and 32768 against host values; two unrelated checks |
| flake-modules/app-manifest-check.nix | 83 | manifest admission and render | checks | 0 | 7 | Regex scrape of Caddy extraConfig; tests an empty registry |
| flake-modules/loki-check.nix | 84 | loki module seeded on msi, ruler | checks | 0 | 7 | Assertions matched by message prefix |
| flake-modules/llm-gateway-asus-check.nix | 132 | gateway asus fragment seeds | checks | 0 | 6 | Expectations are message substrings; 11 seeds on one assert chain |
| flake-modules/exec-pool-db-check.nix | 155 | queue Postgres remote access | checks | 0 | 5 | One 100-line assert chain hides later failures; hard-coded "Mon-Fri 21:00" |
| flake-modules/alert-fire-resolve-vm-check.nix | 209 | Prometheus to ntfy VM | checks | 0 | 7 | 66-line Python test in Nix; waits up to 420 s |
| flake-modules/monitoring-check.nix | 391 | five monitoring checks | checks | 0 | 6 | Magic `substring 33`; hard-coded upstream rule file names |
| flake-modules/grafana-dashboards-check.nix | 664 | dashboard and rule metrics traced to sources | checks | 0 | 5 | About 15 regex extractors over module sources: touching nearly any module can break it |
| flake-modules/shipping-check.nix | 1091 | shipping rules, promtool cases | checks | 0 | 4 | About 1000 lines of promtool cases as Nix data where the rules/tests YAML loop already exists |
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
  modules/homelab/loki.nix), active on import (modules/homelab/edge.nix, modules/homelab/postgresql.nix,
  modules/homelab/nav-metrics.nix, modules/core/wifi.nix), or derived from other config (modules/core/store-upload.nix,
  modules/homelab/native-otel-relay.nix on `sam.profile.nativeOtel`, modules/homelab/ollama-host.nix on
  `services.ollama.enable`). nav-metrics and its twin shunt-metrics differ; journal-collector is imported and enabled.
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

1. modules/core/laptop.nix into modules/roles/laptop.nix (the role stops being a shim).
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
- A slot with no #295 PR to take runs a read-only whole-unit deficiency review of the lowest-graded unit not yet touched:
  the four at grade 4 first (modules/workers/default.nix, hosts/asus-b460m/, modules/desktop/common/scripts/,
  flake-modules/shipping-check.nix unless C3 is on it).
- Every PR leaves each touched file with fewer or equal comment lines, adds only comments of the five allowed kinds
  (CLAUDE.md, Comment Policy), and leaves zero statix and deadnix findings in the .nix files it touches. Its reviewer
  lists every added comment line with its kind. In detail: an existing file gains no comment line, a new file holds at
  most the new-file cap the enforcement PR sets (3 comment lines and zero rule, statix or deadnix findings at its
  current head; more only for comment lines moved in from a touched file, while the PR total holds), the total over
  all touched files does not go up (moved content counts), every comment added or kept in a changed hunk is one of the
  five kinds, and the body reports each touched file's comment lines before and after. The count covers .nix, .py and
  YAML/TOML data files that carry comments; statix and deadnix are checked by hand until the enforcement PR's hooks
  land.

CAREFUL PRs name their extra check; that check runs on the deployed host, not only in evaluation.

### Lane A: modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| A1 | mkDefault the defaults others force (systemd-boot, journald `SystemMaxUse`, `nix.gc`), drop the matching mkForce | modules/core/boot.nix, modules/core/resource-hygiene.nix, modules/core/automation.nix, modules/hardware/pi-sd-image.nix, modules/hardware/windows-dual-boot.nix, modules/roles/rf-lab.nix | none | |
| A2 | `trusted-users` and ModemManager: one mkDefault in modules/core/users.nix, roles set plain values; drop the duplicated pair | modules/core/users.nix, modules/roles/homelab-agent.nix, modules/roles/rf-lab.nix | none | A1, B11 |
| A3 | delete the lid settings always-on overrides; drop always-on's mkForce | modules/core/laptop.nix, modules/core/always-on.nix | none | |
| A4 | fold modules/core/laptop.nix into modules/roles/laptop.nix | both | none expected; import depth can reorder, parity decides | A3, A10, any lenovo or acer mover |
| A5 | store-cache keys and port from modules/core/fleet.nix only | modules/core/store-cache.nix, modules/core/fleet.nix | none | B2, C1 |
| A6 | store-upload: enable option, receiver from sam.fleet | modules/core/store-upload.nix | none | |
| A7 | real duplicates: drop scheduled `nix.optimise` (auto-optimise-store stays), appimage via `programs.appimage`, drop `pkgs.git` beside `programs.git` | modules/core/automation.nix, modules/core/boot.nix, modules/core/packages.nix | all six move (one timer and binfmt fewer) | A1, A9, D8, every other mover |
| A8 | Stylix gated on `sam.desktop.enable` (moved to a `stylix` file in modules/desktop), one font set; drop the mkForce in runtime-host and rf-lab | modules/themes/Catppuccin, modules/desktop, modules/core/fonts.nix, modules/roles/runtime-host.nix, modules/roles/rf-lab.nix | black-pi (headless Stylix off), lenovo and acer if fonts merge | D2, D7, D8 |
| A9 | desktop halves of core services and packages into modules/desktop/common | modules/core/services.nix, modules/core/packages.nix, modules/desktop/common | lenovo, acer, msi, asus (list order) | A7, D2, D7, D8 |
| A10 | Wi-Fi self-heal module from acer's host file | a new `wifi-selfheal` file in modules/core, modules/roles/laptop.nix, hosts/acer-swift/configuration.nix | none expected (lenovo gains nothing while the interface option is unset) | A4, any other acer host-file PR |
| A11 | esp32 udev to an `esp32-probes` file in modules/hardware, delete modules/embedded | modules/embedded, modules/roles/embedded.nix, modules/hardware | none | B13 |
| A12 | rf-capture filter passed as one quoted argument; one sudo-wrapper helper for the four rule blocks | modules/rf-lab | naked-pi. CAREFUL privilege: a filter starting with `-` or holding `-w` is refused on the board | other naked-pi movers |
| A13 | rf-lab fixtures to tests/fixtures/rf-lab | modules/rf-lab/fixtures, devenv.nix, flake-modules/rf-beacons-rs.nix | none (checks only); rf-beacons-parity | A12 |
| A14 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/core, modules/roles, modules/hardware, modules/themes, modules/specialisations, modules/embedded, modules/rf-lab | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane B: modules/homelab (outside monitoring/), modules/workers

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| B1 | readers of `homelab.ntfy.port` take `sam.fleet.ntfy.port`; drop the redundant option | modules/homelab/ntfy.nix, modules/homelab/cluster-watchdog.nix, modules/homelab/journal-collector.nix, modules/homelab/tailscale.nix | none. CAREFUL firewall (ntfy.nix opens the port): parity same | B3, B11 |
| B2 | ports from their owner, not literals. 8081 is the `gateway-api` listener already: edge.nix and open-webui.nix read `sam.fleet.listeners.gateway-api.port`, and cluster-watchdog reads 9090 and 9093 from the Prometheus and Alertmanager listeners. The loopback-only ports (9000, 4318, 12345) become read-only port options of their serving module, not `sam.fleet.listeners` entries, since every listener renders a firewall rule (modules/core/network.nix). The 9090 literal in alloy-otlp.nix stays for C7 | modules/homelab/edge.nix, modules/homelab/open-webui.nix, modules/homelab/authentik.nix, modules/homelab/journal-metrics.nix, modules/homelab/cluster-watchdog.nix | none. CAREFUL firewall: parity same; if anything moves, stop, or compare `iptables-save` on acer and lenovo before and after deploy | B1, B3 |
| B3 | one OnFailure pager for caddy, journal-collector and loki; tailscale and cluster-watchdog page via `sam.fleet.pageUrl`, and tailscale stops importing ntfy.nix | modules/homelab/edge.nix, modules/homelab/journal-collector.nix, modules/homelab/loki.nix, modules/homelab/tailscale.nix, modules/homelab/cluster-watchdog.nix | none if unit text is kept; else acer, black-pi, lenovo. CAREFUL tailscale on lenovo: `just dry-activate lenovo` shows no tailscaled restart, then one test page. journal-collector's watchdog-topic regex (modules/homelab/journal-collector.nix:58-66) reads `localhost:<port>/` in cluster-watchdog's script: update it in the same PR and expect lenovo to move | B1, B2, C5, C11 |
| B4 | one Postgres dump helper for authentik, exec-pool and the off-host pull | modules/homelab/authentik.nix, modules/homelab/exec-pool.nix, modules/homelab/authentik-offhost.nix | none if script text is kept; else acer, lenovo. CAREFUL state: authentik-backup-check, exec-pool-db-check, then `pg_restore --list` of the next dump | B7 |
| B5 | one SQLite backup script for open-webui and llm-gateway | modules/homelab/open-webui.nix, modules/homelab/open-webui-backup.py, modules/homelab/llm-gateway.nix, modules/homelab/llm-gateway-backup.py | acer. CAREFUL state: run both backups once and restore-compare | B9, other acer movers |
| B6 | nav-metrics gets an enable like shunt-metrics, defaulting to true so no host file changes; nav-metrics and shunt-metrics each build their units from one local collector command and one sandboxed serviceConfig base | modules/homelab/nav-metrics.nix, modules/homelab/shunt-metrics.nix | none; nixos-textfile-check, grafana-dashboards-check | C2 |
| B7 | exec-pool into modules/homelab/exec-pool/, one conninfo, one runner secret declaration | modules/homelab/exec-pool*.nix, modules/workers/execution-pool.nix, hosts/msi-ms7758/exec-pool.nix, hosts/acer-swift/configuration.nix | none. CAREFUL DB, secrets: exec-pool-db-check, the same `sops.secrets` set (parity same) | B4, B15, B16, any acer or msi host-file PR |
| B8 | delete exec-pool-legacy-sessions once its counters read zero on acer and msi | modules/homelab/exec-pool/ | acer, msi. CAREFUL state: the counter at zero is the precondition | B7 |
| B9 | llm-gateway.toml rendered with `pkgs.formats.toml`; no regex secret extraction, no hand schema | modules/homelab/llm-gateway.nix, modules/homelab/llm-gateway.toml, modules/homelab/llm-gateway-asus.nix, modules/homelab/llm-gateway-asus.toml | acer. CAREFUL secrets: llm-gateway-asus-check, the same `sops.secrets` names, then a gateway request through the edge (verify-service) | B5, other acer movers |
| B10 | adguardhome's sandbox test to a flake check | modules/homelab/adguardhome.nix, a new flake-modules check file | lenovo (system.checks leaves the toplevel). CAREFUL DNS: `just dry-activate lenovo` shows no adguardhome restart; `dig` through AdGuard after deploy | B14, C8, other lenovo movers |
| B11 | journal-collector folded with journal-metrics, imported and enabled by the homelab-agent and homelab-server roles; node-exporter, nav and shunt imports likewise | modules/homelab/journal-collector.nix, modules/homelab/journal-metrics.nix, modules/roles/homelab-agent.nix, modules/roles/homelab-server.nix, the host files of every host but naked-pi | none expected; import depth can reorder, parity decides. Runs alone (those host files) | everything |
| B12 | native-otel-relay enable option (default from `sam.profile.nativeOtel`), credential path from `sops.secrets` | modules/homelab/native-otel-relay.nix | none. CAREFUL secrets | |
| B13 | asus host detail into modules: NVIDIA module, Ollama assertions and GPU check into ollama-host.nix, quirks module, delete `toolModel` | hosts/asus-b460m/configuration.nix, modules/homelab/ollama-host.nix, modules/hardware | none expected | A1, A11, any other asus or ollama-host.nix PR |
| B14 | lenovo DNS rewrites derived from `sam.fleet.edge` | modules/homelab/adguardhome.nix, hosts/lenovo-21CB001PMX/configuration.nix | none required. CAREFUL DNS: parity same, else stop | B10 |
| B15 | execution-pool lane wrappers to a pkgs/ package with tests | modules/workers/execution-pool.nix, pkgs | acer, msi (guests); execution-pool-vm owed to an admitted builder | B7, B16 |
| B16 | workers/default.nix: adapter config behind an enable; stop reading hosts/msi-ms7758/exec-pool.nix | modules/workers/default.nix, hosts/msi-ms7758 | none. CAREFUL tokens, firewall | B7, B15, B17 |
| B17 | workers/core.nix split into five or six files by concern, no content change | modules/workers | none expected; import depth can reorder, parity decides | B15, B16, B18 |
| B18 | codex-auth refresh program to its own Python file under ruff | modules/workers/codex-auth.nix | acer. CAREFUL secrets: one refresh run after deploy | B16, other acer movers |
| B19 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab (outside monitoring/), modules/workers | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane C: modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| C1 | prometheus.nix: ports from listeners, one static_configs builder for node and GPU jobs, shared readDir helper | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/dashboards.nix | none | A5 |
| C2 | node-exporter: gpu-exporter imported explicitly; textfile writer as a oneshot unit | modules/homelab/monitoring/node-exporter.nix, modules/homelab/monitoring/gpu-exporter.nix | lenovo, acer, msi, asus, black-pi; nixos-textfile-check | B6, every other mover |
| C3 | shipping-check cases from Nix data to rules/tests YAML | flake-modules/shipping-check.nix, modules/homelab/monitoring/rules/tests | none (checks only) | C4, C8 |
| C4 | homelab.nix placeholder rendering replaced by generated rules as in shipping.nix | modules/homelab/monitoring/rules | black-pi; promtool tests in monitoring-check | C3 |
| C5 | loki-rules beside modules/homelab/loki.nix | modules/homelab/monitoring/loki-rules, modules/homelab/loki.nix | none if the store directory name is kept | B3, C11 |
| C6 | one `homelab.monitoring.server.enable` over prometheus, alertmanager, grafana | modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/alertmanager.nix, modules/homelab/monitoring/grafana.nix, hosts/black-pi/configuration.nix | none. CAREFUL state (TSDB, Grafana): parity same is required | C1, C11 |
| C7 | alloy-otlp on upstream `services.alloy` | modules/homelab/monitoring/alloy-otlp.nix | acer. CAREFUL secrets, firewall: one OTLP span accepted end to end, rejected without the token | other acer movers |
| C8 | flake-modules check scaffold: one x86 checks option, one Python script check helper | flake-modules/*-check.nix | none (checks only); about 150 lines fewer | C3, B10 |
| C9 | lib/firewall.nix: delete the uncalled `admitsPort` | lib/firewall.nix | none. CAREFUL firewall: parity same | |
| C10 | stylix follows root nur and flake-parts | flake.nix, flake.lock | runs alone; any host may move with the lock | everything |
| C11 | readers of `homelab.loki.port` take `sam.fleet.loki.port`; drop the redundant option | modules/homelab/loki.nix, modules/homelab/monitoring/prometheus.nix, modules/homelab/monitoring/grafana.nix, flake-modules/monitoring-check.nix | none | B3, C1, C5, C6 |
| C12 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/homelab/monitoring, flake-modules (except nixos-configurations.nix and module-registry.nix), lib, flake.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Lane D: modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| D1 | done (PR 995): one PATH-prefixed hook helper inside modules/programs/cli/claude-code (no rename) | modules/programs/cli/claude-code | none | D3, D10 |
| D2 | small duplicates: pi-coding-agent, `programs.fish.enable`, statix, sddm dependencies, blueman; herdr `$DRY_RUN_CMD` to `run` | modules/programs/cli/pi, modules/home/pi-harness, modules/programs/cli/claude-code/default.nix, modules/programs/cli/dev-tools, modules/programs/cli/herdr, modules/desktop/sddm, modules/desktop/common/programs/waybar | lenovo, acer, msi, asus (home-manager-path) | D1 (done), A8, A9, every other mover |
| D3 | one HM wiring point: the sharedModules selection moves into modules/home/default.nix; factum, nix-audit and cli-tools fold into one module | flake-modules/nixos-configurations.nix, modules/home/default.nix, modules/programs/cli/factum.nix, modules/programs/cli/nix-audit.nix, modules/programs/cli/cli-tools | lenovo, acer, msi, asus likely (merge order, docs/flake-wiring.md); `just diff` must show order only. Runs alone | everything |
| D4 | codex: delete the undeclared `openai_api_key` code; native-otel.nix into codex/; one gate condition | modules/programs/cli/codex, modules/programs/cli/native-otel.nix | lenovo, acer, msi, asus | D3, every other mover |
| D5 | pi-harness into modules/programs/cli/pi, gated on `sam.profile.pi` | modules/home/pi-harness, modules/programs/cli/pi, modules/home/default.nix | msi, asus (lose pi; confirm unused there) | D2, D3 |
| D6 | flake-update and repo-sweep only on the coordinator host | modules/programs/cli/flake-update, modules/programs/cli/repo-sweep | acer, msi, asus. CAREFUL state: repo-sweep deletes checkouts | other acer, msi, asus movers |
| D7 | hyprlock target off instead of three mkForce; gtk blocks deduplicated; waybar and niri colours from Stylix | modules/desktop | lenovo, acer; owner looks at the desktop | A8, A9, D2 |
| D8 | desktop scripts as writeShellApplication with their runtime inputs, out of core packages | modules/desktop/common/scripts, modules/core/packages.nix | lenovo, acer | A7, A9 |
| D9 | agent-options.nix options into the modules that implement them | modules/core/agent-options.nix, modules/core/agent-assertions.nix, modules/programs/cli/coordinator-wakeup.nix, modules/programs/cli/claude-code, modules/programs/cli/herdr | none | D1 (done), D3, D4, any lane A PR on modules/core/agent-*.nix |
| D10 | rename modules/programs/cli/claude-code/mcp.nix to `settings.nix` | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, modules/core/packages.nix, CLAUDE.md, docs/herdr.md, docs/modernization.md (its own mcp.nix pointers) | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D11 | read-only, no diff: confirm `programs.claude-code.context`, `skills`, `agents`, `plugins` and `marketplaces` in the home-manager revision pinned in flake.lock (read that locked source, not a store copy) and post the answer on #295 | none (reads flake.lock and the pinned home-manager source) | none | none |
| D12 | claude-code review (1): a `pathExists` assertion for each unconditional base hook (check-git-state.sh, validate-bash.sh, check-loop.sh, validate-manifest.sh, validate-nix.sh at mcp.nix:194, 209, 214, 256, 261) beside check-heavy-build.py's (:66-71), with an evaluation test that a skills pin lacking one fails; a PATH prefix only for a hook shown to need its tools | modules/programs/cli/claude-code/mcp.nix, the evaluation test in flake-modules | none for the assertions; lenovo, acer, msi, asus if a PATH prefix is added | C8, D10, D14, D15, D16, D17, D18, D19, D20 |
| D13 | claude-code review (2): skills.nix:27-43 onto upstream `programs.claude-code.context`, `skills` and `agents` (`pinAdapter` to `agents.<name>`); starts only after D11 confirms those options in the pinned revision | modules/programs/cli/claude-code/skills.nix, flake-modules/role-adapters-check.nix | lenovo, acer, msi, asus (home files; `just diff` must show the same link targets) | D11 first; C8, D3, D10, D18 |
| D14 | claude-code review (6): prunePluginState (mcp.nix:285-337): anchor the data-dir match (:304), compute the `@` split once (:288, :325), quote the declared names in regex and shell, and keep `rm -rf` to exact matches; weigh upstream `plugins`/`marketplaces` from D11's answer | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus. CAREFUL state: activation deletes plugin data; one host first, `~/.claude/plugins` listed before and after | D11 first; D10, D12, D15 to D20, every other mover |
| D15 | claude-code review (7): settings as `lib.mkMerge` with `mkIf` instead of the `//` chain (mcp.nix:106-276); `permissions` set once instead of default.nix:26 and mcp.nix:119 (no `{}` when hostOtel is off) | modules/programs/cli/claude-code/default.nix, modules/programs/cli/claude-code/mcp.nix | none expected when settings.json is unchanged; parity decides | D2, D10, D12, D14, D16 to D20 |
| D16 | claude-code review (9): one install: drop `package = pkgs.claude-code` (mcp.nix:75, upstream's default) and the second claude-code in modules/core/packages.nix:41 | modules/programs/cli/claude-code/mcp.nix, modules/core/packages.nix | lenovo, acer, msi, asus (system-path) | A7, A9, D8, D10, D12, D14, D15, D17 to D20, every other mover |
| D17 | claude-code review (10): the `2.1.300` onboarding version (mcp.nix:415) and the comments at :118, :123, :140 checked against the packaged claude-code version by an evaluation assertion or derived from it | modules/programs/cli/claude-code/mcp.nix | lenovo, acer, msi, asus if derived from the package; none for an assertion | D10, D12, D14, D15, D16, D18, D19, D20 |
| D18 | claude-code review (3, 8): curried `skillsSrc` (mcp.nix:5, skills.nix:3) to an option read through `osConfig` (for example `sam.claude.skillsSrc`) or `_module.args`; the resource-attribute join (mcp.nix:44-46, native-otel.nix:20) to one derived value | modules/programs/cli/claude-code, flake-modules/nixos-configurations.nix, flake-modules/role-adapters-check.nix, modules/core/agent-options.nix, modules/programs/cli/native-otel.nix | none expected (parity decides). Runs alone: it touches nixos-configurations.nix | everything |
| D19 | claude-code review (11): one plain `hook name timeout` helper for the six raw hook records (mcp.nix:192-196, 207-216, 229-233, 254-263); not `pathHook name t [ ]`, which puts the current directory on PATH | modules/programs/cli/claude-code/mcp.nix | none expected (settings.json unchanged) | D10, D12, D14 to D18, D20 |
| D20 | claude-code review (4, 5, 12, 13): wrong comments (mcp.nix:359 four repos for three; :380-382 `osConfig.sops.secrets` is in scope and ~/.env is a fallback), the banner and restatement at :427-429, the em dash printed at :330, `find`/`head`/`grep` from the activation PATH at :436, the unretried ping noted at :342-357; the githooks loop (:359-370) to modules/programs/cli/git or repo-sweep | modules/programs/cli/claude-code/mcp.nix, modules/programs/cli/git or modules/programs/cli/repo-sweep | lenovo, acer, msi, asus (the :330 and :436 script bodies); none for comments alone | D6, D10, D12, D14 to D19 |
| D21 | comment and dead-code sweep of the lane's folders: remove comments that restate code, history narration and commented-out code, keep only the five allowed kinds (CLAUDE.md, Comment Policy), fix the statix and deadnix findings of the lane's .nix files, and lower the ratchet baseline entries of the files it cleans. The lane's last row; its merge lets the lane's units be re-reviewed whole | modules/programs, modules/home, modules/desktop, flake-modules/nixos-configurations.nix | none (comments and dead code only: the parity command must list no differing host; a real dead-code removal that moves a host names it) | every other PR on the same files, any lane's; see Start order |

### Cross-lane: CLAUDE.md

| # | PR | paths | drvPath | not beside |
|---|---|---|---|---|
| E1 | the comment blocks of 300 characters or more in CLAUDE.md's own command list (the `bash` block under Build & Deploy Commands): each shortened, or moved to the doc it describes with one pointer line left | CLAUDE.md, the docs/ files a moved block lands in | none (markdown only) | D10 and any other PR on CLAUDE.md; see Start order |

### Start order

First PR 1, the parity command (brief 275). Then most duplication removed for least risk, one PR per lane at a time, all
expected drvPath none and none CAREFUL: A1, B6, C1, D1 (done, PR 995). Then A3, B1 (CAREFUL firewall, parity is its
check), C3, D9 (D1 is merged, so D9 may now run). Then A2, B12, C9; then A5; then A13; then C8 (after C3). The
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
