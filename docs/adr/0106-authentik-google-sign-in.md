# 0106: Google sign-in to Authentik: identifier matching, zero-access enrolment, MFA on return, owner links from settings

## Status

Proposed (27 December 2026), nixos-config#2196, epic #2187. Applied by the blueprint
modules/homelab/authentik/blueprints/custom/google.yaml, which modules/homelab/authentik.nix leaves out of the
blueprint directory unless secrets/homelab/authentik.yaml holds both `google_oauth_client_id` and
`google_oauth_client_secret`. Enforced by checks.x86_64-linux.authentik-blueprints-apply
(scripts/test-authentik-blueprints-apply.py). Live reading owed after the acer deploy.

## Decision

- A Google OAuth source, slug `google`, on the login page's identification stage. Password sign-in stays as it is.
- `user_matching_mode: identifier`. A Google account reaches an Authentik user only through a source connection row
  for its Google subject id. No email or username matching: with those modes, a Google account that carries an
  existing user's email or username is signed in as that user.
- A returning Google sign-in runs `google-source-authentication`, a flow of this blueprint, not the packaged
  `default-source-authentication`. It binds the password flow's own stage `default-authentication-mfa-validation`
  (by `!Find`, so the same row and the same not-configured behaviour) before its login stage. A user with an
  authenticator device answers it as on the password path; a user without one is treated as on the password path. A
  packaged re-apply does not touch this flow.
- The owner links Google to `sammasak` while signed in: user settings, Connected services, Google. Authentik links
  any signed-in callback to the signed-in user. The username and email locks (#2233) live in the user settings flow
  and do not touch this path.
- Enrolment is on, deny by default. A Google account with no connection enrols through `google-source-enrollment`:
  an external user named `google-<Google subject id>`, under path `goauthentik.io/sources/google`, in no group, so
  no application binding admits it. The flow's policy denies the enrolment when Google does not report the email
  as verified (`verified_email` exactly true), when the email is empty, or when any existing user has the same email
  (case-insensitive) or username. A denied enrolment creates nothing and signs nobody in.

## Context

The Google app is in Testing with the owner's account as its only test user, so today only the owner can finish
the Google round trip. Group grants for visitors (`home-friends`, home Wi-Fi checks) are #2198. Publishing the
Google app beyond the test list is #2206.

## Consequence

- Scope: the source ships enabled, with enrolment on. Today the exposure rests on Google's Testing list, which
  admits only the owner's account and which nothing in this repository checks, and on Authentik answering only on
  the LAN.
- A zero-access Google user can still sign in to Authentik itself: they can create API tokens and app passwords for
  themselves, which grant nothing, because every provider path runs the application's policy engine. Their display
  name comes from Google and they can rename it; the username stays `google-<id>`.
- Authentik's default application access (`AppAccessWithoutBindings`) is true, so an application with no binding
  would admit every Google user. The `unbound_applications` assertion of the apply check is what keeps new
  applications closed. Turn the default off before #2206 publishes the Google app.
- The client secret is stored in Authentik's database, so it is also in acer's nightly dumps and lenovo's off-host
  copy, as the Grafana client secret is.

- A stranger's Google account becomes, at most, a new user with no application access. A Google account that
  shows the owner's email is denied, not merged.
- The owner must link before signing in with Google. A Google account that signs in first is denied while
  sammasak's email matches; if the emails differ, it enrols a separate zero-access user, and a later link of that
  Google account from sammasak is refused (the connection belongs to the other user). Delete that user first.
- #2198 asks to block linking for signed-in accounts. This decision keeps linking because it is how the owner gets
  Google. A signed-in visitor could link a second Google account to their own user, which grants nothing new.
  #2198 revisits this before visitors get groups.
- The worker fetches Google's discovery document and keys each time it applies this blueprint. If Google cannot be
  reached, the blueprint fails and the rows already in the database stay as they are.
- Rollback: set `enabled: false` on the source in the running database, or in the blueprint, and apply. Removing
  the two keys only leaves the blueprint out. It does not delete the source row that a previous apply created.
