# 0101: Worker guests hold no credential; the host lends one per job and takes it back

## Status

Draft, accepted for slice 1 (2026-12-25), epic #2022; slices 2 to 8 open. Probe:
[the probe table](https://github.com/sammasak/nixos-config/issues/2022#issuecomment-8071033104), msi-ms7758, dev1
and dev2, head `d634c49c`. acer is not yet probed.

Enforced by: checks.x86_64-linux.guest-probe (flake-modules/guest-probe-check.nix), with today's failing items in scripts/guest-probe.allow, which may only shrink. The check measures the hermetic items in a fresh guest; the live items (C2 C3 C4 C6 I9 I14 I15) need the real network and token, so it only pins their lines until a host-side run measures them.

## Context

Threat model: an agent we do not trust, or the code it runs, as the guest user for one job. It wants a credential
that outlives the job, the owner's identity on GitHub, other repositories, the LAN, the host, the next job in the
slot, and free model time. We protect the owner's logins, the other repositories, the fleet, the next job, and the
rule that only the owner's or the picker's text decides. A kernel escape is out of scope and listed as residual.

The probe, per property (FAIL means the guest can; "read" means found in the module text and not exercised):

| Property | Holds today | Fails today |
|----------|-------------|-------------|
| 1 no secret at rest | env, home, `/run`, `/etc`, every process: placeholders only (S1 to S6) | none; the host store is unscanned (S7) |
| 2 per-job credentials | no token enters a guest (C1, C5) | the signer is the owner's own gh login: `repo` scope, admin, no expiry (C2); every job reads all ten repositories, three private (C3), and `secret-scanning/alerts` and `traffic` (C4); the model site signs with no job claimed (C6); nothing is revoked (C8, read) |
| 3 isolation | no host pids, sockets, LAN hosts, other guest (I1, I2, I4, I5, I10, I12, I13, I20) | passwordless sudo to guest root with `cap_sys_admin` (I17, I18), setuid wrappers, `NoNewPrivs 0` (I19), nested namespaces (I21), tun (I22), the whole internet and any port 53 (I9, I14, I15), the host's nix daemon (I3), no per-guest memory, task, CPU or disk limit (I6, I23), the shared lock (I8, read) |
| 4 nothing survives | the root and the home outside four paths (N1, N2) | nix fetcher and eval caches (N3, N4), 49 earlier transcripts (N5), hook state (N6), gcroots (N7), the store (N8, read) |
| 5 output is data | markers, labels, refs, merges refused (D2 to D4, read) | a guest writes as `sammasak` (D1), so an unsigned comment is the next job's task (D5) and a review job's grade is the merge evidence (D6); all read |

Counts: 20 probed FAIL, 6 read, 2 unknown.

## Decision

**Delivery.** A credential never enters a guest: the existing `dev-env-egress` proxy adds it host-side and the guest
holds a base URL and a placeholder, as today. `--load-credential` (the `credentials` option) carries only the job's
spec: repository, id, prompt. No tmpfs credential directory is needed, since the root is already rebuilt at free.

**GitHub.** Three candidates:

| | Per job | Lifetime | Identity | Cost |
|---|---|---|---|---|
| App installation token minted by the host | yes: `repositories: [one]`, chosen permissions | 1 hour, revocable | `<app>[bot]` | one App key in sops on the signer; a mint step |
| Today's proxy with the owner's token | no | none | the owner | none |
| Fine-grained PAT | no (web form only) | up to a year | its account | an owner step at each rotation |

Chosen: the first, kept behind the second's proxy. At the claim step the signer host starts
`dev-env-github-token-<slot>@<repo>.service` (a oneshot beside the proxy's `prepare` step, no daemon), which signs
the App JWT with the key from `LoadCredential`, requests a token for that one repository with contents, pull
requests and issues write and metadata read, and writes it to the proxy's private directory; Caddy's `{file.*}`
reads it on each request, so no restart. A timer renews it at 45 minutes. msi and asus keep forwarding to acer,
which alone holds the key; their site adds the slot name and acer's fleet site trusts that header from fleet
addresses only. Until the App exists, slice 6 signs with the machine user's token already in
`secrets/github/bot.yaml` (#1524): long-lived, but not the owner, and not an admin.

**Model providers.** None of the three logins can be made short-lived, so each stays in the proxy and is bounded.

- Claude: the `claude setup-token` login is account-wide and lasts about a year. The site answers only while the
  slot's job marker file exists (Caddy `file` matcher), passes `/v1/` only, caps the request body, and logs per
  slot; an alert reads the request count per job. Workers get their own token, so rotating it logs nobody out.
- Codex: no key on msi (4116 closed). When added, an OpenAI project key with a budget, behind the same gate; never
  a ChatGPT `auth.json` in a guest.
- llm-gateway: the proxy holds a project key; the gateway's own project budget is the bound, one project per slot.

**Nix.** A guest substitutes only from the daemon's substituters and builds as an untrusted client (`Trusted: 0`,
`sandbox = true`; the daemon ignores its `store` and substituter settings). No signing key is in a guest; the
store-cache key stays in `/var/lib/store-cache`. An untrusted client cannot register an output it did not build, so
the cache signs nothing a guest forged. Builders run on the host's network, so the `inet dev-environments` table
gains an output rule keeping `meta skgid nixbld` off the private ranges, cache ports excepted. A slot for code we
trust least loses the socket (`--inaccessible=/nix/var/nix/daemon-socket`) and the lock bind.

**Revocation.** The token unit is `PartOf=container@<slot>.service`, which the free step already restarts: its
`ExecStop` calls `DELETE /installation/token`, removes the file and the job marker. `RuntimeMaxSec=` on that unit
is the job's time limit: at timeout systemd stops it, the credentials go, and the guest is frozen, never killed
(rule 4). If the host dies, the hour runs out on its own.

**Hardening**, existing nspawn, systemd and nft options only:

| Change | Probe items turned to PASS |
|--------|----------------------------|
| guest user out of `wheel`, `security.sudo.enable = false`, `--no-new-privileges=yes` | I17, I19, I22, N7, the gcroots half of I6 |
| `--drop-capability=` for `CAP_NET_RAW`, `CAP_MKNOD`, `CAP_SYS_PTRACE`, `CAP_AUDIT_CONTROL`, `CAP_LINUX_IMMUTABLE`, `CAP_SYS_RESOURCE` (init keeps `CAP_SYS_ADMIN`, `CAP_NET_ADMIN`) | I18, held to an allow-list |
| `--system-call-filter=` refusing `unshare`, `setns`, `@keyring`, kept only if the guest still boots | I21 |
| forward chain: drop everything from `ve-*`; the guest needs only its own listeners, the daemon substitutes host-side | I9, I14, I15 |
| per `container@`: `MemoryMax`, `TasksMax`, `CPUQuota`; the home on a size-capped filesystem | I23, the disk half of I6 |
| GET allow-list on the github site; the App has no admin permission | C4 |
| at free, after the snapshot: empty `~/.cache/nix`, the eval cache, `~/.claude/projects`, the hook state | N3 to N6 |
| guest writes come from the bot login; the picker and the prompts read `sammasak` for tasks and markers only | D1, D5 |

`PrivateUsers`, `--private-network`, a veth per guest, read-only idmapped binds and no host `/proc` are already in
place and already pass (I1, I5, I13, I20).

## Consequence

Residual, accepted and stated: the kernel is shared with the host, and nested namespaces may have to stay; the
model provider sees the code; a job can burn model quota and an hour of CPU until its limit; a job can still send
data out through its pool branch, its prompts and a fixed-output build's public fetch; the host store is readable
and must hold no secret (S7 is owed a scan); a reviewer job's grade stays evidence, and the coordinator re-runs it
(rule 2). Costs: a cold nix cache per job (rule 8: eval time before and after), no `sudo` and no general internet in
a guest, and flake inputs outside GitHub need a named proxy site.

Slices, smallest first; each one's check is its probe ids going green in the suite
([the suite design](https://github.com/sammasak/nixos-config/issues/2022#issuecomment-8071033811)):

| # | Slice | Check | Owner step |
|---|-------|-------|------------|
| 1 | The probe suite as a check, today's FAILs in its allow file | the suite itself | none |
| 2 | GET allow-list on the github site | C4 | none |
| 3 | No root: wheel, sudo, no-new-privileges, capability drop, per-guest limits | I17 I18 I19 I22 I23 N7 | none |
| 4 | Empty the caches, transcripts and hook state at free | N3 N4 N5 N6 | none |
| 5 | Forward drop, nixbld output rule, no lock bind for untrusted slots | I9 I14 I15 I8 I3 | none |
| 6 | Sign guest writes with the bot token; picker reads worker lines from the bot login | D1 D5 C2 | O1 |
| 7 | App token per job, renewed, revoked at free and timeout | C2 C3 C8 | O2 |
| 8 | Model sites gated on the job marker; workers' own Claude token | C6 C8 | O3 |

Owner-only steps. The coordinator prepares each; none prints a secret:

- **O1** (permission): give the bot account push on the ten repositories:
  `for r in $(nix eval --raw .#nixosConfigurations.acer-swift.config.sam.workers.repos --apply 'builtins.concatStringsSep " "'); do gh api --silent -X PUT repos/$r/collaborators/<bot> -f permission=push; done`
- **O2** (new identity and credential): create the App at github.com/settings/apps/new (contents, pull requests,
  issues: write; no webhook; installed on the ten repositories), download its key, then
  `ssh -t lenovo 'cd ~/nixos-config && just rotate-secret github_app_key'`. Slice 7 adds that name to
  `scripts/rotate-secret.py`; the key goes into `secrets/github/bot.yaml`, so no sops recipient changes.
- **O3** (new token): `ssh -t lenovo 'cd ~/nixos-config && just rotate-secret claude_worker_oauth_token'`, which
  shows the `claude setup-token` link and reads the value hidden. Slice 8 adds the name, in
  `secrets/claude/oauth.yaml`, whose recipients stay as they are.
- After slice 7 is live the owner's gh login leaves the signing path (`sam.workers.ghHostsFile` is deleted, #2090): no step,
  but the owner may then revoke and renew that login with `gh auth refresh`.

