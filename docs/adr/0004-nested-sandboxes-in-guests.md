# 0004: Nested sandboxes in guests

## Status

Superseded 2026-12-15 by nixos-config#1514 step 4: removed, the sandbox was never enabled in guests

## Context

A guest cannot mount a full procfs (https://github.com/systemd/systemd/issues/34226). Claude's apply-seccomp helper
runs the command in a pid namespace of its own, maps uid 0 into a nested user namespace with only CAP_SETFCAP, and
fails to mount a procfs, so /proc keeps the wrapper's numbering and procps dies with "lookup self". A container's
/proc mount comes from the bundle's config.json, which neither podman nor buildah lets you edit.

## Decision

modules/workers/nested-sandbox.nix wraps bwrap: before bwrap's first standalone `--` it rewrites `--proc /proc` to
hold CAP_SYS_ADMIN just long enough to remount procfs subset=pid, and the command's first bash remounts subset=pid
through BASH_ENV (replacing the caller's). Claude honours bwrapPath only from managed settings, so it is set there;
sandbox.enabled stays the user's choice. podman's runtime keeps the name crun, as podman keys features on it.

## Consequence

The workaround goes once guests can mount procfs (issue #1074).
