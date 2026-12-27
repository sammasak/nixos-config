# SSO session matrix: the before-reading (#2165)

Status: before-reading, taken 26 to 27 December 2026 (CET) from lenovo (LAN address 192.168.10.154, so the ARTEX
LAN rule admits it). It is the BEFORE half of one record: #2205 adds the visitor rows and the after-reading to this
same file, and #2165 closes into #2205 when those friend rows exist.

Scope: status codes, redirect targets (path only, no query) and prompt type. No cookie values, tokens, user data or
page content of private dashboards were read or kept; cookie rows name the cookie, its domain and its lifetime only.

## Result in one paragraph

No signed-in session was available. The stored browser session of the coordinator's Playwright login server was not
signed in at 23:49 CET (every gated app landed on the Authentik identification stage), and this record never obtains
credentials, so every signed-in cell is `unknown: no session` and every cell that needs a sign-in to set up is `owed`
with its steps below. What was observed: the unauthenticated behaviour of every app, stable at 0, 5 and 31 minutes;
the first challenge of the login flow; and the domain gate's outpost cookie, which a gated visit sets before any
sign-in with a lifetime of 30 minutes (the provider's `access_token_validity`). Herman and ntfy answer 200 with no
session at every reading.

Metric (issue #2165): matrix cells with an observed value. Before: 0. Now: 52 observed (30 unauthenticated cells, 20
fresh-context cells, the first login challenge and the 31 minute outpost cookie reading); the signed-in cells are
unknown or owed with the reason.

## Setup as deployed (read from main, not live)

| Item | Value | Source |
|---|---|---|
| Domain gate | one forward-domain proxy provider, cookie domain `sammasak.dev`, access token 30 min, refresh token 30 days, application `policy_engine_mode: any` with no bindings | modules/homelab/authentik/blueprints/custom/domain-gate.yaml |
| Login stage | `session_duration` 0 (browser session), `remember_me_offset` 7 days, opt-in (#2181) | modules/homelab/authentik/blueprints/custom/login-persistence.yaml, docs/adr/0102-authentik-opt-in-remember-me.md |
| Grafana | behind the domain gate and its own generic OAuth client (auto login, no login form); provider access token 5 min, refresh token 30 days but `use_refresh_token` unset and no `offline_access` scope; Grafana's own session lifetimes are the upstream defaults (not set) | modules/homelab/monitoring/grafana.nix, modules/homelab/authentik/blueprints/custom/grafana.yaml |
| ARTEX | `403` outside `sam.fleet.lanCidr`, then the domain gate | modules/homelab/edge.nix |
| Herman | static file server, no gate | modules/homelab/edge.nix |
| ntfy | reverse proxy, no gate (listed for context; not one of the issue's apps) | modules/homelab/edge.nix |

## Unauthenticated rows (plain curl, no cookies)

"top" is a top-level GET. "bg" is a background-style request: `Accept: application/json` and
`X-Requested-With: XMLHttpRequest`. A redirect shows its target path. Times are CET: 23:49 and 23:54 on 26 Dec,
00:20 on 27 Dec.

| App, request | 0 min | 5 min | 31 min |
|---|---|---|---|
| Authentik top (`/`) | 302 /flows/-/default/authentication/ (23:49) | 302 /flows/-/default/authentication/ (23:54) | 302 /flows/-/default/authentication/ (00:20) |
| Authentik bg (`/api/v3/core/users/me/`) | 403 (23:49) | 403 (23:54) | 403 (00:20) |
| Grafana top | 302 /application/o/authorize/ (23:49) | 302 /application/o/authorize/ (23:54) | 302 /application/o/authorize/ (00:20) |
| Grafana bg (`/api/user`) | 302 /application/o/authorize/ (23:49) | 302 /application/o/authorize/ (23:54) | 302 /application/o/authorize/ (00:20) |
| ARTEX top | 302 /application/o/authorize/ (23:49) | 302 /application/o/authorize/ (23:54) | 302 /application/o/authorize/ (00:20) |
| ARTEX bg (`/api/health`) | 302 /application/o/authorize/ (23:49) | 302 /application/o/authorize/ (23:54) | 302 /application/o/authorize/ (00:20) |
| Herman top | 200 (23:49) | 200 (23:54) | 200 (00:20) |
| Herman bg (`/manifest.json`) | 200 (23:49) | 200 (23:54) | 200 (00:20) |
| ntfy top | 200 (23:49) | 200 (23:54) | 200 (00:20) |
| ntfy bg (`/v1/health`) | 200 (23:49) | 200 (23:54) | 200 (00:20) |

Reading: the outpost answers a background request exactly as a top-level one, `302` to the authorize endpoint, not a
`401`. A page script's `fetch` therefore follows a cross-origin redirect into the login flow and fails as an opaque or
CORS error, not as a clean 401 an app can handle. Whether the same holds for a signed-in session whose 30 minute
outpost token has lapsed is the 31 minute signed-in row below, still unknown.

## Fresh browser context (Playwright, new isolated context, 26 Dec 23:50 CET)

| App | Status of the landing page | Lands on | Prompt type | Cookies set (name, domain, lifetime) |
|---|---|---|---|---|
| Authentik `/` | 200 | `/if/flow/default-authentication-flow/` | `ak-stage-identification`: one field, username or email; no password field on this stage; no sources (no Google or other social login); no passkey; `enable_remember_me` false | `authentik_session`, auth.sammasak.dev, browser session |
| Grafana | 200 | the same Authentik flow, through the domain gate's authorize redirect (Grafana's own OAuth login is never reached) | same identification stage | adds `authentik_proxy_02e8df34`, `.sammasak.dev`, persistent, 30 min, HttpOnly, Secure, SameSite Lax |
| ARTEX | 200 | the same Authentik flow | same identification stage | the same two |
| Herman | 200 | Herman itself | none | none of its own |
| ntfy | 200 | ntfy itself | none | none of its own |

The stored (default) context of the Playwright login server, read at 23:49 CET, held the same two cookie names: a
browser-session `authentik_session` and an outpost cookie with 29 minutes left. It holds no signed-in session.
At 27 Dec 00:21 CET (31 minutes after the outpost cookie was set) that cookie had expired and was gone; a top-level
Grafana visit landed on the identification stage again (200) and set a new outpost cookie with 30 minutes. The
authorize request the outpost builds asks for the scopes `openid entitlements profile email ak_proxy`.

## Remember-me (the 7 day opt-in from #2181)

| Step | Observed (26 Dec 23:50 CET) |
|---|---|
| 1. Identification stage | username or email, `enable_remember_me` false (this flag is the identification stage's own "remember my username", not the 7 day option) |
| 2. Password stage | owed: shown only after an identifier is submitted, which this record does not do |
| 3. MFA stage, if the account has one | owed, same reason |
| 4. `ak-stage-user-login` with the required `remember_me` choice ("Stay signed in") | owed, same reason. Expected from ADR 0102 and the 2026.5.6 stage: unticked gives a browser session, ticked gives 7 days |

## Signed-in rows

Every cell here is `unknown: no session` (26 Dec 23:49 CET: the stored session was not signed in). The 31 minute row
is the one that matters: the outpost cookie lives 30 minutes, so at 31 minutes the gate must either renew silently
from the Authentik session or send the request to the login flow.

| App, request | 0 min | 5 min | 31 min |
|---|---|---|---|
| Authentik top (`/if/user/`) | unknown: no session | unknown: no session | unknown: no session |
| Authentik bg (`/api/v3/core/users/me/`) | unknown: no session | unknown: no session | unknown: no session |
| Grafana top | unknown: no session | unknown: no session | unknown: no session |
| Grafana bg (`/api/user`) | unknown: no session | unknown: no session | unknown: no session |
| ARTEX top | unknown: no session | unknown: no session | unknown: no session |
| ARTEX bg (`/api/health`) | unknown: no session | unknown: no session | unknown: no session |
| Herman top and bg | 200 without a session (no gate), see above | 200 | 200 |

| Condition | Authentik | Grafana | ARTEX | Herman |
|---|---|---|---|---|
| Browser restart, remember-me unticked | unknown: no session | unknown: no session | unknown: no session | 200, no session needed |
| Browser restart, remember-me ticked | unknown: no session | unknown: no session | unknown: no session | 200 |
| Next day, ticked and unticked | unknown: no session | unknown: no session | unknown: no session | 200 |
| Sign-out | owed: disposable test account | owed | owed | not applicable, no session |
| Second sign-in on another device | owed: disposable test account | owed | owed | not applicable |
| Session revocation | owed: disposable test account | owed | owed | not applicable |
| Account disablement | owed: disposable test account | owed | owed | not applicable |
| Role removal | owed: disposable test account | owed (Grafana role) | owed | not applicable |
| Android, home Wi-Fi and mobile data | owed: owner observation | owed: owner observation | owed: owner observation | owed: owner observation |
| Owner's everyday browser profile | owed: owner observation | owed: owner observation | owed: owner observation | owed: owner observation |

## Owed steps

Sign-out, second device, revocation, disablement and role removal are not run on the shared Playwright session,
because they would end it for every other user of that server. They need a disposable Authentik account,
`sso-matrix-probe`, internal type, no MFA exemption, member of no group except `grafana-admins` for the role row; the
coordinator creates and deletes it. In each step record, per app, top and bg status with the time.

1. Signed-in timing rows: in a fresh persistent context, sign in as the probe with remember-me unticked, open
   Authentik, Grafana and ARTEX at 0, 5 and 31 minutes (top-level visit and a `fetch` of the bg URL from the app's
   page). Repeat with remember-me ticked. Then close and reopen the context for the restart rows, and repeat the
   next day.
2. Second device: sign the probe in from two isolated contexts A and B; sign out in A; read every app in B.
3. Sign-out: in A, open `https://auth.sammasak.dev/flows/-/default/invalidation/`; then read Grafana and ARTEX top and
   bg in A at 0 and 5 minutes. Separately, Grafana's own `/logout`, then Authentik and ARTEX in the same context: this
   tells app-only logout from the Authentik sign-out.
4. Revocation: list the probe's sessions with `GET /api/v3/core/authenticated_sessions/?user__username=sso-matrix-probe`,
   `DELETE` each by its uuid (ADR 0102), then read every app at 0, 5 and 31 minutes.
5. Disablement: set the probe inactive in the admin interface, then read every app at 0, 5 and 31 minutes, and Grafana
   until it refuses. This is the #2166 reading.
6. Role removal: remove the probe from `grafana-admins` while signed in, then read Grafana's reported role
   (`/api/user` org role) at 0, 5 and 31 minutes and after a fresh Grafana login.
7. Delete the probe and read that its sessions list is empty.

Owner observations: on an Android phone, on home Wi-Fi and then on mobile data, and in the owner's everyday desktop
browser profile, open `https://auth.sammasak.dev/`, Grafana and ARTEX; note the prompt type each shows, whether
remember-me is offered after the password, and, after ticking it, whether the apps open without a prompt after a
browser restart and the next day. Status and prompt only, no screenshots of dashboards.

## What #2166 (Grafana refresh) needs to decide

#2166 is done only if a Grafana session outlives account disablement. What decides it is step 5 above: minutes from
setting the probe inactive to Grafana refusing a top-level visit and a `/api/user` request. Two layers answer:

- the domain gate: the outpost cookie lasts 30 minutes, so with a disabled account the gate should refuse at the next
  renewal at the latest. That is the 31 minute row, still unknown;
- Grafana's own session: with no refresh token it is never revalidated against Authentik and lasts to Grafana's
  upstream defaults. It is reachable only through the gate, so the gate bounds it unless the gate renews without
  checking the account.

If step 5 shows Grafana refusing within the gate's 30 minutes, #2166 is not needed. If Grafana keeps answering after
the gate refuses or the gate keeps renewing, #2166 lands with #2194's deploy, as the plan says.

## Closure

This file is the before-reading. #2205 adds the visitor section (friend persona, leaving Wi-Fi, revocation) and the
after-reading to this same file; #2165 closes into #2205 when the friend rows are recorded.
