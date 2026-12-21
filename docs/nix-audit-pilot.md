# nix-audit pilot

Advisory, report-only nix-audit on lenovo and the runtime hosts (acer-swift, msi-ms7758, asus-b460m). Nothing here blocks a
switch, deploy or CI run. Making the gate blocking needs a separate owner decision. The
operator guide, the exit codes and the pilot record format are upstream:
`docs/USER-GUIDE.md` and `docs/PILOT.md` in sammasak/nix-audit.

## Pin

`inputs.nix-audit` is a `flake = false` input pinned to nix-audit main commit
`873626bcb22115fc5ac2e80f518cc4c01216a132` (after the proposed 0.1.0-rc1 commit; untagged until the owner
tags it, see sammasak/nix-audit#45). The Nix client fetches it over ssh with your
key, and `flake.lock` pins rev and narHash, so no ssh runs inside the build sandbox and
nothing has to be prefetched. A flake input has no `.git`, so the package passes the locked
rev as `NIX_AUDIT_DECLARED_REVISION`. Update it by setting the reviewed commit in the `?rev=` of `flake.nix`'s
`nix-audit` URL, then `just bump nix-audit` to relock (the URL pin is what holds the rev).

`modules/programs/cli/nix-audit.nix` installs `nix-audit`, `grype` and `vulnix` for the
user. The example policy ships at `$(dirname $(readlink -f $(command -v nix-audit)))/../share/nix-audit/policy.toml`.

## Activation checks

```sh
command -v nix-audit && nix-audit --version     # nix-audit 0.1.0 (873626bcb221, declared by the build)
nix flake metadata ~/nixos-config --json | jq -r '.locks.nodes["nix-audit"].locked.rev'   # the same commit
readlink -f "$(command -v nix-audit)"           # inside this host's Home Manager profile
command -v grype vulnix && grype db status | grep -E 'Built|Status'
nix-audit scan /run/current-system --no-scan    # exit 0, inventory only
systemctl list-units --all | grep -ci nix-audit # 0: no service, no timer
```

Accept the binary only when its full `producer.revision` (`nix-audit scan … --json`)
is the reviewed release commit and equals the locked rev.

## Comparing a candidate

```sh
just audit-candidate acer-swift            # on lenovo: candidate built here, baseline read over ssh
just audit-candidate lenovo local          # this machine's own running system
```

The recipe builds the candidate without activating it and scans the running system and the
candidate under `flock /run/work-locks/heavy-work.lock`. It then gates the pair. If that
gate exits 3, it also runs a grype-only gate. Evidence goes to
`~/nix-audit-pilot/<date>-<HHMM>-<host>-<nixos-config rev>/`, which stays private on that host, and the recipe
always exits 0. acer-swift, msi and asus are deployed from lenovo, which holds their derivations,
so run their comparisons on lenovo. vulnix needs the closure's `.drv` files in the local
store: on a target that did not build its own system, vulnix fails (exit 3) and only a
grype-only comparison is possible. If the running system is no longer in lenovo's store, the
recipe says so and stops.

## Staged activation

One host at a time; start the next only after the previous one passes the activation checks.
Run `just diff HOST` first: the change adds only Home Manager packages, so any kernel,
initrd or bootloader delta means the base moved and needs its own review.

1. lenovo, `just switch`: it has a console for recovery and runs the comparisons for the other
   two, so it must work first.
2. acer-swift, `just deploy acer-swift` from lenovo (magic rollback). It runs the public services,
   so it goes second, once the package is proven.
3. msi-ms7758, `just deploy msi-ms7758` from lenovo, inside its power window.

On each host, the activation checks above must hold, plus
`systemctl --user list-units --all | grep -ci nix-audit` printing 0. There is no journal line
to look for: nothing runs until an operator calls it. The first report appears in
`~/nix-audit-pilot/<date>-<HHMM>-<host>-<nixos-config rev>/` on lenovo after `just audit-candidate HOST`.

## Rollback

On one host: `sudo nixos-rebuild switch --rollback --no-reexec` (without `--no-reexec` it fails on these
flake-only hosts and changes nothing: README.md), or pick the previous generation in the boot menu (systemd-boot;
GRUB on msi-ms7758 and asus-b460m); Home Manager is a NixOS module here, so
its packages go with it. Everywhere: revert this change, or drop
`sam.cliTools.nixAudit.enable` from lenovo's `configuration.nix` or from
`modules/roles/runtime-host.nix` (acer-swift, msi-ms7758, asus-b460m), then switch or deploy as
usual. nix-audit installs no
service, hook or timer, and removing it changes no system it inspected. It writes:
- its `--json-out` files and `~/nix-audit-pilot`;
- the grype and vulnix databases in `~/.cache`;
- the gcroot of each run's `candidate` out-link, which keeps that closure alive so it can be
  the next baseline.

Delete old `~/nix-audit-pilot/*/candidate` links to release those closures.
