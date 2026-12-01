# 0046: sam.noSuspend reads each sleep hook as the module system merges it

## Context

A host with `sam.noSuspend.enable` refuses suspend and hibernation in sleep.conf, so a unit, script or resume
command hung off a sleep target there never runs. modules/core/no-suspend.nix asserts that no module outside
nixpkgs defines one. It read the raw definitions and unwrapped `mkIf`, `mkAfter` and `mkMerge` itself, through the
module system's `_type = "merge"` and `.content` internals, and only on a mount's edge values: an element behind
`mkIf` went unread, so it passed, and a system-sleep script behind `mkIf false` failed though it is never
defined. The regrade of the unit (#295, comment
7312476083, main 6f7d7807) held the file at 8 for that (NS-1, NS-2).

## Decision

The assertion reads, for `systemd.units`, the six named unit kinds, `systemd.mounts`, `systemd.automounts` and
`environment.etc`, every definition whose file is outside nixpkgs (`modulesPath`), and merges each of its entries
alone through the option's element type with `lib.modules.mergeDefinitions`, the call `attrsOf` and `listOf` make
themselves. Each definition is merged on its own: `mkIf`, `mkAfter`, `mkMerge` and `mkDefault` within it, on the
entry or on a field, resolve as they do in the system, and an entry behind `mkIf false` or with `enable = false` (which
NixOS does not link) is skipped. Priorities across definitions are not applied: a `mkDefault` sleep edge in one module
that another overrides with `mkForce [ ]` still fails, which errs toward refusing. One predicate then fails an entry whose wantedBy, requiredBy or upheldBy names a
sleep target, or a sleep target whose wants, requires or upholds is not empty. `environment.etc` entries whose `target`
is under `systemd/system-sleep` and a non-empty `powerManagement.resumeCommands` outside nixpkgs fail too.

nixpkgs' own definitions are not read, so a repo setting on a nixpkgs sleep unit (thinkfan-sleep) does not fail.

## Consequences

Each repo-defined entry of those options is evaluated once more, alone; only its edges and a mount's `where` are
forced. scripts/test-power-roles.py seeds every kind, an entry behind `mkIf true` with a `mkDefault` path, an etc
entry renamed through `target`, and entries behind `mkIf false` or disabled that must not fail.
