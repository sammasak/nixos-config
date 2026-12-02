# Flake wiring: the hosts table and the module registry

`flake-modules/hosts.nix` is one typed table (option in `hosts-option.nix`): each entry holds `roles`, and `deploy`
fields (`hostname`, and a required `remoteBuild`). From it `nixos-configurations.nix` derives `nixosConfigurations`
and `deploy.nix` derives the deploy-rs nodes. There are six entries today. Architecture is stated once, by
`nixpkgs.hostPlatform` in each host's hardware scan (the Pis: `modules/hardware/pi-sd-image.nix`), and
`sam.profile.username` is an enum of `lib/users.nix`, so a typo fails at its definition. A new host's checklist is
"Adding a New Host" in `CLAUDE.md`.

A field goes in the table only if something outside the host's own evaluation reads it (`roles`, since imports cannot
depend on config, and `deploy.*`). A fact read by two or more modules goes in `sam.fleet` (`modules/core/fleet.nix`),
not in the table: nothing at flake level reads an address, and a module under `core/system.nix` also reaches worker
guests and the runtime-host VM test. A fact with one reader stays in its reader.

## Why the registry's depth matters

`flake-modules/module-registry.nix` only turns a role or home file name into a path, but its nesting decides merge
order. The module system collects imports breadth-first, so import depth decides where definitions land in list and
lines merges, and flake-parts nests each `flake.modules` entry three levels deep. Importing the plain paths instead
moves every host's toplevel: reordered `system-path`, `home-manager-path` and fish completions, and a swapped cascade
in the waybar and swaync CSS where the repo's rules land after Stylix's. The registry and its lookups
(`config.flake.modules.nixos.role-<name>`, `...homeManager.<name>`) therefore stay, and `just parity` is the check that
the order did not move.

## Proving a refactor moves no host

A #295 pull request cites `just parity origin/main HEAD` (`scripts/drv_parity.py compare`), run after
`git fetch` and a merge of main, on acer or a pool slot (lenovo is refused; one evaluation peaks at about 4.3 GB).
It evaluates every `nixosConfigurations` host of either ref, the aarch64 Pis included, every `deploy.nodes` node (as
JSON, profile paths as drvPaths) and `deploy` minus `nodes`, in a throwaway worktree at each commit, with the flake.lock as committed, and builds no toplevel. Import-from-derivation stays on, so an IFD is built
or substituted during evaluation; the Stylix hosts need one, base16-schemes.

- Output: a table of host, base drvPath, head drvPath and `same`, `differs`, `added`, `removed` or `failed`, then a
  `node <name>` row per node (its system profile's drvPath shown, its whole JSON compared) and `deploy-settings`,
  then the seconds it took. Without BASE it compares with the merge base of origin/main and HEAD. `just drv-paths [REF]` prints one ref's `host drvPath` lines instead.
- Exit 0: every row is `same`. Exit 1: a host, node or the settings differ or failed, each named one per line on stdout and stderr, a
  failure with its side and nix's whole error; or the head's hosts do not list (a flake.lock that does not pin an
  input among the causes). Exit 2: it could not compare (a bad ref or `--skip`, a base whose hosts do not list, no
  lock files).
- Warnings: with HEAD among the refs, its uncommitted edits and untracked .nix files, which no ref holds; a HEAD that
  lacks commits of BASE, whose changes would show as its own.
- `--skip HOST` leaves a host, and its node, out on purpose and says so.
- Cost: each host is one nix process under the heavy-work lock and then the light one, as `pool-merge-check`
  evaluates (an ancestor's heavy hold counts; listing the hosts takes the light one alone; a lock another process
  holds is named before the wait). A drvPath this user's eval record (`scripts/eval_record.py`) holds for that tree,
  from an earlier run, `pool-merge-check` or the flake check, is not evaluated again (stderr says `cached`); a node is
  always evaluated.

## Known fragility

Merge order rests on import depth, which nobody chose. The waybar and swaync CSS are pinned with `lib.mkBefore`
(`modules/desktop/common/programs/waybar/minimal.nix`, `modules/desktop/common/programs/swaync/default.nix`), but the full set of order-dependent
definitions is unknown. A flake-parts bump (wrapper depth) or a Stylix bump (its own depth) can flip one, and parity
cannot catch it: the drvPath moves with the bump anyway, so an ordering change looks like the update.

`sam.userConfig` is a typed submodule (`git.userName`, `git.email`, `sshKeys`): it was `types.attrs`, which merged by
`//`, silently dropping keys, and did not discharge `mkDefault`/`mkIf`; `scripts/test-typed-interfaces.py` keeps it
typed.

This layout is kept on purpose, not migrated to dendritic aspects, and is revisited only for a named, measured problem
it cannot solve: [docs/records/keep-hosts-table-no-dendritic.md](records/keep-hosts-table-no-dendritic.md).

The migration plan and its evidence: `git log -- docs/flake-wiring.md`.
