# 0102: Authentik's default login stage offers an opt-in 7 day remember-me

## Status

Proposed (26 December 2026), nixos-config#2164, epic #2150 section 0. Applied by the blueprint
modules/homelab/authentik/blueprints/custom/login-persistence.yaml. Enforced by checks.x86_64-linux.authentik-blueprints-apply
(scripts/test-authentik-blueprints-apply.py), which applies it twice to a fresh database and asserts the row and its
bindings. Live reading owed after the acer deploy.

## Context

Every sign-in at auth.sammasak.dev ends in a browser-session cookie, so the owner signs in again after each browser
restart. Previous values of the stage `default-authentication-login`, as a fresh 2026.5.6 database creates them:
`session_duration` `seconds=0`, `remember_me_offset` `seconds=0`, `remember_device` `days=30`,
`terminate_other_sessions` false, no network or GeoIP binding. Live reading on 26 December 2026, without signing in:
the brand's authentication flow is `default-authentication-flow`, the brand has no recovery flow, the identification
challenge has `enable_remember_me` false and `passwordless_url` null. The live stage row itself is not read yet; that
needs `sudo ak shell` on acer.

## Decision

One blueprint entry sets `session_duration: "seconds=0"` and `remember_me_offset: "days=7"` on that stage and
leaves every other field and binding as it is. In the
[2026.5.6 login stage](https://github.com/goauthentik/authentik/blob/version/2026.5.6/authentik/stages/user_login/stage.py)
an offset above zero makes the stage ask; the session expiry is `session_duration`, plus the offset when the user
ticks remember-me. Unticked gives 0, a browser session as before; ticked gives 7 days.

Scope: the one login stage of the brand's authentication flow. The same stage serves the admin account. Privileged
and recovery flows are not touched, because the brand has none. The stage is also bound in the packaged
`initial-setup` flow, which acer does not offer: the tenant's setup flag is set, and `GET /setup` answered `302 /`
on 26 December 2026 (#2179).

## Consequence

- The stage now sends an `ak-stage-user-login` challenge with a required `remember_me` boolean, so every scripted
  sign-in through the flow executor needs one more POST after the password stage:
  `{"component":"ak-stage-user-login","remember_me":false}` (or `true`). The coordinator's curl sign-in must add it
  before acer deploys.
- With the question asked, the stage no longer writes the `authentik_device` known-device cookie
  (`remember_device` applies only when no remember-me is offered); a known device is then recognised by a session
  from the same IP only.
- Rollback: a blueprint entry setting `remember_me_offset: "seconds=0"` on the same stage. Deleting the file does
  not revert the row; blueprints do not undo attributes they once set.
