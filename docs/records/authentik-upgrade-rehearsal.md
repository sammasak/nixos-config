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

2026.5.6 is not supported: the support table lists only 2026.8.x and 2026.11.x, so 2026.5 gets no promised security
fix (2026.5.7 to 2026.5.10 shipped anyway, and the tree has none of them). The target is 2026.11.1.

No upgrade now, because nixpkgs offers nothing newer at the pin, on nixos-unstable or on master, and packaging a newer
Authentik here (Go and, from 2026.8, Rust server and outpost, the web build, the Python set) is a new platform feature
(rule 11). The next bump is the nixpkgs one that carries 2026.8 (#580618 or its successor); until then the gap is
recorded, not closed.

Sequence, per https://docs.goauthentik.io/install-config/upgrade/ (fetched 27 Dec): no skipping a major release, the
latest patch of each series first, a PostgreSQL backup before each step, no downgrade, outposts at the server's
version. Here: 2026.5.6, then 2026.5.10 (if nixpkgs ever carries it), then the latest 2026.8.x (2026.8.7 today), then
the latest 2026.11.x. The embedded outpost ships in the same package, so it moves with the server.

What each step needs here, from the release notes (https://docs.goauthentik.io/releases/2026.8/ and
https://docs.goauthentik.io/releases/2026.11/, fetched 27 Dec):

- 2026.8: forwarded headers count only from `listen.trusted_proxy_cidrs`; Caddy reaches Authentik on loopback, so check
  that loopback is in the effective list before the step, or the gate breaks with mixed-content and endless-loading
  errors. The server and outpost are rewritten in Rust; the lifecycle refuses an unsupported major skip before migrating.
  `hash_password` no longer takes a positional password.
- 2026.11: Authentik does not start without a base URL after setup (`AUTHENTIK_WEB__BASE_URL` or the System setting),
  and the tree sets none, so the bump PR adds it to `settings`. Multi-tenancy is removed (one schema here). Property
  mappings must return a dict or None (the Grafana and Open WebUI scope mappings are packaged ones). The login page no
  longer opens a WebSocket. `GET /core/applications/` no longer evaluates policies: anything reading the library's
  per-user list must use `/core/applications/@accessible/` (#2189's launcher record reads the old one).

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

The two sides are `from` and `to` in the check's `let`; both are acer-swift's package today, so today it proves
restore plus migration within 2026.5.6. A bump PR keeps `from` on the old package (a temporary input pinned to the old
nixpkgs rev is enough) and lets `to` follow acer, so the same check then migrates a 2026.5 dump with the new release.

Result on msi, head 6ead2c64: rc 0 (1031 s wall, lock wait included). The clean restore printed
`{"restore_differences": []}` and `{"restore_decisions_identical": true}` over 13 users, 3 applications and 4 login
flow stage bindings, with both applies on the restored copy idempotent; `drop-membership` printed exactly the one
expected difference and `future-migration` the refusal of `authentik_core.9999_from_a_newer_release`. The first run
(611657fc) failed closed: Django records every migration a squashed one replaces, so the guard refused the dump's own
history until it counted those names as known. A live database with rows from migrations long since dropped from
disk would also be refused; then read the list before overriding anything.

## Live steps for a real upgrade (coordinator, per step)

1. Before: start `authentik-state-read` and keep its journal output (brand, MFA, stage bindings, outpost providers,
   trusted proxies, blueprint instances); `systemctl start authentik-backup` and confirm a new
   `/var/lib/authentik-backup/latest.dump` that `pg_restore --list` reads; start `authentik-offhost` on lenovo for the
   off-host copy. Note the running system generation.
2. Rehearse: the bump PR's `authentik-restore-rehearsal` green with `from` on the running version.
3. Deploy acer-swift. `authentik-migrate` runs before the worker and server; read its journal for `migration
   inconsistency` and errors.
4. After: `authentik-state-read` again and diff against step 1, expected blueprint instance count with zero errors;
   verify-service on auth, Grafana and ARTEX through Caddy; an owner sign-in with MFA in a fresh browser; a recovery
   flow run independent of the owner's session.
5. Rollback (never boot the old binary on the migrated database): stop `authentik`, `authentik-worker` and
   `authentik-migrate`; drop and recreate the `authentik` database empty, owned by the `authentik` role; `pg_restore` the
   step 1 dump as that role; switch acer-swift back to the step 1 generation (or deploy the revert); start the units;
   repeat step 4.

## Unproven

- Owner MFA, the recovery flow on live and remembered sessions across the upgrade: no fixture has the owner's devices
  or a browser session, so they stay live reads for step 4.
- A real cross-version migration: no newer package exists in nixpkgs yet.
- The live database restored: the rehearsal restores a synthetic database, not a copy of acer's dump.
- Proxy trust from the Caddy hop, canonical HTTPS redirects and Grafana or ARTEX sign-in end to end: live only.
