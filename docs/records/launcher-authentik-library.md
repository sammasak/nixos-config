# Launcher: Authentik's application library, and the fallback for friends

Status: answered 2026-12-26 for #2189 (epic #2187), Authentik 2026.5.6 as acer-swift runs it. Evidence: the flake check
`checks.x86_64-linux.authentik-library` (`scripts/test-authentik-library.py`, `flake-modules/authentik-library-check.nix`)
on a fresh synthetic database, and the 2026.5.6 source read from the package that check imports.

## Question

Can Authentik's own application library (the user interface at `/if/user/`) be the launcher a friend sees, so that no
portal of ours is needed? A friend signs in with Google and is an external user in group `home-friends`.

## Answer

No. The library never renders for an external user on 2026.5.6.

- `/if/user/` is `BrandDefaultRedirectView` (Authentik's core interface views). For a user of type external,
  service account or internal service account it redirects to the brand's default application when one is set, and
  otherwise returns the access-denied page "Interface can only be accessed by internal users". `/if/admin/` is the same
  view. The root `/` (`RootRedirectView`) sends an external user to the default application, else to `/if/user/`.
- Google enrollment creates external users: the user-write stage's `user_type` defaults to external
  (Authentik's user-write stage model). Making friends internal to get the library is ruled out by the brief.
- The redirect does not check the default application's bindings: `/application/launch/<slug>/` sends any signed-in
  user to that application's launch URL; the target's own forward auth is what refuses.

What the library would list is correct and native. The page calls
`GET /api/v3/core/applications/?page=1&page_size=100&only_with_launch_url=true` (the library page
module in the 2026.5.6 web source), and the API evaluates each application's policy engine as the requesting user. An
external user may call that API with its session and gets its own filtered list; only the interface is refused.

## Fixture results

Three synthetic users: `fixture-owner` (internal, `home-owners`), `fixture-friend` (external, `home-friends`),
`fixture-stranger` (external, no group). Three applications with launch URLs: `chat` bound by group to both groups,
`grafana` bound to `home-owners`, `unbound` with no binding. The library's own query, as each user:

| User | Library list, default flag | With `core_default_app_access` false |
|---|---|---|
| fixture-owner | chat, grafana, unbound | chat, grafana |
| fixture-friend | chat, unbound | chat |
| fixture-stranger | unbound | (empty) |

Interface, as the friend: with no brand default application, `/if/user/` is 200 with the access-denied text and `/`
is 302 to `/if/user/`. With the brand's default application set to `chat`, `/`, `/if/user/` and `/if/admin/` are all
302 to `/application/launch/chat/`, which is 302 to chat's launch URL. The owner gets `/if/user/` at 200 in both
cases. A seeded binding of `grafana` to `home-friends` changes the friend's list, and the check fails on it.
The probe runs with Authentik's test-mode setting on, as its own test suite does, so the test client's login cookie
is the raw session key; no view or policy path it reads branches on that setting.

## Finding: an application with no binding is open to every user

The tenant flag `core_default_app_access` (`AppAccessWithoutBindings`, default true) makes an application with no
policy, group or user binding visible to and usable by every authenticated user, an external friend included. On main
the `sammasak-domain-gate` and `grafana` applications have no binding, so the first enrolled friend would pass the
domain gate for every site behind it and see Grafana's sign-in. Before any friend can enroll, either set the flag to
false or give every application a binding; #2188's check and #2193's bindings are the place for it.

## Phone width

From the 2026.5.6 web source only, not rendered: the library's application-list stylesheet lays cards in one column
below 390 px, an auto-fill grid of 6.5rem cards from 390 px, 7rem from 409 px and 10rem from 768 px, with group rows
stacked below 768 px. This matters for owners only, since friends never get the page.

## Decision

- Owners (internal users) use the native library at `/if/user/` as their launcher. Nothing to build.
- Friends cannot use it. No custom portal service is built. The fallback below is a proposal, not built here.
- Native piece kept for friends: the brand's default application. Pointing it at a `home` application whose launch URL
  is the apex makes `auth.sammasak.dev` send a signed-in friend to the launcher page instead of the denied page.

## Proposal: static per-group page on the apex

The smallest fallback, for a later PR after #2188 lands:

- At build time, render one HTML file per group from the #2188 access table's launcher fields (name, icon, URL),
  listing only the rows that group may open, with `pkgs.writeTextDir`. No service, no JavaScript, no third-party asset.
- Caddy serves the exact apex `sammasak.dev` only, after `forward_auth` to the embedded outpost, copying
  `X-Authentik-Groups` from the outpost's response, and picks the file by group; no group it knows gives 403.
- Every link is still enforced by its own application's binding (#2193). The page is a convenience, not authorization.
- `Cache-Control: private, no-store`, so a shared phone or a proxy keeps no other user's page.

Open questions:

1. Precedence when a user is in several groups (an owner who is also in `home-friends`): owner page first, or a page
   per combination rendered at build time.
2. The greeting by name needs per-request data. Caddy's `templates` can read `X-Authentik-Name`, but that is Go text
   templating, so escaping must be proved by a test with a hostile name; without it, the page has no name.
3. Whether Caddy can trust only the outpost-returned header and drop a client-sent `X-Authentik-Groups` on the apex
   (the forward-auth `copy_headers` path overwrites it; needs a test).
4. Whether the brand default application is acceptable for every external user, since it is brand-wide.
5. Sign-out link: Authentik's invalidation flow URL for the domain-gate provider, to be confirmed in #2205's matrix.

## Revisited 2026-12-27: internal-type friends, and the pages built (#2199)

Making friends internal so the native library becomes their launcher stays ruled out, on one ground. User type is
the only marker besides group membership that separates a friend from an owner: the access table's classes declare it
(`effectiveGroups`), the Google source's planned controls require external, and the epic plan's challenge 1 says not
to make friends internal for the library. No Authentik binding checks it today. Kept external, a friend gets no
library at all (2026.5.6 source read on msi): `/if/user/` and `/if/admin/` send external users only to the brand's
default application, which opens one app and is no launcher.

Two grounds first given for this (#2249) do not hold, and are withdrawn:

- `/if/admin/` would serve an internal friend only the admin shell: the web interface turns away a user who is
  neither superuser nor holds `access_admin_interface`, and the API behind it is permission-gated.
- The library's gravatar request is natively avoidable: the tenant's `avatars` setting (default `gravatar,initials`)
  takes `initials`. Follow-up: the repo never sets it, so owners using the library today already send an email hash
  to gravatar.com.

So the pages are static, from `modules/homelab/access/launcher.nix`: one `<group>/index.html` per declared group,
cards exactly `cards` of the table for that group on any of its networks, no script, no asset, no personal text,
and a CSP meta tag. The renderer refuses a card whose host is not one of `sam.fleet.sites` and a path outside
`/[A-Za-z0-9._~/-]*`, so a table value cannot send a card off its own host or break out of the `href` attribute.
`checks.x86_64-linux.launcher-pages` (`flake-modules/launcher-pages-check.nix`) proves, per page, by allow-list:

- **Links:** each card the group may open appears exactly once as `href="https://<site>.<domain><table path>"`, and
  the sign-out link appears exactly once.
- **Meta tags:** the charset, viewport, CSP and referrer meta tags each appear exactly once, with their exact content.
- **Tags:** with those links and meta tags removed, every remaining tag is one of the renderer's own: doctype,
  `html lang="en"`, `head`, `title`, `style`, `body`, `main`, `h1`, `ul`, `li`, `a` with no attribute left,
  `strong`, `span`, `p` and `footer`. So no other attribute, element or comment survives.
- **Style:** there is one style element, with no `url(`, `@`, `//`, `%` or backslash.
- **Text:** the text has no `<`, `>`, `:`, `//`, `%` or backslash, and the page has no entity beyond the five
  `escapeXML` emits.
- **Denied names:** once those entities are decoded and the allowed cards' labels removed, no denied site's key or
  label appears as a substring in any case. The check also fails if an allowed label contains a denied key or label,
  so removing the allowed labels cannot hide one.

Its seeds include:

- a leaked card, a leaked label, a hidden element and a comment naming a denied key;
- visible `ARTEX-admin` text, and a label split by a numeric entity;
- an SVG `set` animating an href to Grafana, and the CSP meta tag deleted;
- a meta refresh, a single-quoted href, a userinfo link, every card sent to `/admin/`, and a second sign-out link;
- a script, an off-site asset, a missing page, a grant and a revoke;
- an allowed label naming a denied app;
- hostile name and description text;
- table paths, hosts and a domain the renderer must refuse.

Open questions, answered for the edge PR:

1. Several groups: no union page. A user with any owner or operator group is internal and goes to the native
   library; the apex serves `home-friends/index.html` only to a user whose groups name `home-friends` and no owner or
   operator group, and 403 otherwise. The other groups' pages exist for the check and as the fallback if owners lose
   the library.
2. No greeting by name: the page has no per-request text, so Caddy's `templates` stays off.
3. Groups come from `X-Authentik-Groups` as the outpost returns it through `forward_auth`'s `copy_headers`; the edge
   PR must prove a client-sent copy is overwritten.
4. Brand-wide default application: still open, for the edge PR.
5. Sign-out is `/outpost.goauthentik.io/sign_out` on the apex; the page says it ends the home sign-in on this device
   and that an app with its own session (Open WebUI) can keep it. #2205's matrix must confirm both halves.
