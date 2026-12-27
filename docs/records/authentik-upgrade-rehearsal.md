# Authentik: supported version, restore rehearsal and the upgrade path (#2190)

Status: decided 2026-12-27 for #2190 (epics #2187, #2150). Code evidence only: the flake check
`checks.x86_64-linux.authentik-restore-rehearsal` (`scripts/test-authentik-blueprints-apply.py`,
`flake-modules/authentik-blueprints-apply-check.nix`) built on msi. Nothing here was read from or changed on acer-swift.
The live facts (acer-swift runs 2026.5.6 from this pin, 34 or more blueprint instances successful after #2197, #2233
and #2238, `authentik-state-read` logging sanitized state) are the coordinator's reading, not this record's.

## Versions

| Item | Value | Source |
|---|---|---|
| Tree | `authentik` 2026.5.6, its Python package 2026.5.6, `authentik-outposts` ldap, proxy and radius 2026.5.6 (the embedded outpost is the server package's), PostgreSQL 16.16 | `modules/homelab/authentik.nix` asserts `version = "2026.5.6"`; evaluated on msi at main 85a8d335 |
| nixpkgs | 2026.5.6 at the repo pin (23bf3288), on nixos-unstable (08188e72, 26 Dec) and on master; nixos-26.05 has 2025.12.6, nixos-25.11 2025.10.1; no second authentik attribute | `pkgs/by-name/au/authentik/package.nix` on each ref, fetched 27 Dec |
| nixpkgs, pending | open PR NixOS/nixpkgs#580618 "authentik: 2026.5.6 -> 2026.8.5" | GitHub, 27 Dec |
| Upstream releases | 2026.5.10 (10 Dec), 2026.8.7 (25 Nov), 2026.11.1 (17 Dec) are the latest patch of each series | goauthentik/authentik releases, 27 Dec |
| Upstream supported | 2026.8.x and 2026.11.x only | https://docs.goauthentik.io/security/policy/, fetched 27 Dec |

## Decision

**Friend and visitor enrolment (#2198) stays off while acer-swift runs Authentik 2026.5.6.** This covers the Google
source, the home-friends bindings and #2193's rollout to friends. #2190 asks for a supported version before visitor
enrolment, and 2026.5.6 is neither supported nor patched. Two separate gates clear it:

1. **The published advisories:** 2026.5.10 deployed and read live on acer-swift. It carries every fix listed below,
   because the 2026.5 fixes landed in 2026.5.7 and 2026.5.9. The coordinator approved carrying it as a security fix
   on the issue (#2190, comment 8114388654), and that PR is being built on branch `authentik/2190-carry-2026-5-x`.
   This record does not do the bump.
2. **The "supported series" criterion:** 2026.8.7 or later (or a 2026.11.x) deployed on acer-swift, or the owner's
   explicit acceptance of running an unsupported series, quoted verbatim here. 2026.5.10 alone does not clear it,
   because upstream promises no further 2026.5 fixes. 2026.8.5, the version in NixOS/nixpkgs#580618, is not enough
   either: it lacks the 25 Nov fixes, which landed in 2026.8.7.

Upstream supports only 2026.8.x and 2026.11.x. The final target is 2026.11.1.

## Advisories 2026.5.6 lacks

Read on 27 Dec from `gh api repos/goauthentik/authentik/security-advisories --paginate` (published advisories whose
vulnerable range includes 2026.5.6) and from each advisory's Impact section. The range includes 2026.5.6 for 16. None
is fixed only in 2026.5.10. "Here" judges reachability on this tree. It reads no live state unless it says so.

| Advisory | Severity | Fixed in | Title | Here |
|---|---|---|---|---|
| [GHSA-hp5v-fgcf-jhrh](https://github.com/goauthentik/authentik/security/advisories/GHSA-hp5v-fgcf-jhrh) | critical | 2026.5.9, 2026.8.7 | Request smuggling via forwarded hop-by-hop headers | Applies. Upstream: all deployments, and a reverse proxy in front does not reliably prevent it; Caddy in front is not a mitigation here. |
| [GHSA-jw8g-8f5p-9pwm](https://github.com/goauthentik/authentik/security/advisories/GHSA-jw8g-8f5p-9pwm) | critical | 2026.5.9, 2026.8.7 | Flow stages skipped on errors during policy execution | Applies. The default authentication flow is the affected case: while a policy errors (a full database disk, for example), a known username or email signs in without password or second factor. |
| [GHSA-55mc-jpww-xm3p](https://github.com/goauthentik/authentik/security/advisories/GHSA-55mc-jpww-xm3p) | critical | 2026.5.9, 2026.8.7 | Unauthenticated access via path normalization differential in nginx forward-auth mode | Does not apply. Upstream: only the nginx forward-auth integration. `modules/homelab/edge.nix` calls `forward_auth` with `uri /outpost.goauthentik.io/auth/caddy`, and on main (#2254, merged, not yet read live) Caddy answers a client's own `/outpost.goauthentik.io/auth/*` with 404. |
| [GHSA-j3px-vjgh-6p6f](https://github.com/goauthentik/authentik/security/advisories/GHSA-j3px-vjgh-6p6f) | high | 2026.5.9, 2026.8.7 | Authentication bypass in proxy providers via path normalization differential | Does not apply to the tree. Upstream limits it to proxy providers with Unauthenticated Paths or URLs entries that match more than an exact path. The tree's only proxy provider, `sammasak-domain-gate` (forward_domain), sets no `skip_path_regex`, so it keeps the empty default. A blueprint leaves fields it does not list alone, and `authentik-state-read` does not print this one, so the live value is unread. |
| [GHSA-h6c5-mpvq-j4jc](https://github.com/goauthentik/authentik/security/advisories/GHSA-h6c5-mpvq-j4jc) | high | 2026.5.7, 2026.8.2 | Privilege escalation via delegated group and user management | Not reachable today: no blueprint grants a role or permission, and only superusers manage users and groups. It becomes reachable the day an operator or friend role gets group or user management. |
| [GHSA-qgqp-xh8r-v73r](https://github.com/goauthentik/authentik/security/advisories/GHSA-qgqp-xh8r-v73r) | high | 2026.5.7, 2026.8.2 | MFA bypass via recipient override in the email authenticator | Not reachable from the tree: no email authenticator stage is bound in any flow. Live MFA devices are unread. |
| [GHSA-6v2c-352p-ghmw](https://github.com/goauthentik/authentik/security/advisories/GHSA-6v2c-352p-ghmw) | high | 2026.5.9, 2026.8.7 | Federated JWTs matched to existing users by username | Not today: no OAuth2 provider in the tree accepts federated JWTs. Relevant to the Google source plan (#2198) if a provider ever lists that source for JWT federation. |
| [GHSA-pcqx-8jx6-68x4](https://github.com/goauthentik/authentik/security/advisories/GHSA-pcqx-8jx6-68x4) | high | 2026.5.9, 2026.8.7 | Unbounded decompression of SAML messages | Applies (availability). Upstream: all deployments, SAML used or not. A burst of small requests to `/application/saml/` can exhaust memory. |
| [GHSA-pvq8-8pj6-m4r4](https://github.com/goauthentik/authentik/security/advisories/GHSA-pvq8-8pj6-m4r4) | high | 2026.5.9, 2026.8.7 | Cross-site scripting via notification links | Applies in form, since the packaged notification rules deliver local notifications to administrators. By default only superusers and outposts can create such events. |
| [GHSA-p8h5-jjx3-27hf](https://github.com/goauthentik/authentik/security/advisories/GHSA-p8h5-jjx3-27hf) | high | 2026.5.9, 2026.8.7 | Cross-site scripting via sent emails in the event log | Applies in form: all deployments, but by default only superusers and outposts can exploit it. |
| [GHSA-m9h4-7j9c-55x9](https://github.com/goauthentik/authentik/security/advisories/GHSA-m9h4-7j9c-55x9) | high | 2026.5.7, 2026.8.2 | Certain stored credentials readable with view permission alone | Not reachable today: no non-superuser holds view permission on a configuration. |
| [GHSA-9r9v-255q-7ffr](https://github.com/goauthentik/authentik/security/advisories/GHSA-9r9v-255q-7ffr) | high | 2026.5.9, 2026.8.7 | Command execution via Kubernetes outpost integrations | Does not apply: there is no Kubernetes integration, and only superusers could create one. |
| [GHSA-g9hc-mm35-wh9v](https://github.com/goauthentik/authentik/security/advisories/GHSA-g9hc-mm35-wh9v) | high | 2026.5.9, 2026.8.7 | Recipient override in the SMS authenticator | Does not apply: there is no SMS authenticator. |
| [GHSA-cxwx-9x59-28qm](https://github.com/goauthentik/authentik/security/advisories/GHSA-cxwx-9x59-28qm) | high | 2026.5.7, 2026.8.2 | Denial of service via malformed SAML messages | Does not apply: SAML is not used (upstream: SAML deployments only). |
| [GHSA-cqj8-fxxf-9pg7](https://github.com/goauthentik/authentik/security/advisories/GHSA-cqj8-fxxf-9pg7) | high | 2026.5.7, 2026.8.2 | Authentication bypass in SAML sources via assertion confusion and replay | Does not apply: there is no SAML source. |
| [GHSA-4x4c-384x-386f](https://github.com/goauthentik/authentik/security/advisories/GHSA-4x4c-384x-386f) | medium | 2026.5.9, 2026.8.7 | Webhook responses disclosed by notification transport tests | Not reachable: only superusers manage notification transports. |

Disputed reading, resolved: the review of #2252 held that GHSA-j3px-vjgh-6p6f applies to the Caddy forward-auth path.
The advisory text limits it to providers with non-exact Unauthenticated Paths or URLs, and the tree has none, so the
earlier consult's reading stands for the tree. The forward-auth path is reached by GHSA-hp5v-fgcf-jhrh (all
deployments) and GHSA-jw8g-8f5p-9pwm (the login flow it ends in). The live `skip_path_regex` of the domain gate is
still owed: add it to `authentik-state-read`, or read it once, before calling the live provider clean.

## Sequence

Per https://docs.goauthentik.io/install-config/upgrade/ (fetched 27 Dec): no major release may be skipped; take the
latest patch of each series first; back up PostgreSQL before each step; never downgrade; keep outposts at the server's
version. The embedded outpost ships in the server package, so it moves with the server.

1. **Required first, before any series upgrade:** 2026.5.10, an override of the nixpkgs `authentik` package (version
   and source hashes) carried in this tree until nixpkgs is at or past it. The version assert in
   `modules/homelab/authentik.nix` fails the build when nixpkgs moves, and that failure is the cue to drop the
   override. This is the carry PR above, rehearsed with `from` on 2026.5.6 and `to` on 2026.5.10.
2. The latest 2026.8.x, 2026.8.7 or later, once nixpkgs carries it. A 2026.8.5 bump alone is not a stopping point.
3. The latest 2026.11.x.

Packaging a new series ourselves (Go and, from 2026.8, Rust server and outpost, the web build, the Python set) stays
out (rule 11). A patch override within 2026.5 uses the same toolchains and is a standard Nix piece.

What each series step needs here, from the release notes (https://docs.goauthentik.io/releases/2026.8/ and
https://docs.goauthentik.io/releases/2026.11/, fetched 27 Dec):

- 2026.8: forwarded headers count only from `listen.trusted_proxy_cidrs`. Caddy reaches Authentik on loopback, so
  check before the step that loopback is in the effective list. Otherwise the gate breaks with mixed-content and
  endless-loading errors. The server and outpost are rewritten in Rust, and the lifecycle refuses an unsupported major
  skip before migrating. `hash_password` no longer takes a positional password.
- 2026.11: Authentik does not start without a base URL after setup (`AUTHENTIK_WEB__BASE_URL` or the System setting).
  The tree sets none, so the bump PR adds it to `settings`. Multi-tenancy is removed (this deployment has one schema).
  Property mappings must return a dict or None (the Grafana and Open WebUI scope mappings are packaged ones). The
  login page no longer opens a WebSocket. `GET /core/applications/` no longer evaluates policies, so anything reading
  the library's per-user list must use `/core/applications/@accessible/` (#2189's launcher record reads the old one).

## The rehearsal check

`authentik-restore-rehearsal` runs the existing fresh-database harness as the source side: acer-swift's blueprint
directory, packaged blueprints, every custom blueprint applied twice with no model changed by the second pass, and the
existing persona asserts. It adds `isolated-owner` (grafana-admins and the superuser group) to the personas
(grafana-viewer, grafana-admin, artex-operator, home-owner, friend, stranger, a group-less internal user and the
others the harness makes), records the decisions, and takes `pg_dump -Fc`. The decisions are every application's
access verdict for every `isolated-*` user (`PolicyAccessView.user_has_access`), the default-app-access flag, the
default brand's flows, every stage binding of the brand's authentication flow (order, plan and re-evaluation flags,
invalid-response action, engine mode, policy binding count) and every user login stage's session settings.

The restore side starts a new PostgreSQL cluster, `pg_restore --exit-on-error` into an empty database, refuses the
dump if it holds a migration this release does not know (a downgrade), runs the install-id system migration when missing and the Django migrations, the
startup signals and the blueprint apply twice, and compares. Email goes to 127.0.0.1:9 inside a build sandbox with no
network, and no worker runs queued tasks, so nothing is delivered.

Two seeds must fail: `drop-membership` removes the ARTEX operator's groups in the restored copy, and the check
requires exactly one difference (`sammasak-domain-gate`, `isolated-persona-artex-operator`, true to false);
`future-migration` adds a `django_migrations` row from a newer release, and the check requires the downgrade refusal.

The two sides are `from` and `to` in the check's `let`. Both are acer-swift's package today, so today the check proves
restore plus migration within 2026.5.6. A bump PR keeps `from` on the old package (a temporary input pinned to the old
nixpkgs rev is enough) and lets `to` follow acer, so the same check then migrates an old dump with the new release.
Both sides share the head's blueprint directory and PostgreSQL. In a bump PR the source side therefore applies the new
tree's blueprints with the old release, which may not validate. The cross-version path is untested until such a PR
runs it.

The restored side re-applies the same blueprint directory before comparing, which heals any blueprint-managed row.
The comparison therefore tests the state blueprints do not own: users, group memberships and anything set by hand.

Known gap in the downgrade guard: it reads only applied migrations of apps this release has. A dump from a newer
release whose new rows are all in an app this release lacks passes it silently. Closing the gap would also refuse
rows that live databases keep from apps upstream has since removed, so for now it is recorded rather than enforced.

Result on msi, head 6ead2c64: rc 0 (1031 s wall, lock wait included). The clean restore printed
`{"restore_differences": []}` and `{"restore_decisions_identical": true}` over 13 users, 3 applications and 4 login
flow stage bindings, with both applies on the restored copy idempotent; `drop-membership` printed exactly the one
expected difference and `future-migration` the refusal of `authentik_core.9999_from_a_newer_release`. The first run
(611657fc) failed closed: Django records every migration a squashed one replaces, so the guard refused the dump's own
history until it counted those names as known. A live database with rows from migrations long since dropped from
disk would also be refused; then read the list before overriding anything.

## Live steps for a real upgrade (coordinator, per step)

What rolls back how: configuration and secrets (the sops files in git, the Authentik secret key the dump depends on
among them) roll back with the system generation. The database never does. It is restored from the step 1 dump,
never opened by an older binary after a migration. Files under `/var/lib/authentik` (`storage.file.path`: media and
uploaded files; `certs/`, the certificate discovery directory; any other local state) are in neither, so step 1
copies them.

1. Before: start `authentik-state-read` and keep its journal output (brand, MFA, stage bindings, outpost providers,
   trusted proxies, blueprint instances). Then `systemctl start authentik-backup`, and confirm a new
   `/var/lib/authentik-backup/latest.dump` that `pg_restore --list` reads. Start `authentik-offhost` on lenovo for
   the off-host copy. Copy `/var/lib/authentik` with ownership and modes kept (for example
   `tar -C /var/lib -cpf /var/lib/authentik-backup/state-<date>.tar authentik`) and list it back. Note the running
   system generation.
2. Rehearse: the bump PR's `authentik-restore-rehearsal` green with `from` on the running version.
3. Deploy acer-swift. `authentik-migrate` runs before the worker and server. Read its journal for `migration
   inconsistency` and errors.
4. After: run `authentik-state-read` again and diff it against step 1. Expect the same blueprint instance count with
   zero errors. Then verify-service on auth, Grafana and ARTEX through Caddy, an owner sign-in with MFA in a fresh
   browser, and a recovery flow run independent of the owner's session.
5. Rollback (never boot the old binary on the migrated database):
   1. Stop `authentik`, `authentik-worker` and `authentik-migrate`.
   2. Drop the `authentik` database and recreate it empty, owned by the `authentik` role.
   3. `pg_restore` the step 1 dump as that role.
   4. Restore `/var/lib/authentik` from the step 1 tar.
   5. Switch acer-swift back to the step 1 generation (or deploy the revert), which brings the configuration and
      secrets back.
   6. Start the units and repeat step 4.

## Unproven

- Owner MFA, the recovery flow on live and remembered sessions across the upgrade: no fixture has the owner's devices
  or a browser session, so they stay live reads for step 4.
- A real cross-version migration: no newer package exists in nixpkgs yet; the 2026.5.10 carry PR is the first run.
- The live `skip_path_regex` of the domain gate, and the live MFA devices and stages, for the advisory table.
- The live database restored: the rehearsal restores a synthetic database, not a copy of acer's dump.
- Proxy trust from the Caddy hop, canonical HTTPS redirects and Grafana or ARTEX sign-in end to end: live only.
