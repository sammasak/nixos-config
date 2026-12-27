# 0103: acer's Authentik runs a carried copy of nixpkgs' package until nixpkgs reaches the fix level

## Status

Proposed (27 December 2026), nixos-config#2190, epics #2187 and #2150. Applied by pkgs/authentik and its line in
flake-modules/overlays.nix. Enforced by the assertion `nixpkgsCaughtUp` in modules/homelab/authentik.nix, which fails
every acer evaluation once the pinned nixpkgs carries the fix level. It deviates from the rule "no new platform
features, use standard Nix pieces"; the coordinator accepts or rejects that at merge.

## Context

The pinned nixpkgs, unstable and master carry Authentik 2026.5.6. Upstream fixed GHSA-h6c5-mpvq-j4jc in 2026.5.7, and
GHSA-hp5v-fgcf-jhrh and GHSA-jw8g-8f5p-9pwm in 2026.5.9. nixpkgs' package binds the version and five hashes inside one
`let` shared by the web UI, the Go server, the Rust worker and the Python set, so `override` and `overrideAttrs` do
not reach them.

## Decision

pkgs/authentik is nixpkgs' pkgs/by-name/au/authentik at the pin, with the version, the hashes and the comment lines
changed, and two packaging edits that 2026.5.10 needs: the Rust worker links nixpkgs' aws-lc through pkg-config
(aws-lc-sys 0.45 honours the cargo hook's `AWS_LC_SYS_USE_SYSTEM=1`), and the Python set takes msgspec in place of
drf-orjson-renderer, as upstream did. The x86_64-linux web UI dependency hash is the only one, so `meta.platforms` is
x86_64-linux alone (a third edit), and the aarch64 pkgs-dir set leaves it out (flake-modules/pkgs-dir.nix drops a
package unavailable on aarch64-linux; the x86_64-linux set drops none, so a platforms typo still fails evaluation there).

Delete trigger: nixpkgs carries 2026.8.7 or later, or 2026.5.10 or later in 2026.5. Then delete pkgs/authentik, its
overlay line and the assertion, and move through the series with the authentik-restore-rehearsal.

## Consequence

- Each nixpkgs bump rebuilds the carried package from source on the builder, about the cost of nixpkgs' own build.
- Later 2026.5 fixes are not promised upstream; an advisory with no 2026.5 fix reopens nixos-config#2190.
