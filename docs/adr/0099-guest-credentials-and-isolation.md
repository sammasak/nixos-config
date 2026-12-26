# 0099: Guest credentials and isolation: sops at rest, one signer per token, a claim gate per slot

## Status

Proposed (2026-12-25), epic #2022. Three Fable workflows (a map, a three-design judge panel, five attackers), then a
Codex review (gpt-6.3-astra, highest effort) of the draft, whose findings are repaired below. Built so far (#2090):
slice 8's token in sops on every slot host, with the home read, the hop and its header deleted, ahead of the split of
slices 5 and 6; `secrets/github/bot.yaml` is still in the tree, its deletion the owner's. Of slice 8's listener row
the assertion is built, by name and by port; `IPAddressDeny` waits for slice 5's front, since today's one proxy unit
also calls GitHub. The credential-source assertion allows `/run/secrets/` and `/run/agents-lane/` alone.

## Context

The probe on msi (#2022, head `d634c49c`) found 20 probed and 6 read failures. The worst:

- Every job's GitHub call is signed with the owner's interactive `gh` login on acer, read from
  `~/.config/gh/hosts.yml`: `repo` scope, admin, no expiry (C2). Any job reads all ten repositories (C3, C4).
- One Caddy process holds every token, and the push filter shares its uid. It knows the slot, never the job, so a
  slot can move any `pool/*` branch and comment anywhere. Model sites sign with no job claimed (C6, C8).
- msi and asus reach the token through acer:4190, admitted by source address and a self-asserted header.
- The guest user has passwordless sudo and `cap_sys_admin` (I17, I18), the public internet on any port (I14), and
  caches and transcripts that survive the job (N3 to N6).

The owner, 25 Dec 2026: "i dont want us to run totally different setup. maybe we could use sops? such that all hosts
use sops to encrypt keys into nspawn isolation or something or user permissions iterate and improve. we will still
use my credentials and long lived tokens its just how we split and architect such that its declarative and safe!!"
and "how can we manage this in linux way". So: no GitHub App, no bot identity, no new token as a precondition.

Facts that shape the design (systemd 262.2, Caddy 2.11.9, read or tested on acer): anything passed by
`--load-credential` is readable by guest root; a `DynamicUser` cannot own a sops secret, so `LoadCredential` is the
bridge; a `.nspawn` file has no credential setting; Caddy's `file` matcher sees a regular file, not a socket.

## Decision

A token never enters a guest. The same module on every host with slots renders four kinds of unit:

```
guest --veth--> front (no token) --unix--> gate, one per slot (no token) --unix--> signer github
                       `--unix--> signers anthropic, gateway, ntfy     (guest sites only while <slot>/open exists)
```

- **Store.** Every long-lived token is a sops-nix secret, root:root 0400, default path. No unit reads a home. The
  owner's interactive `gh` login stays in the owner's home for the owner's own use, off every service path.
- **Signer**, `dev-env-sign-<purpose>.service`: Caddy with one site, `DynamicUser`, static socket group
  `sign-<purpose>`, `LoadCredential` of that purpose's sops paths only, no TCP listener (`SocketBindDeny=any`), a
  0660 unix socket in a 0750 `RuntimeDirectory`, `MemoryMax`. A missing credential stops the unit from starting. It
  keeps a static floor: listed repositories only, no admin path, no `/graphql`, no archive route; the anthropic
  signer passes `POST /v1/messages`, `count_tokens` and `GET /v1/models` to guests.
- **Front**, `dev-env-egress.service`: the one guest-facing Caddy, with no credential directive at all. It is in the
  model signers' groups and each `pool-gate-<slot>` group, never in `sign-github`. The veth listener names the slot.
  Host sites on 127.0.0.1 keep their own routes (usage, `livez`, ticket prepare) and their uid firewall rule.
- **Gate**, `pool-gate-<slot>@<claim>.service`: the existing push filter, one per slot, static user
  `pool-gate-<slot>`, `SupplementaryGroups=sign-github`, no credential, `PrivateNetwork`, `Type=notify` once its
  socket and the `open` marker exist, `RuntimeMaxSec`, `Restart=no`, `restartIfChanged=false`. It holds an exclusive
  lock on a host-owned per-slot file for its whole life, so a second claim exits before it touches anything.
- **Every slot host signs locally.** msi and asus become recipients of the GitHub secret; then the acer:4190 hop,
  `X-Pool-Slot`, the home gh login option, the awk extraction and its path unit are deleted. `secrets/github/bot.yaml` goes too.

| Credential | At rest (sops file) | Readers, all named | Delivery | What a job can make it do | Rotation |
|---|---|---|---|---|---|
| GitHub token, the owner's, `repo` scope | a new `egress` file under `secrets/github/`, keys `token`, `basic` | `dev-env-sign-github` | `LoadCredential`, `{file.}` | while its gate runs: the claim's repository, branch and numbers | `just rotate-secret github_egress` (new entry, both keys in one write) |
| `nix_access_token`, read-only | `homelab/github-access-token.yaml` | root: `nix-daemon` and root's nix clients | `!include` (named exception) | nothing; fetchers run in the client (probe row S8) | `just rotate-secret github` |
| `claude_oauth_token` | `claude/oauth.yaml` | `dev-env-sign-anthropic` | `LoadCredential` | the three paths while claimed; no spend cap exists | `just rotate-secret claude` |
| `llm_gateway_pi_key` | `claude/llm-gateway.yaml` | `dev-env-sign-gateway`; `alert-finding` on lenovo | `LoadCredential` | `/v1/` while claimed, inside the gateway's project budget | new entry |
| lane keys | project keys in `homelab/llm-gateway.yaml`, cut out by the existing root unit | `llm-gateway`; `dev-env-sign-gateway` | `LoadCredential` | each guest route pinned to its own key | with the project keys |
| ntfy publish token | `homelab/ntfy.yaml` | `dev-env-sign-ntfy`; the listed host publishers | `LoadCredential` | nothing: no guest listener | new entry |
| OTLP token | `claude/native-otlp-auth.yaml` | `native-otel-relay`; alloy on acer | template, `LoadCredential` | metrics and logs under its own label while claimed | new entry |
| store-cache key | `/var/lib/store-cache`, per host | `harmonia` | `signKeyPaths` | its own build outputs are signed and served | regenerate |
| sops age identity | host ssh key, root 0600 | sops-nix activation | file | nothing (S3) | new host key, `sops updatekeys`, then rotate each value |

**Per-job scope.** The picker, never the guest, states the claim, as the gate's instance name: kind, repository,
issue, PR, its own claim comment id and, for a review, the full head sha. It opens a claim only after the slot's
cleanup and a fresh guest start have completed, checks the gate is active, and stops it again if the launch fails.

| Kind | GitHub reads | Git | Writes |
|---|---|---|---|
| all | GET allow-list on the claimed repository only | fetch it and its `sam.workers.reads.<repo>` (an enum list) | none |
| triage | same | fetch | comment on the issue |
| implement, fix, manual | same | push only `refs/heads/pool/<repo>-<issue>`, refused after its own `Done:` | open or edit the PR with that head, base the default branch, same repository; comment on the issue and that PR |
| review | same | fetch of the claimed sha | comment on the PR; a `Grade:` line only here, naming the claimed 40-character head, refused if the head moved |
| agent | none | fetch; push the one `pool/<id>` ref the dispatcher assigned | none |
| run | none | fetch | none |

- Triage, implement and fix may open three issues per claim. The host rebuilds each from title and body alone, sets
  `needs-owner` itself, and refuses assignees. It signs every body with `-- <slot> <claim id>`.
- Titles are capped and single-line. A closing keyword may name only the claim's issue.
- Each claim has a request ceiling: a damage limit for the shared token's rate budget, not a reserve.
- One verdict grammar for every reader (picker, `scripts/prove-pr.py`, the merge hook): a `Done:`, `Triage:` or
  `Grade:` line counts only with the trailer of the matching claim, and a grade only from a review claim with its
  `Evidence:` line and full head. The picker links a PR to an issue by branch name only.
- A review session starts on the default branch with user settings only; the claimed sha is a detached worktree.
  The coordinator keeps the GitHub reads, verdict validation and status posts of a proof and sends only the
  checkout-dependent commands to a fresh `run` guest. It merges with `--match-head-commit` and its own squash text.
- Close: the picker stops the instance it started; `container-idle-restart-<slot>` stops the slot's gate before it
  restarts the guest; `RuntimeMaxSec` (above the picker's timeout, from one shared option) ends it otherwise. The
  marker goes and guest sites answer 403; a request already admitted may finish. The guest is never signalled (rule 4).

**Isolation**, all set where containers are built (`modules/workers/core.nix`), so no slot can lack them:

| Change | Option | Probe ids |
|---|---|---|
| No root | the guest user's final merged groups hold no `wheel`; `security.sudo.enable = false` | I17, N7 |
| No privilege gain, no tun | `--no-new-privileges=yes`, `--inaccessible=/dev/net/tun` | I19, I22 |
| Smaller bounding set | `--drop-capability=` net_raw, mknod, sys_ptrace, audit_control, linux_immutable, sys_resource; the guest's init keeps sys_admin and net_admin, the job's user holds none | I18 |
| Limits | `container@<n>`: `MemoryMax`, `MemorySwapMax`, `TasksMax`, `CPUQuota`; front and signers `MemoryMax` | I23 |
| Guest chains | rendered whenever a slot exists; each veth paired with its address and ports; port 53 to the named resolver only; a connection limit per veth | I9, I15 |
| Internet | `instances.<n>.internet`, `web` (tcp 80, 443) or `none` (no direct forwarding, daemon socket masked), no default | I14 |
| Builders | output chain, always rendered: the resolver's address and port, then `meta skgid nixbld` reject to loopback, link-local, private and fleet IPv4 and all IPv6 | I3 (read half) |
| Nothing kept | `container-idle-restart-<slot>` empties the nix and eval caches, transcripts and hook state | N3 to N6 |

**Enforced by.** Assertions fail the push's evaluation. `checks.guest-secrets`, the filter's tests and
`nixos:workers-eval-test` are the narrow checks for a change under `modules/workers/` or to the filter. Probe rows
are acceptance after a deploy, per host and slot kind.

| Rule | Check |
|---|---|
| Readers of each token | assertion: the units whose rendered config names a table secret's path equal the table's reader column |
| Front and gates hold no credential | `checks.guest-secrets`: no credential directive of any kind, no `EnvironmentFile`, no secret path in any environment |
| Who may reach a signer or gate | assertion: only gate templates name `sign-github`; a `pool-gate-<slot>` user or group is named by its gate and the front; no other members |
| No credential from a home | assertion over every credential source; the home gh login option is deleted |
| Secrets are root 0400 at default paths | assertion over `sops.secrets` and `templates`; an allow list that may only shrink |
| No guest site answers without a claim | behavioural test on the real Caddyfile: with no marker a recording upstream sees nothing on any guest site; with one slot's marker, only that slot; each route reaches only its own signer |
| One claim per slot, fresh guest | filter test: two starts at once leave one gate and an intact socket; picker test: no claim on a slot whose cleanup failed |
| Per-job rules, verdict grammar | filter tests on the Nix-rendered table, one pass and one refusal per kind and cell; one grammar fixture run by all three readers |
| Claim life | assertion: finite `RuntimeMaxSec` between two bounds, `Restart=no`, `restartIfChanged=false`; a stale gate after a deploy reads as not live |
| Guest flags, groups, binds | `checks.guest-secrets`, per instance on every host: the exact flags, no `--capability`, effective groups and sudo, limits set, each bind's exact source, target, mode and idmap |
| Firewall | assertion on the ordered rule list and that the chains exist with any slot; the table loads in a scratch namespace; probe: a real fixed-output build is refused loopback |
| No fleet listener (slice 8) | assertion: `sam.fleet.listeners` has no `github-egress`; the front gets `IPAddressDeny=any` but guests and localhost |
| Rotation | script test: `basic` is base64 of `x-access-token:` plus the token; the gate counts upstream 401s, with an alert whose delivery is tested |
| It holds live | the probe as a check per host, slot kind and id; a missing row is unknown; its allow file may only lose ids |

## Alternatives considered

- **A, the proxy holds everything** (chosen, two of three judges): the only design where the guest-facing process
  holds no token. Cut down: one signer per purpose and one gate per slot, not one unit per credential.
- **B, credentials into the guest by systemd:** a guest-held nonce adds nothing, since guest root reads it and the
  veth already names the slot. Kept from it: one gate per slot and the claim lifecycle.
- **C, users and permissions first** (one judge): smallest diff, but the Caddy that parses guest bytes keeps the
  GitHub token. Kept from it: split only where it pays, the `internet` option, static groups as the socket boundary.
- **Keep the acer hop:** the token stays on one disk, but msi and asus keep a path guarded by source address alone.
- **`systemd-creds` with the host key or TPM:** cannot be prepared off-host and adds nothing against host root.

## Consequence

Residual risk, stated plainly:

- The long-lived tokens remain. The GitHub token still has `repo` scope and no expiry, now at rest on three hosts
  and in the owner's login (C2). Closing a gate closes a path, never the token. A separate fine-grained token of the
  owner's own account would make GitHub refuse administration and other repositories; it fits the same secret and
  stays the owner's choice. The copy may die at `gh auth refresh` or logout (unverified): rotate after either.
- A job acts as the owner inside its allow-list: its comments, PR and issues are `sammasak` (D1). The filter sees
  ref names, not ancestry or commit messages. A reviewer still runs the code it grades in the guest that may grade,
  so a grade stays evidence and the coordinator's re-run stays the authority (D5 narrowed, D6 open, rule 2).
- The kernel is shared, nested namespaces stay (I21), and so do the daemon socket and the store (I3, N8). Any slot
  can read what another job fetched into `/nix/store`, so read scope holds for the GitHub API only. A fixed-output
  build leaves from the host's network. A `none` slot still has DNS, the caches, GitHub text and model calls as
  channels. The shared lock (I8) and disk (I6) stay.
- Nothing holds a host site's port while the proxy is down: the uid rule governs who connects, not who listens. A
  fixed-output build (until slice 4's builder rule) or another uid in the host's network namespace can then bind
  127.0.0.1:4102 and answer the host user's fetch, push or REST call in GitHub's place. It gets no credential, and
  the proxy then fails to start and pages. The other host sites share this and answer a browser of the host user's
  too; the GitHub site alone refuses one (ADR 0001).
- A claimed job can spend model quota until its limit. Untested: guest boot under the flags, clone time through the
  gate. Costs: no sudo, cold caches per job (rule 8: time one job before and after).

Slices, smallest first. Owner steps are in slice 8 only; none needs a new identity or a new token.

| # | Slice | Check |
|---|---|---|
| 1 | The probe as a check with a shrink-only allow file; pins for sops owner and mode, binds, credential sources | the suite on msi and acer |
| 2 | Guest: no root, the three flags, limits | I17 I18 I19 I22 I23 N7; one boot per slot kind |
| 3 | Idle restart empties caches, transcripts and hook state; a claim waits for it | N3 to N6; eval time before and after |
| 4 | Firewall: chains with any slot, resolver-only DNS, `internet`, builder rules, connection limit | I9 I14 I15; order assertion |
| 5 | Split: token-free front, signers, the filter's own user; routes and the hop unchanged | reader and group assertions; a push still works |
| 6 | Gate per slot on hosts that sign: claim, lock, picker start and stop, marker on every guest site, per-kind table | C3 C4 C6 C8; behavioural test |
| 7 | One verdict grammar in picker, proof and merge hook; review worktree; proof commands in a `run` guest | grammar fixture; D5 |
| 8 | Token into sops on every slot host, then delete the home read and the hop. Owner: one fill command that prints nothing, and msi and asus as recipients | no-home assertion with an empty list; an msi push with acer's proxy stopped |
