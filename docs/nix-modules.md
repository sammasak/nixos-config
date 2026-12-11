# Writing a Nix module here

The short house style for adding, enabling or simplifying a NixOS or Home Manager module in this repo. Read it before
any `.nix` change. The long form is `docs/modernization.md` (section "Naming and placement rules") and
`docs/review-rubric.md`.

## The one test

Judge a module by the declaration a host writes. The best change leaves a host file with one more or one fewer
line like `homelab.ntfy.enable = true;` and moves nothing else. If enabling a feature needs a paragraph in the host
file, the module is wrong, not the host.

## Where code goes

- `modules/core/`: every host, no service. `modules/roles/`: imports and role-wide defaults only.
- `modules/homelab/`: a service a person or another host calls. `modules/workers/`: nspawn environments.
- `modules/programs/`: Home Manager program modules (they read NixOS options through `osConfig`).
- `modules/hardware/`: a device or board. `modules/desktop/`: anything gated on `sam.desktop.enable`.
- One file is `<folder>/<name>.nix`; with companions it is `<folder>/<name>/default.nix`. Lower-case kebab-case,
  named for the capability, never for a host.
- `hosts/<dir>/configuration.nix` holds imports, `sam.profile`, enable switches and host-only values. No units,
  scripts, assertions or options in a host file.

## Module shape

```nix
{ config, lib, ... }:
let
  cfg = config.homelab.example;
in
{
  options.homelab.example.enable = lib.mkEnableOption "the example service";

  config = lib.mkIf cfg.enable {
    services.example = {
      enable = true;
      port = config.sam.fleet.listeners.example.port;
    };
  };
}
```

- Namespace: `homelab.*` for a homelab service, `sam.*` for host identity and personal-machine concerns.
- A module imported on every host (base, a role) has an enable option and does nothing while it is off. A module a
  host imports by hand may be switched on by that import.
- Options are declared in the file that implements them.
- Take only the arguments you use: `{ lib, ... }:`, or `_:` when you use none (never `{ ... }:`).
- `inherit (lib) mkOption types;` in a `let`, never `with lib;`.
- No `specialArgs`: host data comes from `sam.profile` and `sam.fleet` options.

## Options: as few as possible

- An on/off switch is `lib.mkEnableOption "what it does"`, never `mkOption { type = types.bool; default = false; }`.
- Add an option only when a host or a second module sets it. A value one module uses is a `let` binding.
- A fact others read (a port, a path) is a read-only option or a `sam.fleet` entry, not a second literal.
- Defaults other modules override are `lib.mkDefault`. `lib.mkForce` only against an upstream module.
- We are the only users: no `mkRenamedOptionModule`, aliases, shims or migration code. Rename directly.
- Prefer the upstream NixOS or Home Manager option (`services.<x>.enable`, `programs.<x>.enable`) to a hand-written
  unit, package list or config file.

## Fleet facts, never literals

- `modules/core/fleet.nix` (`sam.fleet`) owns host addresses, `lanCidr`, the domain, ntfy and every port one host
  serves another (`sam.fleet.listeners.<name>`: `host`, `port`, `from`).
- Read them: `config.sam.fleet.hosts.<host>.address`, `config.sam.fleet.listeners.<name>.port` (or `.url`). A port,
  address or host name another module owns, written as a literal, caps the review at 7.
- Firewall: never `openFirewall` or `networking.firewall.allowedTCPPorts` by hand. A port another host calls is a
  listener entry, rendered by `modules/core/network.nix`; a port for LAN clients is a `lan` public entry plus
  `sam.firewall.lanPorts` in the serving module (`docs/adr/0045-lan-ports-listed-by-their-module.md`,
  `modules/homelab/ntfy.nix` does it).
- Unfree packages are allowed one by name in `modules/core/system.nix`
  (`docs/adr/0074-unfree-opt-in-by-name.md`).

## Assertions where the invariant lives

Put an assertion in the module that owns the rule, with a message that names the fix:

```nix
assertions = [
  {
    assertion = cfg.enable -> config.homelab.secrets.enable;
    message = "homelab.example needs homelab.secrets.enable for its token";
  }
];
```

Do not assert what the type system already rejects. Prefer a type (`types.enum`, `types.port`, a submodule) to a
check.

## Lean code

- No comments: the comment ban fails a file over its count in `comment-ban-baseline.json`. A decision goes to
  `docs/adr/`, the why to the commit message. A `#` inside a `''` string is shell, not a comment.
- One assignment per top-level key: write `systemd = { services.a = ...; timers.a = ...; };`, not three
  `systemd.` lines in the same attribute set.
- `x = y.x;` is `inherit (y) x;`. `if c then a else { }` in config is `lib.mkIf c a`; in a value,
  `lib.optionalAttrs c a` or `lib.optional c a`.
- Delete unused `let` bindings and arguments. A script over about 20 lines is a `pkgs/` package or a `scripts/` file
  with a test, not a Nix string; no new `.sh` files.

## Checks every change passes

Run on the files you changed:

```bash
nixfmt --check FILE...     # or: nix fmt (the repo formatter, nixfmt)
statix check FILE          # zero findings in every file you touch
deadnix --fail FILE...
```

Then the repo's own gates: the pre-commit hooks (`comment-ban`, `lint-pointers`, `lint-nix-ratchet`), the pre-push
lints and `nix fmt --ci`.

The proof of a Nix change is the drvPath, not a build log. `just parity` evaluates every host at the merge base and
in the working tree and prints `same` or `MOVED` per host:

- a refactor (lint fix, `inherit`, merged keys, `mkEnableOption` swap) moves no host;
- enabling a module on one host moves that host only;
- anything else that moves is a bug in the change.

A host that moves is then built: `just check-commit <sha> deploy-activate-<host>` (on acer). Never evaluate or build
hosts on lenovo.

## Enabling a small module on one host

1. Find the module and its option: `rg 'options\.homelab\.<name>' modules`.
2. If the host already imports it (directly or through a role), add `homelab.<name>.enable = true;` to
   `hosts/<dir>/configuration.nix`, inside the existing `homelab = { ... };` block. Otherwise add the import too.
3. If it serves another host, its listener in `sam.fleet.listeners` must exist and name the caller in `from`.
4. Format, lint, `just parity`: exactly that host moves.

## Commit

Subject at most 72 characters, then a body with a `Why:` line. One behaviour per commit.
